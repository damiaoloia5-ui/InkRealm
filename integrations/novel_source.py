"""Transport-neutral research intake. No network, scheduler, storage or LLM calls."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import re
from typing import Literal, Mapping, Protocol


class ContractError(ValueError):
    """Source metadata or delivered content violates the intake contract."""


class SourceError(RuntimeError):
    """Adapter failures must remain failures, never empty successful results."""

    def __init__(self, code: str, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.retryable = retryable


@dataclass(frozen=True)
class Capabilities:
    rankings: bool
    immutable_snapshots: bool
    contract_version: str = "1"


@dataclass(frozen=True)
class RankingEntry:
    book_id: str
    rank: int
    title: str


@dataclass(frozen=True)
class RankingSnapshot:
    source_id: str
    platform_id: str
    board_id: str
    snapshot_id: str
    observed_at: datetime
    source_url: str
    entries: tuple[RankingEntry, ...]
    # The requested ranking window, not necessarily the platform's whole board.
    coverage: Literal["complete", "partial"]


@dataclass(frozen=True)
class ChapterRef:
    chapter_id: str
    ordinal: int
    title: str
    text_sha256: str


@dataclass(frozen=True)
class BookManifest:
    source_id: str
    platform_id: str
    book_id: str
    snapshot_id: str
    title: str
    author_id: str
    source_url: str
    captured_at: datetime
    publication_status: Literal["ongoing", "completed", "unknown"]
    catalog_complete: bool
    published_chapter_count: int | None
    analysis_allowed: bool
    remote_processing_allowed: bool
    chapters: tuple[ChapterRef, ...]


@dataclass(frozen=True)
class ChapterText:
    source_id: str
    platform_id: str
    book_id: str
    snapshot_id: str
    chapter_id: str
    text: str


class NovelSourceAdapter(Protocol):
    """Bridge the existing crawler via HTTP, CLI or files without changing intake.

    Raise SourceError for unavailable/auth-required/unsupported/changed snapshots.
    If immutable snapshots are unsupported, the bridge must stage one locally.
    """

    def capabilities(self) -> Capabilities: ...

    def fetch_ranking(self, platform_id: str, board_id: str, limit: int) -> RankingSnapshot: ...

    def fetch_manifest(self, platform_id: str, book_id: str) -> BookManifest: ...

    def fetch_chapter(self, manifest: BookManifest, chapter_id: str) -> ChapterText: ...


@dataclass(frozen=True)
class ImportPlan:
    fetch_ids: tuple[str, ...]
    reuse_ids: tuple[str, ...]
    removed_ids: tuple[str, ...]
    research_key: str


def text_hash(text: str) -> str:
    """Hash exact UTF-8 text; adapters must not normalize after declaring the hash."""
    return sha256(text.encode("utf-8")).hexdigest()


def _identity(manifest: BookManifest) -> tuple[str, str, str]:
    return manifest.source_id, manifest.platform_id, manifest.book_id


def validate_manifest(manifest: BookManifest) -> None:
    for field in (manifest.source_id, manifest.platform_id, manifest.book_id,
                  manifest.snapshot_id, manifest.title, manifest.author_id, manifest.source_url):
        if not isinstance(field, str) or not field.strip():
            raise ContractError("Manifest identifiers and source metadata must be nonempty")
    if manifest.captured_at.utcoffset() is None:
        raise ContractError("captured_at must include timezone")
    if manifest.publication_status not in {"ongoing", "completed", "unknown"}:
        raise ContractError("Invalid publication status")
    for flag in (manifest.catalog_complete, manifest.analysis_allowed, manifest.remote_processing_allowed):
        if type(flag) is not bool:
            raise ContractError("Flags must be booleans")
    count = manifest.published_chapter_count
    if count is not None and (type(count) is not int or count < 0):
        raise ContractError("Invalid published chapter count")
    if count is not None and count < len(manifest.chapters):
        raise ContractError("Published count is smaller than the supplied catalog")
    if manifest.catalog_complete and count != len(manifest.chapters):
        raise ContractError("Complete catalog requires an exact published count")
    ids: set[str] = set()
    previous_ordinal = 0
    for chapter in manifest.chapters:
        if not isinstance(chapter.chapter_id, str) or not chapter.chapter_id.strip() or chapter.chapter_id in ids:
            raise ContractError("Chapter IDs must be nonempty and unique")
        if type(chapter.ordinal) is not int or chapter.ordinal <= previous_ordinal:
            raise ContractError("Chapters must have positive strictly increasing ordinals")
        if not isinstance(chapter.text_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", chapter.text_sha256):
            raise ContractError("Chapter hash must be lowercase SHA-256")
        ids.add(chapter.chapter_id)
        previous_ordinal = chapter.ordinal


def plan_import(current: BookManifest, previous: BookManifest | None = None,
                *, analysis_version: str = "research-v1") -> ImportPlan:
    """Only reuse blobs from a previously VERIFIED import; never erase old blobs.

    research_key excludes observation time/snapshot ID so unchanged weekly polls
    can reuse analysis. It includes ordering, titles, permissions and analyzer version.
    """
    validate_manifest(current)
    if not current.analysis_allowed:
        raise ContractError("Source is not enabled for analysis")
    if not analysis_version.strip():
        raise ContractError("analysis_version is required")
    old: dict[str, ChapterRef] = {}
    if previous is not None:
        validate_manifest(previous)
        if _identity(previous) != _identity(current):
            raise ContractError("Cannot reuse another source/platform/book")
        old = {chapter.chapter_id: chapter for chapter in previous.chapters}
    fetch, reuse = [], []
    for chapter in current.chapters:
        target = reuse if chapter.chapter_id in old and old[chapter.chapter_id].text_sha256 == chapter.text_sha256 else fetch
        target.append(chapter.chapter_id)
    current_ids = {chapter.chapter_id for chapter in current.chapters}
    # An incomplete scan is not evidence that an old chapter was removed.
    removed = tuple(chapter_id for chapter_id in old if chapter_id not in current_ids) if current.catalog_complete else ()
    payload = asdict(current)
    payload.pop("captured_at")
    payload.pop("snapshot_id")
    payload["analysis_version"] = analysis_version
    fingerprint = sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    return ImportPlan(tuple(fetch), tuple(reuse), removed, fingerprint)


def verify_delivery(manifest: BookManifest, texts: Mapping[str, ChapterText]) -> str:
    """Verify all declared text (including reused local blobs) before analysis.

    Returned coverage is a contract result, not proof the upstream platform was
    completely accessible. Reused blobs must be bound to the current manifest
    after hash validation by the adapter/storage layer.
    """
    validate_manifest(manifest)
    if not manifest.analysis_allowed:
        raise ContractError("Source is not enabled for analysis")
    expected = {chapter.chapter_id for chapter in manifest.chapters}
    if not expected or set(texts) != expected:
        raise ContractError("Delivery is empty, missing chapters, or contains extras")
    for chapter in manifest.chapters:
        item = texts[chapter.chapter_id]
        if (item.source_id, item.platform_id, item.book_id) != _identity(manifest) or item.snapshot_id != manifest.snapshot_id or item.chapter_id != chapter.chapter_id:
            raise ContractError("Chapter belongs to a different book or snapshot")
        if not item.text.strip() or text_hash(item.text) != chapter.text_sha256:
            raise ContractError("Chapter text is empty or its hash does not match")
    if not manifest.catalog_complete:
        return "partial"
    if manifest.publication_status == "completed":
        return "whole_book"
    return "published_to_snapshot"


def weekly_run_key(schedule_id: str, now: datetime) -> str:
    """ISO-week dedup key for contemporary Asia/Shanghai (UTC+08:00).

    This is NOT a scheduler or a lock. The eventual database must uniquely claim
    this key, track retries/leases, and resume the same run after a failure.
    """
    if not schedule_id.strip() or now.utcoffset() is None:
        raise ContractError("Schedule ID and timezone-aware time are required")
    local = now.astimezone(timezone(timedelta(hours=8)))
    year, week, _ = local.isocalendar()
    return f"{schedule_id}:{year}-W{week:02d}"
