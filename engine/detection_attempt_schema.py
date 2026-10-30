"""V15 append-only manual detection ledger, separate from network execution."""
ATTEMPT_DDL = [
    '''CREATE TABLE detection_groups (id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
       payload TEXT NOT NULL, fingerprint TEXT NOT NULL, created_at TEXT NOT NULL)''',
    '''CREATE TABLE detection_attempts (id TEXT PRIMARY KEY, group_id TEXT NOT NULL REFERENCES detection_groups(id),
       payload TEXT NOT NULL, fingerprint TEXT NOT NULL, created_at TEXT NOT NULL)''',
    '''CREATE TABLE detection_outcomes (id TEXT PRIMARY KEY, attempt_id TEXT NOT NULL UNIQUE REFERENCES detection_attempts(id),
       payload TEXT NOT NULL, fingerprint TEXT NOT NULL, created_at TEXT NOT NULL)''',
    '''CREATE TABLE detection_attempt_reports (attempt_id TEXT NOT NULL REFERENCES detection_attempts(id),
       report_id TEXT NOT NULL UNIQUE REFERENCES detection_reports(id), PRIMARY KEY(attempt_id,report_id))''',
]
for table in ('detection_groups','detection_attempts','detection_outcomes','detection_attempt_reports'):
    for operation in ('UPDATE','DELETE'):
        ATTEMPT_DDL.append(f'''CREATE TRIGGER {table}_no_{operation.lower()} BEFORE {operation} ON {table}
            BEGIN SELECT RAISE(ABORT,'detection ledger is immutable'); END''')
