"""Immutable source snapshots and working-branch events for sequential refinement."""
LONGFORM_DDL=[
    '''CREATE TABLE longform_batches (id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
       payload TEXT NOT NULL, fingerprint TEXT NOT NULL, created_at TEXT NOT NULL, UNIQUE(project_id,id))''',
    '''CREATE TABLE longform_sources (batch_id TEXT NOT NULL, project_id TEXT NOT NULL, document_id TEXT NOT NULL,
       version_id TEXT NOT NULL, content_hash TEXT NOT NULL, payload TEXT NOT NULL,
       PRIMARY KEY(batch_id,document_id), FOREIGN KEY(project_id,batch_id) REFERENCES longform_batches(project_id,id))''',
    '''CREATE TABLE longform_events (request_id TEXT PRIMARY KEY, batch_id TEXT NOT NULL, project_id TEXT NOT NULL,
       revision INTEGER NOT NULL CHECK(revision>0), kind TEXT NOT NULL, payload TEXT NOT NULL,
       content_hash TEXT, fingerprint TEXT NOT NULL, created_at TEXT NOT NULL, UNIQUE(batch_id,revision),
       FOREIGN KEY(project_id,batch_id) REFERENCES longform_batches(project_id,id))''',
    '''CREATE TABLE longform_outputs (id TEXT PRIMARY KEY, batch_id TEXT NOT NULL, project_id TEXT NOT NULL,
       document_id TEXT NOT NULL, source_version TEXT NOT NULL, content_hash TEXT NOT NULL,
       chapter_id TEXT, chapter_version_id TEXT, UNIQUE(batch_id,document_id),
       FOREIGN KEY(project_id,batch_id) REFERENCES longform_batches(project_id,id),
       FOREIGN KEY(project_id,chapter_id,chapter_version_id) REFERENCES versions(project_id,chapter_id,id))''',
    '''CREATE TABLE longform_acceptances (request_id TEXT PRIMARY KEY, batch_id TEXT NOT NULL UNIQUE,
       project_id TEXT NOT NULL, fingerprint TEXT NOT NULL, payload TEXT NOT NULL, created_at TEXT NOT NULL,
       FOREIGN KEY(project_id,batch_id) REFERENCES longform_batches(project_id,id))''',
]
for table in ('longform_batches','longform_sources','longform_events','longform_outputs','longform_acceptances'):
    for operation in ('UPDATE','DELETE'):
        LONGFORM_DDL.append(f'''CREATE TRIGGER {table}_no_{operation.lower()} BEFORE {operation} ON {table}
            BEGIN SELECT RAISE(ABORT,'longform history is immutable'); END''')

LONGFORM_BLOB_QUERY=('SELECT project_id,content_hash FROM longform_sources UNION '
    'SELECT project_id,content_hash FROM longform_events WHERE content_hash IS NOT NULL UNION '
    'SELECT project_id,content_hash FROM longform_outputs')
