"""Additive v7 planning history, independent of accepted story facts."""
PLAN_DDL=[
    '''CREATE TABLE plan_versions (id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
       branch_id TEXT NOT NULL, parent_id TEXT, base_plan_revision INTEGER NOT NULL CHECK(base_plan_revision>=0),
       base_manuscript_revision INTEGER NOT NULL CHECK(base_manuscript_revision>=0),
       payload TEXT NOT NULL, content_hash TEXT NOT NULL, fingerprint TEXT NOT NULL,
       created_by TEXT NOT NULL CHECK(created_by IN ('author','model')), source_run_id TEXT, created_at TEXT NOT NULL,
       UNIQUE(project_id,branch_id,id),
       FOREIGN KEY(project_id,branch_id,parent_id) REFERENCES plan_versions(project_id,branch_id,id))''',
    '''CREATE TABLE plan_heads (project_id TEXT NOT NULL REFERENCES projects(id), branch_id TEXT NOT NULL,
       revision INTEGER NOT NULL CHECK(revision>=1), version_id TEXT,
       PRIMARY KEY(project_id,branch_id),
       FOREIGN KEY(project_id,branch_id,version_id) REFERENCES plan_versions(project_id,branch_id,id))''',
    '''CREATE TABLE plan_selections (request_id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
       branch_id TEXT NOT NULL, revision INTEGER NOT NULL CHECK(revision>=1), previous_version TEXT,
       version_id TEXT, fingerprint TEXT NOT NULL, created_at TEXT NOT NULL,
       UNIQUE(project_id,branch_id,revision),
       FOREIGN KEY(project_id,branch_id,previous_version) REFERENCES plan_versions(project_id,branch_id,id),
       FOREIGN KEY(project_id,branch_id,version_id) REFERENCES plan_versions(project_id,branch_id,id))''',
]
for _table in ('plan_versions','plan_selections'):
    for _operation in ('UPDATE','DELETE'):
        PLAN_DDL.append(f'''CREATE TRIGGER {_table}_no_{_operation.lower()} BEFORE {_operation} ON {_table}
           BEGIN SELECT RAISE(ABORT,'planning history is immutable'); END''')
