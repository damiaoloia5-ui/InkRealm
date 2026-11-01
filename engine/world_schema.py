"""Schema 18: author setting versions, distinct from accepted-prose assertions."""
WORLD_DDL=[
    '''CREATE TABLE world_versions (id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
       branch_id TEXT NOT NULL, parent_id TEXT REFERENCES world_versions(id), base_revision INTEGER NOT NULL,
       memory_revision INTEGER NOT NULL, world_revision INTEGER NOT NULL, payload TEXT NOT NULL,
       content_hash TEXT NOT NULL, fingerprint TEXT NOT NULL, created_at TEXT NOT NULL)''',
    '''CREATE TABLE world_selections (request_id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
       branch_id TEXT NOT NULL, revision INTEGER NOT NULL, version_id TEXT REFERENCES world_versions(id),
       fingerprint TEXT NOT NULL, note TEXT NOT NULL, created_at TEXT NOT NULL,
       UNIQUE(project_id,branch_id,revision))''',
    '''CREATE TABLE world_heads (project_id TEXT NOT NULL REFERENCES projects(id), branch_id TEXT NOT NULL,
       revision INTEGER NOT NULL, version_id TEXT REFERENCES world_versions(id), PRIMARY KEY(project_id,branch_id))''',
]
for _table in ('world_versions','world_selections'):
    for _operation in ('UPDATE','DELETE'):
        WORLD_DDL.append(f'''CREATE TRIGGER {_table}_no_{_operation.lower()} BEFORE {_operation} ON {_table}
            BEGIN SELECT RAISE(ABORT,'world history is immutable'); END''')
