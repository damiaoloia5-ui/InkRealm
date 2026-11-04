"""Rebuildable encrypted lexical index. No model, network, or semantic claims."""
from contextlib import contextmanager
import json
import re
from typing import Annotated

from pydantic import Field
from engine import database
from engine.library import LibraryError
from engine.memory_contract import Contract
from engine.research_intake import ResearchIntake
from engine.skill_registry import canonical, digest

APP_ID = 0x49524350
INDEX_VERSION = 1
CHUNK_SIZE = 1000
CHUNK_OVERLAP = 100
MAX_CHARACTERS = 20_000_000
MAX_CANDIDATES = 120
MAX_SOURCE_CHECKS = 12


class LocalSearch(Contract):
    query: Annotated[str, Field(min_length=1, max_length=80)]
    limit: Annotated[int, Field(ge=1, le=8)] = 6
    max_characters: Annotated[int, Field(ge=1000, le=8000)] = 6000


def tokens(text):
    """Stable CJK bigrams and Latin/numeric words, without downloaded dictionaries."""
    result = []
    for match in re.finditer(r'[\u3400-\u9fff]+|[a-zA-Z0-9]+', text.lower()):
        word = match.group()
        if '\u3400' <= word[0] <= '\u9fff':
            result.extend(word[i:i + 2] for i in range(len(word) - 1))
        else:
            result.append(word[:80])
    return result


def chapter_stats(text):
    paragraphs = [p.strip() for p in text.splitlines() if p.strip()]
    substantial = [p for p in paragraphs if len(p) >= 20]
    return {
        'characters': len(text),
        'nonspace_characters': sum(not c.isspace() for c in text),
        'paragraphs': len(paragraphs),
        'longest_paragraph': max(map(len, paragraphs), default=0),
        'repeated_paragraphs': len(substantial) - len(set(substantial)),
    }


