"""Opt-in encrypted queue. No request body, manuscript, model name or exception is collected."""
from datetime import datetime, timezone
import hashlib
import json
import threading
import time
import uuid
from fastapi import APIRouter, HTTPException
from pydantic import Field, StrictBool
from cloud.contracts import Contract, Feature, UsageEvent, DiagnosticEvent
from cloud.privacy import Feedback, Sample
from engine.secure_storage import atomic_write, protector_for
from engine.version import APP_VERSION


def optional_action(method):
    def run(self, *args, **kwargs):
        if not self.bridge.lock.acquire(blocking=False): return None
        try:
            if not self.lock.acquire(blocking=False): return None
            try: return method(self, *args, **kwargs)
            finally: self.lock.release()
        finally: self.bridge.lock.release()
    return run


class Toggle(Contract):
    purpose: str = Field(pattern='^(usage|diagnostics)$')
    enabled: StrictBool


class Pause(Contract):
    paused: StrictBool


class Confirm(Contract):
    confirmed: StrictBool


class PrivacyClient:
    def __init__(self, bridge, clock=time.time):
        self.bridge = bridge; self.clock = clock; self.lock = threading.RLock(); self.started = False

    def read(self):
        account = self.bridge._read(); token = account.get('token', '')
        binding = hashlib.sha256((self.bridge.origin + token).encode()).hexdigest() if token else ''
        path = self.bridge.directory / 'privacy.enc'; protector = protector_for(path)
        if not protector or path.is_symlink(): raise HTTPException(409, '请先解锁加密资料库。')
        value = json.loads(protector.unprotect(path.read_bytes())) if path.exists() else {}
        if value.get('binding') != binding: value = {}
        value = {'binding': binding, 'enabled': {'usage': False, 'diagnostics': False}, 'queue': [],
                 'receipts': [], 'withdrawals': [], 'paused': True, 'dropped': 0, **value}
        # Restoring a folder or restarting never silently resumes an old queue.
        if not self.started:
            value['paused'] = True; self.started = True; self.save(value)
        return value, token

    def save(self, value):
        path = self.bridge.directory / 'privacy.enc'; protector = protector_for(path)
        if not protector: raise HTTPException(409, '请先解锁加密资料库。')
        atomic_write(path, protector.protect(json.dumps(value, ensure_ascii=False).encode()))

    def status(self):
        with self.bridge.lock, self.lock:
            value, token = self.read()
            return {k: value[k] for k in ('enabled','queue','receipts','withdrawals','paused','dropped')} | {
                'signed_in': bool(token), 'configured': bool(self.bridge.origin), 'limit': 200}

    def remote(self):
        with self.bridge.lock, self.lock:
            _, token = self.read()
            if not token: raise HTTPException(401, '请先在“我的账号”登录。')
            return self.bridge.request('GET', '/v1/me/privacy', token=token)

    def toggle(self, purpose, enabled):
        with self.bridge.lock, self.lock:
            value, token = self.read()
            if not enabled:
                value['enabled'][purpose] = False
                value['queue'] = [r for r in value['queue'] if r['event']['purpose'] != purpose]
                value['withdrawals'] = list(set(value['withdrawals'] + [purpose]))
                self.save(value)  # Stop locally before trying the network.
            if not token: raise HTTPException(401, '本机已停止采集；同步设置前请先登录。')
            states = self.bridge.request('GET', '/v1/me/privacy', token=token)['consents']
            current = next(s for s in states if s['purpose'] == purpose)
            agreed = self.bridge.request('PUT', '/v1/me/consent', {'purpose': purpose, 'enabled': enabled,
                'consent_version': 1, 'expected_revision': current['revision']}, token=token)
            value['enabled'][purpose] = enabled
            value.setdefault('since', {})[purpose] = agreed['since']
            value['withdrawals'] = [p for p in value['withdrawals'] if p != purpose]
            self.save(value); return self.status()

    @optional_action
    def begin(self, feature):
        """Called at a known successful action boundary; snapshots opt-in before the action."""
        try:
            with self.bridge.lock, self.lock:
                value, token = self.read()
                if not token or not any(value['enabled'].values()): return None
                return {'id': uuid.uuid4().hex, 'at': self.clock(), 'feature': feature,
                        'binding': value['binding'], 'enabled': dict(value['enabled'])}
        except Exception: return None  # Optional analytics must never interrupt writing.

    @optional_action
    def finish(self, operation, outcome, error_code=None):
        if not operation: return
        try:
            with self.bridge.lock, self.lock:
                value, token = self.read(); now = self.clock()
                if not token or operation['binding'] != value['binding']: return
                common = {'event_id': uuid.uuid4().hex, 'schema_version': '1', 'consent_version': 1,
                          'feature_id': operation['feature'], 'app_version': APP_VERSION,
                          'occurred_at': datetime.fromtimestamp(now, timezone.utc).isoformat()}
                purpose = 'diagnostics' if error_code else 'usage'
                if not value['enabled'][purpose] or not operation['enabled'][purpose]: return
                if operation['at'] < value.get('since', {}).get(purpose, now): return
                if error_code:
                    event = DiagnosticEvent(**common, purpose=purpose, error_code=error_code, os_family='windows_other')
                else:
                    elapsed = now - operation['at']; bucket = 'under_5s' if elapsed < 5 else '5_to_30s' if elapsed < 30 else '30_to_120s' if elapsed < 120 else 'over_120s'
                    from engine.rule_updates import active_bundle
                    bundle = active_bundle(self.bridge.directory)
                    event = UsageEvent(**common, purpose=purpose, operation_id=operation['id'], rule_version=bundle.version if bundle else '1.0.0', outcome=outcome, duration_bucket=bucket)
                if len(value['queue']) >= 200: value['queue'].pop(0); value['dropped'] += 1
                value['queue'].append({'event': event.model_dump(mode='json'), 'attempts': 0, 'next_try': 0})
                self.save(value)
        except Exception: pass

    def flush(self):
        with self.bridge.lock, self.lock:
            value, token = self.read()
            if not token: return self.status()
            for purpose in list(value['withdrawals']):
                self.toggle(purpose, False)
            value, token = self.read()
            if value['paused']: return self.status()
            remote = self.bridge.request('GET', '/v1/me/privacy', token=token)
            states = {s['purpose']: s for s in remote['consents']}
            sent = 0
            for row in list(value['queue']):
                event = row['event']; purpose = event['purpose']; agreed = states[purpose]
                if (not value['enabled'][purpose] or not agreed['enabled'] or agreed['consent_version'] != event['consent_version']
                        or datetime.fromisoformat(event['occurred_at']).timestamp() < agreed['since']):
                    value['queue'].remove(row); continue
                if row['attempts'] >= 5 or row['next_try'] > self.clock() or sent >= 10: continue
                try:
                    self.bridge.request('POST', '/v1/me/events', event, token=token)
                    value['receipts'] = (value['receipts'] + [{'id': event['event_id'], 'purpose': purpose, 'sent_at': self.clock()}])[-200:]
                    value['queue'].remove(row); sent += 1
                except HTTPException:
                    row['attempts'] += 1; row['next_try'] = self.clock() + min(3600, 30 * 2 ** row['attempts'])
                    self.save(value); break
                self.save(value)
            self.save(value); return self.status()

    def tick(self):
        if not self.bridge.origin or not protector_for(self.bridge.directory): return
        try: self.flush()
        except (HTTPException, OSError, ValueError): pass

    def submit(self, kind, payload):
        with self.bridge.lock, self.lock:
            value, token = self.read()
            if not token: raise HTTPException(401, '请先登录，再发送您预览确认的内容。')
            result = self.bridge.request('POST', '/v1/me/' + kind, payload.model_dump(mode='json'), token=token)
            value['receipts'] = (value['receipts'] + [{'id': result['id'], 'purpose': kind, 'sent_at': self.clock()}])[-200:]
            self.save(value); return result


