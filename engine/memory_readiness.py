"""Durable invalidation and evidence-bound readiness; model admission is separate."""
import json

from engine.library import LibraryError, RevisionConflict


class MemoryReadiness:
    def __init__(self, library):
        self.library = library

    def _branch(self, db, project_id, branch_id):
        project = self.library.project(db, project_id)
        self.library.identifier(branch_id)
        if project['branch_id'] != branch_id:
            raise LibraryError('分支不属于当前作品。')
        return project

    def _state(self, db, project_id, branch_id):
        project = self._branch(db, project_id, branch_id)
        head = db.execute('SELECT revision FROM memory_heads WHERE project_id=? AND branch_id=?',
                          (project_id, branch_id)).fetchone()
        row = db.execute('SELECT * FROM branch_memory_state WHERE project_id=? AND branch_id=?',
                         (project_id, branch_id)).fetchone()
        release=db.execute('SELECT * FROM memory_ready_releases WHERE project_id=? AND branch_id=? ORDER BY rowid DESC LIMIT 1',
                           (project_id,branch_id)).fetchone()
        ready=False
        if release and row:
            review_seq=db.execute('SELECT coalesce(max(rowid),0) FROM rebuild_reviews WHERE project_id=? AND branch_id=? AND epoch=?',
                                  (project_id,branch_id,row['epoch'])).fetchone()[0]
            job=db.execute('SELECT checkpoint_seq,status FROM memory_rebuilds WHERE project_id=? AND branch_id=? AND epoch=?',
                           (project_id,branch_id,row['epoch'])).fetchone()
            ready=bool(job and job['status'] not in ('failed','paused_budget','needs_input','superseded') and
                (release['epoch'],release['manuscript_revision'],release['memory_revision'],release['review_seq'],release['checkpoint_seq'])==
                (row['epoch'],project['active_revision'],head['revision'] if head else 0,review_seq,job['checkpoint_seq']))
        return {'project_id': project_id, 'branch_id': branch_id, 'epoch': row['epoch'] if row else 0,
                'manuscript_revision': project['active_revision'], 'memory_revision': head['revision'] if head else 0,
                'status': 'ready' if ready else row['status'] if row else 'uninitialized',
                'dirty_from': row['dirty_from'] if row else None, 'generation_ready': False,
                'memory_ready':ready,'ready_release_id':release['request_id'] if ready else None}

    def state(self, project_id, branch_id):
        with self.library.connection() as db:
            db.execute('BEGIN')
            return self._state(db, project_id, branch_id)

    def recheck(self, snapshot):
        if not isinstance(snapshot, dict):
            raise LibraryError('缺少记忆状态快照。')
        if self.state(snapshot.get('project_id'), snapshot.get('branch_id')) != snapshot:
            raise RevisionConflict('正文、记忆或重建 epoch 已变化；旧结果只能保留为过期候选。')
        return True

    def jobs(self, project_id, branch_id):
        with self.library.connection() as db:
            self._branch(db, project_id, branch_id)
            return [self._decode(row) for row in db.execute(
                'SELECT * FROM memory_rebuilds WHERE project_id=? AND branch_id=? ORDER BY epoch DESC',
                (project_id, branch_id))]

    @staticmethod
    def _decode(row):
        result = dict(row)
        result['checkpoint'] = json.loads(result['checkpoint'])
        return result

    def checkpoint(self, project_id, branch_id, *, epoch, expected_seq, status, checkpoint):
        if type(epoch) is not int or epoch < 1 or type(expected_seq) is not int or expected_seq < 0:
            raise LibraryError('epoch/检查点序号无效。')
        if status not in ('rebuilding', 'paused_budget', 'failed', 'needs_input') or not isinstance(checkpoint, dict):
            raise LibraryError('重建状态或检查点无效；不能据此发布 ready。')
        try:
            encoded = json.dumps(checkpoint, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
        except (ValueError, TypeError, RecursionError) as exc:
            raise LibraryError('检查点必须是有限 JSON。') from exc
        if len(encoded.encode('utf-8')) > 65536:
            raise LibraryError('检查点超过 64 KiB；请只保存范围与进度引用。')
        with self.library.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            state = self._state(db, project_id, branch_id)
            job = db.execute('SELECT * FROM memory_rebuilds WHERE project_id=? AND branch_id=? AND epoch=?',
                             (project_id, branch_id, epoch)).fetchone()
            if (not job or state['epoch'] != epoch or job['status'] == 'superseded' or
                    (job['target_revision'], job['target_memory_revision']) !=
                    (state['manuscript_revision'], state['memory_revision'])):
                raise RevisionConflict('重建目标已失效，旧任务不能改变新状态。')
            if job['checkpoint_seq'] == expected_seq + 1 and job['checkpoint'] == encoded and job['status'] == status:
                return self._decode(job)
            if job['checkpoint_seq'] != expected_seq:
                raise RevisionConflict('检查点已更新，请重新读取。')
            db.execute('UPDATE memory_rebuilds SET checkpoint_seq=?,checkpoint=?,status=? '
                       'WHERE project_id=? AND branch_id=? AND epoch=?',
                       (expected_seq + 1, encoded, status, project_id, branch_id, epoch))
            return self._decode(db.execute('SELECT * FROM memory_rebuilds WHERE project_id=? AND branch_id=? AND epoch=?',
                                          (project_id, branch_id, epoch)).fetchone())

    def require_ready(self, project_id, branch_id):
        state = self.state(project_id, branch_id)
        if not state['memory_ready']:
            raise LibraryError(f"正式记忆尚未就绪（{state['status']}，epoch {state['epoch']}）；须完成审查、重放和作者发布。")
        return state