class LocalCorpus:
    def __init__(self, library, runtime):
        self.intake = ResearchIntake(library, runtime)
        self.runtime = runtime
        self.path = runtime.directory / 'local-corpus.sqlite3'
        with self._db(write=True) as db:
            app_id = db.execute('PRAGMA application_id').fetchone()[0]
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if not app_id and not version and not db.execute('SELECT 1 FROM sqlite_master').fetchone():
                db.execute('''CREATE TABLE sources (
                    project TEXT NOT NULL, snapshot TEXT NOT NULL, payload_hash TEXT NOT NULL,
                    index_version INTEGER NOT NULL, summary TEXT NOT NULL,
                    PRIMARY KEY(project,snapshot))''')
                db.execute('''CREATE TABLE passages (
                    id INTEGER PRIMARY KEY, project TEXT NOT NULL, snapshot TEXT NOT NULL,
                    chapter TEXT NOT NULL, chapter_hash TEXT NOT NULL, title TEXT NOT NULL,
                    start INTEGER NOT NULL, end INTEGER NOT NULL, text TEXT NOT NULL)''')
                db.execute('CREATE INDEX passage_source ON passages(project,snapshot)')
                db.execute('CREATE VIRTUAL TABLE passage_terms USING fts5(terms)')
                db.execute(f'PRAGMA application_id={APP_ID}')
                db.execute('PRAGMA user_version=1')
            elif app_id != APP_ID or version != 1:
                raise LibraryError('本地检索库格式不受支持，原件未被改动。')

    @contextmanager
    def _db(self, *, write=False):
        db = database.connect(self.path, timeout=10, isolation_level=None)
        db.row_factory = database.Row
        try:
            db.execute('PRAGMA temp_store=MEMORY')
            db.execute('PRAGMA cache_size=-4096')
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def _latest(self, db, project, key):
        # Read metadata only; do not deserialize all novels to establish freshness.
        row = db.execute('''SELECT entity FROM lifecycle_events
            WHERE kind='research_snapshot'
            AND json_extract(detail,'$.metadata.project_id')=?
            AND json_extract(detail,'$.snapshot.manifest.source_id')=(SELECT json_extract(detail,'$.snapshot.manifest.source_id') FROM lifecycle_events WHERE kind='research_snapshot' AND entity=?)
            AND json_extract(detail,'$.metadata.platform_id')=(SELECT json_extract(detail,'$.metadata.platform_id') FROM lifecycle_events WHERE kind='research_snapshot' AND entity=?)
            AND json_extract(detail,'$.metadata.book_id')=(SELECT json_extract(detail,'$.metadata.book_id') FROM lifecycle_events WHERE kind='research_snapshot' AND entity=?)
            ORDER BY sequence DESC LIMIT 1''', (project, key, key, key)).fetchone()
        return row is not None and row['entity'] == key

    def _reserve(self, db, project, key, manifest):
        identity = digest(canonical([manifest.source_id, manifest.platform_id, manifest.book_id]))
        if not db.execute("SELECT 1 FROM lifecycle_events WHERE kind='research_source_reserved' AND entity=? AND json_extract(detail,'$.snapshot_id')=?",
                          (identity, key)).fetchone():
            self.runtime._event(db, 'research_source_reserved', identity, {
                'project_id': project, 'snapshot_id': key,
                'chapter_hashes': [c.text_sha256 for c in manifest.chapters],
                'reason': 'local_corpus_research',
            })

    def _source_metadata(self, db, key):
        row = db.execute("SELECT json_extract(detail,'$.payload_hash') AS payload_hash, json_extract(detail,'$.metadata.coverage') AS coverage FROM lifecycle_events WHERE kind='research_snapshot' AND entity=?", (key,)).fetchone()
        return dict(row)

    def build(self, project, key):
        self.intake._project(project)
        with self.runtime._transaction() as runtime_db:
            manifest, texts = self.intake._require_analysis(runtime_db, project, key)
            if not self._latest(runtime_db, project, key):
                raise LibraryError('这份资料已有新版本，请打开最新原件副本后整理。')
            source = self._source_metadata(runtime_db, key)
            if sum(len(t.text) for t in texts.values()) > MAX_CHARACTERS:
                raise LibraryError('这部资料超过本轮本地整理上限，请先分卷导入。')
            # Research and independent evaluation remain disjoint, even without a model.
            self._reserve(runtime_db, project, key, manifest)
            with self._db(write=True) as db:
                old = db.execute('SELECT * FROM sources WHERE project=? AND snapshot=?', (project, key)).fetchone()
                if old and old['payload_hash'] == source['payload_hash'] and old['index_version'] == INDEX_VERSION:
                    return {'reused': True, 'model_calls': 0, **json.loads(old['summary'])}
                rows = db.execute('SELECT id FROM passages WHERE project=? AND snapshot=?', (project, key)).fetchall()
                db.executemany('DELETE FROM passage_terms WHERE rowid=?', [(r['id'],) for r in rows])
                db.execute('DELETE FROM passages WHERE project=? AND snapshot=?', (project, key))
                chapters = []
                count = 0
                for chapter in manifest.chapters:
                    text = texts[chapter.chapter_id].text
                    chapters.append({'chapter_id': chapter.chapter_id, 'title': chapter.title, **chapter_stats(text)})
                    for start in range(0, len(text), CHUNK_SIZE - CHUNK_OVERLAP):
                        excerpt = text[start:start + CHUNK_SIZE]
                        terms = ' '.join(tokens(excerpt))
                        if terms:
                            row = db.execute('INSERT INTO passages(project,snapshot,chapter,chapter_hash,title,start,end,text) VALUES (?,?,?,?,?,?,?,?)',
                                             (project, key, chapter.chapter_id, chapter.text_sha256, chapter.title, start, start + len(excerpt), excerpt))
                            db.execute('INSERT INTO passage_terms(rowid,terms) VALUES (?,?)', (row.lastrowid, terms))
                            count += 1
                        if start + CHUNK_SIZE >= len(text):
                            break
                summary = {'snapshot_id': key, 'title': manifest.title, 'chapters': len(chapters),
                           'characters': sum(c['characters'] for c in chapters), 'passages': count,
                           'paragraphs': sum(c['paragraphs'] for c in chapters),
                           'repeated_paragraphs': sum(c['repeated_paragraphs'] for c in chapters),
                           'coverage': source['coverage']}
                # Detailed per-chapter rows are unnecessary for retrieval; bounded summary stays small.
                db.execute('INSERT OR REPLACE INTO sources VALUES (?,?,?,?,?)',
                           (project, key, source['payload_hash'], INDEX_VERSION, canonical(summary)))
                return {'reused': False, 'model_calls': 0, **summary}

    def status(self, project):
        self.intake._project(project)
        with self._db() as db:
            count = db.execute('SELECT count(*) FROM sources WHERE project=? AND index_version=?', (project, INDEX_VERSION)).fetchone()[0]
        return {'indexed_snapshots': count, 'model_calls': 0, 'search_kind': 'keywords', 'rebuildable': True}

    def search(self, project, request):
        self.intake._project(project)
        req = LocalSearch.model_validate(request)
        words = list(dict.fromkeys(tokens(req.query)))
        if not words:
            raise LibraryError('请输入至少两个连续汉字，或英文关键词。')
        # Only generated alphanumeric/CJK terms reach MATCH, never user operators.
        query = ' AND '.join('"' + word + '"' for word in words)
        with self._db() as db:
            candidates = db.execute('''SELECT p.*,s.payload_hash,s.summary FROM passage_terms
                JOIN passages p ON p.id=passage_terms.rowid
                JOIN sources s ON s.project=p.project AND s.snapshot=p.snapshot
                WHERE passage_terms MATCH ? AND p.project=? AND s.index_version=?
                ORDER BY rank,p.id LIMIT ?''', (query, project, INDEX_VERSION, MAX_CANDIDATES + 1)).fetchall()
        limited = len(candidates) > MAX_CANDIDATES
        candidates = candidates[:MAX_CANDIDATES]
        groups = {}
        for row in candidates:
            groups.setdefault(row['snapshot'], []).append(row)
        valid = {}
        skipped = 0
        with self.runtime._transaction() as runtime_db:
            for index, (key, rows) in enumerate(groups.items()):
                if index >= MAX_SOURCE_CHECKS:
                    limited = True
                    break
                try:
                    if not self._latest(runtime_db, project, key):
                        skipped += 1
                        continue
                    manifest, texts = self.intake._require_analysis(runtime_db, project, key)
                except LibraryError:
                    skipped += 1
                    continue
                self._reserve(runtime_db, project, key, manifest)
                source = self._source_metadata(runtime_db, key)
                hashes = {c.chapter_id: c.text_sha256 for c in manifest.chapters}
                for row in rows:
                    text = texts.get(row['chapter'])
                    if (source['payload_hash'] != row['payload_hash'] or text is None or
                        hashes.get(row['chapter']) != row['chapter_hash'] or text.text[row['start']:row['end']] != row['text']):
                        with self._db(write=True) as db:
                            db.execute('UPDATE sources SET index_version=0 WHERE project=? AND snapshot=?', (project, key))
                        raise LibraryError('检索内容与原件不一致，请重新整理资料。')
                    valid[row['id']] = (manifest.title, manifest.remote_processing_allowed)
                # Keep at most one source book's restored text in memory.
                del texts, source
        results = []
        used = 0
        for row in candidates:
            if row['id'] not in valid:
                continue
            if len(results) >= req.limit or used + len(row['text']) > req.max_characters:
                limited = True
                continue
            # Adjacent overlapping passages are not independent evidence.
            if any(item['snapshot_id'] == row['snapshot'] and item['chapter_id'] == row['chapter'] and
                   max(item['start'], row['start']) < min(item['end'], row['end']) for item in results):
                continue
            title, remote = valid[row['id']]
            results.append({'snapshot_id': row['snapshot'], 'book_title': title, 'chapter_id': row['chapter'],
                            'chapter_title': row['title'], 'start': row['start'], 'end': row['end'],
                            'text': row['text'], 'remote_processing_allowed': remote})
            used += len(row['text'])
        return {'items': results, 'returned_characters': used, 'model_calls': 0,
                'limited': limited, 'skipped_sources': skipped,
                'coverage': 'indexed_current_project_only'}
