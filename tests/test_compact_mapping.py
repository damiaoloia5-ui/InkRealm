import codecs
import random
import unittest
from unittest.mock import patch
from engine.text_import import decode_source, original_byte_span
from engine.documents import _verified_mappings, _remember_mapping
from tests import test_documents as fixtures


class CompactMappingTests(unittest.TestCase):
    def test_v1_v2_every_boundary_and_random_span(self):
        text = ('中a😀\r\n\rZ\n' * 150) + '末'
        for encoding in ('utf-8-sig', 'utf-16', 'utf-16-le', 'utf-16-be', 'gb18030'):
            raw = text.encode(encoding)
            old_text, old = decode_source(raw, encoding, mapping_version=1)
            new_text, new = decode_source(raw, encoding)
            self.assertEqual(new_text, old_text)
            for i in range(len(new_text) + 1):
                self.assertEqual(original_byte_span(new, i, i), original_byte_span(old, i, i))
            rng = random.Random(3)
            for _ in range(100):
                start, end = sorted(rng.choices(range(len(new_text) + 1), k=2))
                self.assertEqual(original_byte_span(new, start, end), original_byte_span(old, start, end))

    def test_mapping_validation_cache_keeps_hashes_only_and_checks_blobs_each_time(self):
        f = fixtures.DocumentTests(); f.setUp(); self.addCleanup(f.doCleanups)
        _verified_mappings.clear()
        f.store.map_span(f.p, f.article['id'], 0, 1)
        with patch('engine.documents.decode_source', side_effect=AssertionError('decoded again')):
            f.store.map_span(f.p, f.article['id'], 1, 2)
        for i in range(100): _remember_mapping((str(i), 'a', 'b'))
        self.assertLessEqual(len(_verified_mappings), 64)
        self.assertTrue(all(value is True for value in _verified_mappings.values()))

    def test_existing_v1_import_remains_idempotent(self):
        f = fixtures.DocumentTests(); f.setUp(); self.addCleanup(f.doCleanups)
        from engine import documents
        with patch.object(documents, 'decode_source', side_effect=lambda raw, encoding: decode_source(raw, encoding, mapping_version=1)):
            old = f.ingest()
        self.assertEqual(f.ingest(document_id=old['id']), old)
        f.store.map_span(f.p, old['id'], 0, 3)
