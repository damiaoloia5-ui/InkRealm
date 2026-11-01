"""Construct real pre-v17 schemas for historical migration tests."""
from engine.article_revision_schema import ORIGINAL_VERSION_DDL, replace_version_table


def restore_v16_version_table(db,*,drop_derived_index=False):
    if db.in_transaction:raise AssertionError('Fixture conversion must precede writes')
    db.execute('PRAGMA foreign_keys=OFF')
    db.execute('BEGIN IMMEDIATE')
    # Historical fixtures must not retain tables introduced after their version.
    for table in ('world_heads','world_selections','world_versions'):
        db.execute('DROP TABLE IF EXISTS '+table)
    if drop_derived_index:
        db.execute('DROP TRIGGER document_versions_no_delete')
        db.execute("DELETE FROM document_versions WHERE status<>'original'")
    replace_version_table(db,ORIGINAL_VERSION_DDL)
