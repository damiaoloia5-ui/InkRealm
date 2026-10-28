"""Schema v9: immutable author review receipts for one rebuild target."""

REBUILD_REVIEW_DDL = [
    '''CREATE TABLE rebuild_reviews (
       project_id TEXT NOT NULL, branch_id TEXT NOT NULL, epoch INTEGER NOT NULL,
       request_id TEXT NOT NULL, fingerprint TEXT NOT NULL,
       chapter_id TEXT NOT NULL, version_id TEXT NOT NULL,
       start_offset INTEGER NOT NULL CHECK(start_offset>=0),
       end_offset INTEGER NOT NULL CHECK(end_offset>=start_offset),
       supersedes TEXT, payload TEXT NOT NULL, created_at TEXT NOT NULL,
       PRIMARY KEY(project_id,branch_id,request_id), UNIQUE(project_id,branch_id,supersedes),
       FOREIGN KEY(project_id,branch_id,epoch) REFERENCES memory_rebuilds(project_id,branch_id,epoch),
       FOREIGN KEY(project_id,chapter_id,version_id) REFERENCES versions(project_id,chapter_id,id),
       FOREIGN KEY(project_id,branch_id,supersedes) REFERENCES rebuild_reviews(project_id,branch_id,request_id))''',
    '''CREATE INDEX rebuild_review_target ON rebuild_reviews(project_id,branch_id,epoch,chapter_id)''',
]
for _action in ('UPDATE', 'DELETE'):
    REBUILD_REVIEW_DDL.append(f'''CREATE TRIGGER rebuild_reviews_no_{_action.lower()} BEFORE {_action} ON rebuild_reviews
       BEGIN SELECT RAISE(ABORT,'rebuild review receipts are immutable'); END''')
