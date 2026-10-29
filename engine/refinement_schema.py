"""Derived refinement snapshots and explicit author receipts."""
REFINEMENT_DDL = [
    '''CREATE TABLE refinement_candidates (id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
       job_id TEXT NOT NULL REFERENCES refinement_jobs(id), call_id TEXT NOT NULL,
       content_hash TEXT NOT NULL, payload TEXT NOT NULL, fingerprint TEXT NOT NULL,
       chapter_id TEXT, chapter_version_id TEXT, created_at TEXT NOT NULL,
       FOREIGN KEY(project_id,chapter_id,chapter_version_id) REFERENCES versions(project_id,chapter_id,id))''',
    '''CREATE TABLE refinement_acceptances (request_id TEXT PRIMARY KEY, project_id TEXT NOT NULL,
       candidate_id TEXT NOT NULL REFERENCES refinement_candidates(id), fingerprint TEXT NOT NULL,
       review TEXT NOT NULL, created_at TEXT NOT NULL)''',
]
for table in ('refinement_candidates', 'refinement_acceptances'):
    for operation in ('UPDATE', 'DELETE'):
        REFINEMENT_DDL.append(f'''CREATE TRIGGER {table}_no_{operation.lower()} BEFORE {operation} ON {table}
            BEGIN SELECT RAISE(ABORT,'refinement history is immutable'); END''')
