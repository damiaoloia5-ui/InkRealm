"""Schema v10: memory withdrawals are immutable revisioned events."""

RETIREMENT_DDL = [
    '''CREATE TABLE memory_retirements (
       project_id TEXT NOT NULL, branch_id TEXT NOT NULL, record_id TEXT NOT NULL,
       revision INTEGER NOT NULL, reason TEXT NOT NULL,
       PRIMARY KEY(project_id,branch_id,record_id),
       FOREIGN KEY(project_id,branch_id,record_id) REFERENCES memory_records(project_id,branch_id,id),
       FOREIGN KEY(project_id,branch_id,revision) REFERENCES memory_batches(project_id,branch_id,revision))''',
]
for _operation in ('UPDATE','DELETE'):
    RETIREMENT_DDL.append(f'''CREATE TRIGGER memory_retirements_no_{_operation.lower()} BEFORE {_operation} ON memory_retirements
       BEGIN SELECT RAISE(ABORT,'memory withdrawals are immutable'); END''')


def retired_ids(db, project_id, branch_id, *, memory_revision=None, base_revision=None):
    sql = ('SELECT r.record_id FROM memory_retirements r JOIN memory_batches b '
           'ON b.project_id=r.project_id AND b.branch_id=r.branch_id AND b.revision=r.revision '
           'WHERE r.project_id=? AND r.branch_id=?')
    args = [project_id,branch_id]
    if memory_revision is not None:
        sql += ' AND r.revision<=?'; args.append(memory_revision)
    if base_revision is not None:
        sql += ' AND b.base_revision<=?'; args.append(base_revision)
    return {row['record_id'] for row in db.execute(sql,args)}
