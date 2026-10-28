"""Schema v6: immutable typed records and their scoped dependency edges."""

MEMORY_DDL = [
    '''CREATE TABLE memory_heads (project_id TEXT NOT NULL REFERENCES projects(id), branch_id TEXT NOT NULL,
       revision INTEGER NOT NULL CHECK(revision>=0), PRIMARY KEY(project_id,branch_id))''',
    '''CREATE TABLE memory_batches (project_id TEXT NOT NULL REFERENCES projects(id), branch_id TEXT NOT NULL,
       revision INTEGER NOT NULL CHECK(revision>0), base_revision INTEGER NOT NULL CHECK(base_revision>=0),
       request_id TEXT NOT NULL, fingerprint TEXT NOT NULL, created_at TEXT NOT NULL,
       PRIMARY KEY(project_id,branch_id,revision), UNIQUE(project_id,branch_id,request_id))''',
    '''CREATE TABLE memory_records (id TEXT PRIMARY KEY, project_id TEXT NOT NULL, branch_id TEXT NOT NULL,
       revision INTEGER NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('entity','alias','assertion','event','knowledge')),
       chapter_id TEXT, version_id TEXT, payload TEXT NOT NULL,
       CHECK((kind='entity' AND chapter_id IS NULL AND version_id IS NULL) OR
             (kind<>'entity' AND chapter_id IS NOT NULL AND version_id IS NOT NULL)),
       UNIQUE(project_id,branch_id,id),
       FOREIGN KEY(project_id,branch_id,revision) REFERENCES memory_batches(project_id,branch_id,revision),
       FOREIGN KEY(project_id,chapter_id,version_id) REFERENCES versions(project_id,chapter_id,id))''',
    '''CREATE INDEX memory_kind_revision ON memory_records(project_id,branch_id,kind,revision)''',
    '''CREATE TABLE memory_links (project_id TEXT NOT NULL, branch_id TEXT NOT NULL,
       source_id TEXT NOT NULL, target_id TEXT NOT NULL, relation TEXT NOT NULL,
       PRIMARY KEY(project_id,branch_id,source_id,target_id,relation),
       FOREIGN KEY(project_id,branch_id,source_id) REFERENCES memory_records(project_id,branch_id,id),
       FOREIGN KEY(project_id,branch_id,target_id) REFERENCES memory_records(project_id,branch_id,id))''',
    '''CREATE INDEX memory_link_target ON memory_links(project_id,branch_id,target_id,relation)''',
]
for _table in ('memory_batches', 'memory_records', 'memory_links'):
    for _operation in ('UPDATE', 'DELETE'):
        MEMORY_DDL.append(f'''CREATE TRIGGER {_table}_no_{_operation.lower()} BEFORE {_operation} ON {_table}
            BEGIN SELECT RAISE(ABORT,'memory history is immutable'); END''')
