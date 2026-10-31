"""Schema v17 keeps accepted article derivatives in the version index."""
import json
from engine.document_schema import DOCUMENT_DDL

ORIGINAL_VERSION_DDL=next(sql for sql in DOCUMENT_DDL if sql.startswith('CREATE TABLE document_versions '))
ARTICLE_VERSION_DDL=ORIGINAL_VERSION_DDL.replace("CHECK(status='original')","CHECK(status IN ('original','refined','longform'))")


def replace_version_table(db,statement=ARTICLE_VERSION_DDL):
    # Caller owns a transaction, explicit pre-upgrade backup, and final FK check.
    # Foreign keys must be disabled before BEGIN when existing jobs reference this table.
    db.execute('CREATE TEMP TABLE article_version_copy AS SELECT * FROM document_versions ORDER BY rowid')
    db.execute('DROP TABLE document_versions')
    db.execute(statement)
    db.execute('INSERT INTO document_versions SELECT * FROM article_version_copy')
    db.execute('DROP TABLE article_version_copy')
    for sql in DOCUMENT_DDL:
        if sql.startswith('CREATE TRIGGER document_versions_'):db.execute(sql)


def record_article_version(db,project,document,version,content_hash,kind):
    original=db.execute('SELECT id FROM document_imports WHERE project_id=? AND document_id=?',(project,document)).fetchone()
    if original is None:raise ValueError('文章派生版本缺少原件记录。')
    db.execute('INSERT INTO document_versions VALUES (?,?,?,?,?,?)',(version,project,document,content_hash,original[0],kind))


def backfill_article_versions(db):
    entries=[];counts={}
    for row in db.execute('SELECT o.*,a.created_at FROM longform_outputs o JOIN longform_acceptances a ON a.batch_id=o.batch_id '
                          'WHERE o.chapter_id IS NULL').fetchall():
        entries.append((row['created_at'],row['id'],row['project_id'],row['document_id'],row['content_hash'],'longform'))
    for row in db.execute('SELECT r.*,j.article_document_id,min(a.created_at) AS accepted_at FROM refinement_candidates r JOIN refinement_jobs j ON j.id=r.job_id '
                          'JOIN refinement_acceptances a ON a.candidate_id=r.id WHERE r.chapter_id IS NULL GROUP BY r.id').fetchall():
        payload=json.loads(row['payload'])
        document=row['article_document_id']
        if payload['scope']['basis']['task']['document_id']!=document:raise ValueError('旧精修来源记录不一致。')
        entries.append((row['accepted_at'],row['id'],row['project_id'],document,row['content_hash'],'refined'))
        key=(row['project_id'],document);counts[key]=counts.get(key,0)+1
    for _,version,project,document,content_hash,kind in sorted(entries):
        record_article_version(db,project,document,version,content_hash,kind)
    # V13 acceptance did not advance article revision. Invalidate preparations based on those old heads.
    for (project,document),count in counts.items():
        db.execute('UPDATE text_documents SET active_revision=active_revision+? WHERE project_id=? AND id=?',(count,project,document))