def privacy_router(client):
    router = APIRouter(prefix='/privacy')
    from engine.privacy_export import router as export_router
    router.include_router(export_router(client.bridge))
    @router.get('')
    def status(): return client.status()
    @router.get('/remote')
    def remote(): return client.remote()
    @router.put('/consent')
    def toggle(payload: Toggle): return client.toggle(payload.purpose, payload.enabled)
    @router.put('/pause')
    def pause(payload: Pause):
        with client.bridge.lock, client.lock:
            value, _ = client.read(); value['paused'] = payload.paused; client.save(value)
        return client.status()
    @router.post('/send')
    def send(): return client.flush()
    @router.delete('/queue')
    def clear():
        with client.bridge.lock, client.lock:
            value, _ = client.read(); value['queue'] = []; client.save(value)
        return client.status()
    @router.post('/feedback')
    def feedback(payload: Feedback): return client.submit('feedback', payload)
    @router.post('/samples')
    def sample(payload: Sample): return client.submit('samples', payload)
    @router.get('/export')
    def export():
        with client.bridge.lock, client.lock:
            _, token = client.read()
            if not token: raise HTTPException(401, '请先登录。')
            return client.bridge.request('GET', '/v1/me/data-export', token=token)
    @router.post('/deletion')
    def delete(payload: Confirm):
        if not payload.confirmed: raise HTTPException(422, '请先确认删除范围。')
        with client.bridge.lock, client.lock:
            value, token = client.read()
            value['enabled'] = {'usage': False, 'diagnostics': False}; value['queue'] = []; value['paused'] = True
            value['withdrawals'] = ['usage', 'diagnostics']; client.save(value)
            if not token: raise HTTPException(401, '本机已停止采集；删除云端数据前请先登录。')
            result = client.bridge.request('POST', '/v1/me/data-deletion', {'confirmed': True}, token=token)
            value['withdrawals'] = []; value['receipts'] = [{'purpose': 'deletion', **result}]; client.save(value)
            return result
    @router.delete('/data/{item_id}')
    def delete_item(item_id: str):
        import re
        if not re.fullmatch('[0-9a-f]{32}', item_id): raise HTTPException(422, '记录编号无效。')
        with client.bridge.lock, client.lock:
            _, token = client.read()
            if not token: raise HTTPException(401, '请先登录。')
            return client.bridge.request('DELETE', '/v1/me/data/' + item_id, token=token)
    return router
