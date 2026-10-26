"""Offline contract tests; all prose and source identities are synthetic."""
from dataclasses import replace
from datetime import datetime, timezone
import unittest

from integrations.novel_source import (
    BookManifest, ChapterRef, ChapterText, ContractError,
    plan_import, text_hash, validate_manifest, verify_delivery, weekly_run_key,
)


class IntakeTests(unittest.TestCase):
    def setUp(self):
        self.body = "测试场景。\n这是离线合成样本。"
        self.manifest = BookManifest(
            "fixture", "demo", "book-1", "snapshot-1", "测试书", "author-1",
            "https://example.invalid/books/1", datetime(2026, 10, 26, tzinfo=timezone.utc),
            "ongoing", True, 1, True, False,
            (ChapterRef("c1", 1, "第一章", text_hash(self.body)),),
        )
        self.item = ChapterText("fixture", "demo", "book-1", "snapshot-1", "c1", self.body)

    def test_first_import_fetches_all(self):
        plan = plan_import(self.manifest)
        self.assertEqual(plan.fetch_ids, ("c1",))
        self.assertEqual(plan.reuse_ids, ())

    def test_new_observation_reuses_analysis(self):
        newer = replace(self.manifest, snapshot_id="snapshot-2", captured_at=datetime(2026, 11, 2, tzinfo=timezone.utc))
        plan = plan_import(newer, self.manifest)
        self.assertEqual(plan.fetch_ids, ())
        self.assertEqual(plan.reuse_ids, ("c1",))
        self.assertEqual(plan.research_key, plan_import(self.manifest).research_key)

    def test_revision_and_new_chapter_are_fetched(self):
        revised = replace(self.manifest, published_chapter_count=2, chapters=(
            replace(self.manifest.chapters[0], text_sha256=text_hash("修改后正文")),
            ChapterRef("c2", 2, "第二章", text_hash("新增正文")),
        ))
        plan = plan_import(revised, self.manifest)
        self.assertEqual(plan.fetch_ids, ("c1", "c2"))
        self.assertNotEqual(plan.research_key, plan_import(self.manifest).research_key)

    def test_metadata_and_analyzer_changes_invalidate_analysis(self):
        baseline = plan_import(self.manifest).research_key
        variants = [replace(self.manifest, publication_status="completed"),
                    replace(self.manifest, remote_processing_allowed=True),
                    replace(self.manifest, chapters=(replace(self.manifest.chapters[0], title="新标题"),))]
        for item in variants:
            self.assertNotEqual(plan_import(item).research_key, baseline)
        self.assertNotEqual(plan_import(self.manifest, analysis_version="research-v2").research_key, baseline)

    def test_foreign_book_or_platform_cannot_reuse(self):
        for field in ("source_id", "platform_id", "book_id"):
            with self.assertRaises(ContractError):
                plan_import(replace(self.manifest, **{field: "other"}), self.manifest)

    def test_partial_catalog_does_not_infer_removal(self):
        partial = replace(self.manifest, catalog_complete=False, chapters=())
        self.assertEqual(plan_import(partial, self.manifest).removed_ids, ())
        complete = replace(partial, catalog_complete=True, published_chapter_count=0)
        self.assertEqual(plan_import(complete, self.manifest).removed_ids, ("c1",))

    def test_catalog_integrity(self):
        bad = [replace(self.manifest, published_chapter_count=2),
               replace(self.manifest, published_chapter_count=True),
               replace(self.manifest, captured_at=datetime(2026, 10, 26)),
               replace(self.manifest, chapters=(replace(self.manifest.chapters[0], text_sha256="bad"),)),
               replace(self.manifest, published_chapter_count=2, chapters=(self.manifest.chapters[0], self.manifest.chapters[0]))]
        for item in bad:
            with self.assertRaises(ContractError):
                validate_manifest(item)

    def test_disabled_analysis_is_rejected(self):
        manifest = replace(self.manifest, analysis_allowed=False)
        with self.assertRaises(ContractError):
            plan_import(manifest)
        with self.assertRaises(ContractError):
            verify_delivery(manifest, {"c1": self.item})

    def test_coverage_differentiates_ongoing_completed_and_partial(self):
        for status, complete, expected in [("ongoing", True, "published_to_snapshot"),
                                            ("unknown", True, "published_to_snapshot"),
                                            ("completed", True, "whole_book"),
                                            ("completed", False, "partial")]:
            self.assertEqual(verify_delivery(replace(self.manifest, publication_status=status, catalog_complete=complete), {"c1": self.item}), expected)

    def test_missing_extra_and_empty_delivery_rejected(self):
        for texts in ({}, {"c1": self.item, "c2": self.item}):
            with self.assertRaises(ContractError):
                verify_delivery(self.manifest, texts)
        empty = replace(self.manifest, chapters=(), published_chapter_count=0)
        with self.assertRaises(ContractError):
            verify_delivery(empty, {})

    def test_text_tampering_and_snapshot_mixing_rejected(self):
        for item in (replace(self.item, text=self.body + "改"), replace(self.item, text=""),
                     replace(self.item, snapshot_id="older"), replace(self.item, book_id="other")):
            with self.assertRaises(ContractError):
                verify_delivery(self.manifest, {"c1": item})

    def test_weekly_key_uses_shanghai_and_iso_year(self):
        sunday_utc = datetime(2026, 10, 25, 16, tzinfo=timezone.utc)
        self.assertEqual(weekly_run_key("weekly", sunday_utc), "weekly:2026-W44")
        self.assertEqual(weekly_run_key("weekly", datetime(2027, 1, 1, tzinfo=timezone.utc)), "weekly:2026-W53")
        with self.assertRaises(ContractError):
            weekly_run_key("weekly", datetime(2026, 10, 26))


if __name__ == "__main__":
    unittest.main()
