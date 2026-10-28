"""Schema v11: immutable evidence-bound memory readiness releases."""

READY_RELEASE_DDL=[
    '''CREATE TABLE memory_ready_releases (
       project_id TEXT NOT NULL, branch_id TEXT NOT NULL, request_id TEXT NOT NULL,
       epoch INTEGER NOT NULL, manuscript_revision INTEGER NOT NULL, memory_revision INTEGER NOT NULL,
       review_seq INTEGER NOT NULL, checkpoint_seq INTEGER NOT NULL,
       fingerprint TEXT NOT NULL, replay_hash TEXT NOT NULL, payload TEXT NOT NULL, created_at TEXT NOT NULL,
       PRIMARY KEY(project_id,branch_id,request_id),
       FOREIGN KEY(project_id,branch_id,epoch) REFERENCES memory_rebuilds(project_id,branch_id,epoch))''',
]
for _operation in ('UPDATE','DELETE'):
    READY_RELEASE_DDL.append(f'''CREATE TRIGGER memory_ready_releases_no_{_operation.lower()} BEFORE {_operation} ON memory_ready_releases
       BEGIN SELECT RAISE(ABORT,'memory readiness releases are immutable'); END''')
