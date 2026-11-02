"""Explicit opt-in for signed, predefined advice; private settings stay encrypted."""
import hashlib
import json
import threading
import time
import weakref
from pathlib import Path
from fastapi import APIRouter, HTTPException
from pydantic import StrictBool
from cloud.contracts import Contract
from engine import update_trust
from engine.rule_protocol import ADVICE, verify_rules
from engine.update_protocol import verify_policy, canonical, UpdateError
from engine.secure_storage import atomic_write, protector_for

_clients = weakref.WeakValueDictionary()


class Trial(Contract):
    enabled: StrictBool


class RuleClient:
    def __init__(self, bridge, *, roots=None, clock=time.time):
        self.bridge = bridge; self.roots = update_trust.ROOT_KEYS if roots is None else roots; self.clock = clock
        self.lock = threading.RLock(); self.loaded = False; self.active = None; self.next_check = 0
        _clients[str(bridge.directory.resolve())] = self

    def read(self):
        path = self.bridge.directory/'rule-trial.enc'; protector = protector_for(path)
        if not protector or path.is_symlink(): raise HTTPException(409, '请先解锁资料库。')
        value = json.loads(protector.unprotect(path.read_bytes())) if path.exists() else {}
        return value if value.get('origin') == self.bridge.origin else {'origin': self.bridge.origin, 'enabled': False}

    def save(self, value):
        path = self.bridge.directory/'rule-trial.enc'; protector = protector_for(path)
        if not protector: raise HTTPException(409, '请先解锁资料库。')
        atomic_write(path, protector.protect(json.dumps(value, ensure_ascii=False).encode()))

    def validate(self, value):
        if not self.roots or not value.get('envelope'): return None
        now = self.clock()
        if now < value.get('checked_at', now) - 60: raise UpdateError('本机时间异常，已恢复原有规则。')
        policy = verify_policy(value['policy'], self.roots, now, minimum_sequence=value.get('policy_sequence',0), threshold=update_trust.ROOT_THRESHOLD)
        return verify_rules(value['envelope'], policy, now, value.get('sequence',0))

    def refresh_active(self, value):
        self.loaded = True; self.active = None
        try:
            bundle = self.validate(value)
            if (bundle and value.get('enabled') and value.get('active_id') == bundle.id
                    and self.clock() - value.get('checked_at',0) <= 86400):
                self.active = (bundle, min(bundle.expires_at, value['checked_at'] + 86400), value['checked_at'])
        except (UpdateError, KeyError, ValueError): pass

    def current(self):
        # No network or waiting for a network lock in writing flows.
        if not self.loaded and self.lock.acquire(blocking=False):
            try:
                try: self.refresh_active(self.read())
                except (HTTPException, OSError, ValueError): pass
            finally: self.lock.release()
        active = self.active
        return active[0] if active and active[2] - 60 <= self.clock() < active[1] else None

    def status(self):
        with self.lock:
            value = self.read(); self.refresh_active(value); bundle = self.current()
            pending = (value.get('envelope') or {}).get('signed')
            return {'configured': bool(self.roots and self.bridge.origin), 'enabled': value.get('enabled',False),
                    'active_version': bundle.version if bundle else None, 'candidate': pending,
                    'advice': [{**ADVICE[id], 'id': id} for id in pending['rule_ids']] if pending else [],
                    'last_checked': value.get('checked_at'), 'offline_limit_hours': 24}

    def check(self):
        with self.lock:
            value = self.read()
            if not self.roots or not self.bridge.origin: raise HTTPException(409, '正式签名服务尚未开放；继续使用软件内置规则。')
            policy_envelope = self.bridge.request('GET', '/v1/public/update-trust')
            policy = verify_policy(policy_envelope, self.roots, self.clock(), minimum_sequence=value.get('policy_sequence',0), threshold=update_trust.ROOT_THRESHOLD)
            # A newly verified revocation takes effect even if the next network request fails.
            if value.get('envelope'):
                try: verify_rules(value['envelope'], policy, self.clock(), value.get('sequence',0))
                except UpdateError:
                    value.update(enabled=False,active_id=None,policy=policy_envelope,policy_sequence=policy.sequence)
                    self.save(value); self.active = None
            envelope = self.bridge.request('GET', '/v1/public/rules/latest')['release']
            if envelope:
                bundle = verify_rules(envelope, policy, self.clock(), value.get('sequence',0))
                digest = hashlib.sha256(canonical(envelope['signed'])).hexdigest()
                if bundle.sequence == value.get('sequence') and value.get('digest') != digest: raise UpdateError('建议包序号重复但内容不同，未启用。')
                value.update(sequence=bundle.sequence,digest=digest)
            else:
                value['enabled'] = False; value['active_id'] = None
            value.update(policy=policy_envelope,policy_sequence=policy.sequence,envelope=envelope,checked_at=self.clock())
            self.save(value); self.refresh_active(value); self.next_check = self.clock() + 1800
            return self.status()

    def enable(self, enabled):
        with self.lock:
            if enabled: self.check()
            value = self.read()
            bundle = self.validate(value) if enabled else None
            if enabled and not bundle: raise HTTPException(409, '当前没有可试用的建议包。')
            value.update(enabled=enabled,active_id=bundle.id if bundle else None)
            self.save(value); self.refresh_active(value); return self.status()

    def tick(self):
        if not self.roots or not self.bridge.origin or not protector_for(self.bridge.directory): return
        try:
            if self.clock() >= self.next_check and self.read().get('enabled'):
                self.next_check = self.clock() + 1800
                self.check()
        except (HTTPException, UpdateError, OSError, ValueError): pass


def active_bundle(directory):
    for path in (Path(directory), *Path(directory).parents):
        client = _clients.get(str(path.resolve()))
        if client: return client.current()
    return None


def advice_for(directory, stage, genre, chapter_position):
    bundle = active_bundle(directory)
    if not bundle: return None, []
    rules = []
    for id in bundle.rule_ids:
        rule = ADVICE[id]
        if stage not in rule['stages'] or rule['genres'] and genre not in rule['genres']: continue
        if id == 'urban_opening_focus' and chapter_position != 1: continue
        rules.append({'key':'trial_'+id,'instruction':rule['instruction'],'exception':'作者当前指令、已确认事实和作品自定义规则优先。',
                      'source':'已签名自愿试用建议 '+bundle.version,'level':'general','mode':'prefer'})
    return bundle.version, rules


def rule_router(client):
    router = APIRouter(prefix='/writing-advice')
    @router.get('')
    def status(): return client.status()
    @router.post('/check')
    def check(): return client.check()
    @router.put('/trial')
    def trial(payload: Trial): return client.enable(payload.enabled)
    return router
