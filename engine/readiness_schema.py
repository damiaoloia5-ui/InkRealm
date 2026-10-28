"""Schema v8: conservative invalidation and durable rebuild work, not a ready publisher."""

READINESS_DDL = [
    '''CREATE TABLE branch_memory_state (
       project_id TEXT NOT NULL REFERENCES projects(id), branch_id TEXT NOT NULL,
       epoch INTEGER NOT NULL CHECK(epoch>0), target_revision INTEGER NOT NULL CHECK(target_revision>=0),
       target_memory_revision INTEGER NOT NULL CHECK(target_memory_revision>=0),
       dirty_from INTEGER NOT NULL CHECK(dirty_from>=1),
       status TEXT NOT NULL CHECK(status='dirty'),
       PRIMARY KEY(project_id,branch_id))''',
    '''CREATE TABLE memory_rebuilds (
       project_id TEXT NOT NULL, branch_id TEXT NOT NULL, epoch INTEGER NOT NULL,
       target_revision INTEGER NOT NULL, target_memory_revision INTEGER NOT NULL,
       dirty_from INTEGER NOT NULL, cause TEXT NOT NULL, source_ref TEXT NOT NULL,
       status TEXT NOT NULL CHECK(status IN ('pending','rebuilding','paused_budget','failed','needs_input','superseded')),
       checkpoint_seq INTEGER NOT NULL DEFAULT 0 CHECK(checkpoint_seq>=0), checkpoint TEXT NOT NULL DEFAULT '{}',
       PRIMARY KEY(project_id,branch_id,epoch),
       FOREIGN KEY(project_id,branch_id) REFERENCES branch_memory_state(project_id,branch_id))''',
    '''CREATE TRIGGER rebuild_identity_no_update BEFORE UPDATE OF
       project_id,branch_id,epoch,target_revision,target_memory_revision,dirty_from,cause,source_ref ON memory_rebuilds
       BEGIN SELECT RAISE(ABORT,'rebuild target is immutable'); END''',
    '''CREATE TRIGGER rebuild_no_delete BEFORE DELETE ON memory_rebuilds
       BEGIN SELECT RAISE(ABORT,'rebuild history is retained'); END''',
]


def invalidate(db, project_id, branch_id, *, revision, memory_revision, dirty_from, cause, source_ref):
    """Caller must hold the same write transaction as the source change."""
    row = db.execute('SELECT * FROM branch_memory_state WHERE project_id=? AND branch_id=?',
                     (project_id, branch_id)).fetchone()
    epoch = row['epoch'] + 1 if row else 1
    dirty_from = min(dirty_from, row['dirty_from']) if row else dirty_from
    db.execute("UPDATE memory_rebuilds SET status='superseded' WHERE project_id=? AND branch_id=?",
               (project_id, branch_id))
    db.execute('INSERT INTO branch_memory_state VALUES (?,?,?,?,?,?,?) ON CONFLICT(project_id,branch_id) '
               'DO UPDATE SET epoch=excluded.epoch,target_revision=excluded.target_revision,'
               'target_memory_revision=excluded.target_memory_revision,dirty_from=excluded.dirty_from,status=excluded.status',
               (project_id, branch_id, epoch, revision, memory_revision, dirty_from, 'dirty'))
    db.execute('INSERT INTO memory_rebuilds (project_id,branch_id,epoch,target_revision,target_memory_revision,'
               'dirty_from,cause,source_ref,status) VALUES (?,?,?,?,?,?,?,?,?)',
               (project_id, branch_id, epoch, revision, memory_revision, dirty_from, cause, source_ref, 'pending'))


def seed_existing(db):
    # Existing accepted prose/memory has never passed a rebuild coverage audit.
    for row in db.execute('SELECT p.*,coalesce(m.revision,0) AS memory_revision FROM projects p '
                          'LEFT JOIN memory_heads m ON p.id=m.project_id AND p.branch_id=m.branch_id').fetchall():
        if row['active_revision'] or row['memory_revision']:
            invalidate(db, row['id'], row['branch_id'], revision=row['active_revision'],
                       memory_revision=row['memory_revision'], dirty_from=1, cause='migration', source_ref='schema-v8')
