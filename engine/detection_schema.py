"""Additive v14 evidence archive; report mappings never modify manuscripts."""
DETECTION_DDL = [
    '''CREATE TABLE detection_reports (id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
       document_id TEXT, version_id TEXT, source_hash TEXT, submission_hash TEXT,
       report_hash TEXT NOT NULL, payload TEXT NOT NULL, fingerprint TEXT NOT NULL,
       created_at TEXT NOT NULL, CHECK((document_id IS NULL)=(version_id IS NULL)))''',
    '''CREATE TRIGGER detection_reports_no_update BEFORE UPDATE ON detection_reports
       BEGIN SELECT RAISE(ABORT,'detection evidence is immutable'); END''',
    '''CREATE TRIGGER detection_reports_no_delete BEFORE DELETE ON detection_reports
       BEGIN SELECT RAISE(ABORT,'detection evidence is retained'); END''',
]
DETECTION_BLOB_QUERY = ('SELECT project_id,report_hash AS content_hash FROM detection_reports UNION '
                        'SELECT project_id,source_hash AS content_hash FROM detection_reports WHERE source_hash IS NOT NULL UNION '
                        'SELECT project_id,submission_hash AS content_hash FROM detection_reports WHERE submission_hash IS NOT NULL')
