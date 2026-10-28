"""Schema v4 additions; earlier schema definitions remain unchanged."""

PREFERENCE_DDL = [
    '''CREATE TABLE preference_events (id TEXT PRIMARY KEY, project_id TEXT NOT NULL,
       chapter_id TEXT NOT NULL, document_version TEXT NOT NULL,
       actor TEXT NOT NULL CHECK(actor IN ('author','model','reader')),
       action TEXT NOT NULL CHECK(action IN ('accepted','rejected','edited','requested')),
       payload TEXT NOT NULL, fingerprint TEXT NOT NULL, created_at TEXT NOT NULL,
       UNIQUE(project_id,id),
       FOREIGN KEY(project_id,chapter_id,document_version) REFERENCES versions(project_id,chapter_id,id))''',
    '''CREATE TABLE style_preferences (id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
       payload TEXT NOT NULL, fingerprint TEXT NOT NULL,
       status TEXT NOT NULL DEFAULT 'proposed' CHECK(status IN ('proposed','active','revoked')),
       revision INTEGER NOT NULL DEFAULT 0 CHECK(revision>=0), confirmed_by TEXT,
       UNIQUE(project_id,id))''',
    '''CREATE TABLE preference_heads (project_id TEXT PRIMARY KEY REFERENCES projects(id),
       revision INTEGER NOT NULL CHECK(revision>=0))''',
    '''CREATE TABLE preference_changes (project_id TEXT NOT NULL, revision INTEGER NOT NULL,
       request_id TEXT NOT NULL, preference_id TEXT NOT NULL,
       operation TEXT NOT NULL CHECK(operation IN ('activate','revoke')),
       payload TEXT NOT NULL, fingerprint TEXT NOT NULL, created_at TEXT NOT NULL,
       PRIMARY KEY(project_id,revision), UNIQUE(project_id,request_id),
       FOREIGN KEY(project_id,preference_id) REFERENCES style_preferences(project_id,id))''',
    '''CREATE TABLE preference_releases (id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
       revision INTEGER NOT NULL, payload TEXT NOT NULL, fingerprint TEXT NOT NULL, created_at TEXT NOT NULL,
       UNIQUE(project_id,id))''',
    '''CREATE TRIGGER preference_identity_no_update BEFORE UPDATE OF id,project_id,payload,fingerprint ON style_preferences
       BEGIN SELECT RAISE(ABORT,'preference identity is immutable'); END''',
    '''CREATE TRIGGER preference_no_delete BEFORE DELETE ON style_preferences
       BEGIN SELECT RAISE(ABORT,'preferences are retained'); END''',
]
for _table in ('preference_events', 'preference_changes', 'preference_releases'):
    for _operation in ('UPDATE', 'DELETE'):
        PREFERENCE_DDL.append(f'''CREATE TRIGGER {_table}_no_{_operation.lower()} BEFORE {_operation} ON {_table}
            BEGIN SELECT RAISE(ABORT,'preference history is immutable'); END''')
