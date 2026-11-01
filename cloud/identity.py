"""Account lifecycle with hashed bearer sessions and replay-resistant admin TOTP."""
import hashlib
import json
import os
import re
import secrets
import time
import uuid
from datetime import datetime, timezone

from cryptography.exceptions import InvalidKey
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id
from cryptography.hazmat.primitives.twofactor.totp import TOTP
from cryptography.hazmat.primitives.twofactor import InvalidToken
from cryptography.hazmat.primitives.hashes import SHA1
from cloud.access import AdminRecord, SessionEvidence, ROLE_CAPABILITIES, require_capability


class IdentityError(ValueError):
    pass


def token_hash(value):
    return hashlib.sha256(value.encode()).hexdigest()


def email_address(value):
    if not isinstance(value, str) or len(value) > 254 or not re.fullmatch(r'[A-Za-z0-9.!#$%&\x27*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+', value):
        raise IdentityError('请填写有效的邮箱地址。')
    return value.lower()


def password_hash(value):
    if not isinstance(value, str) or not 12 <= len(value) <= 200:
        raise IdentityError('登录密码需要 12–200 个字符。')
    return Argon2id(salt=os.urandom(16), length=32, iterations=2, lanes=1,
                    memory_cost=19*1024).derive_phc_encoded(value.encode())


def password_matches(value, encoded):
    if not isinstance(value, str) or not 12 <= len(value) <= 200:
        return False
    try:
        Argon2id.verify_phc_encoded(value.encode(), encoded)
        return True
    except (InvalidKey, ValueError):
        return False


class Identity:
    def __init__(self, store, clock=time.time):
        self.store, self.clock = store, clock
        self.dummy_hash = password_hash(secrets.token_urlsafe(32))

    def limit(self, scope, maximum=8, window=900):
        now = self.clock()
        with self.store.transaction() as db:
            key = token_hash(scope)
            row = db.execute('SELECT * FROM throttle WHERE scope=?', (key,)).fetchone()
            if row and now < row['start'] + window:
                blocked = row['count'] >= maximum
                db.execute('UPDATE throttle SET count=count+1 WHERE scope=?', (key,))
            else:
                blocked = False
                db.execute('INSERT OR REPLACE INTO throttle VALUES (?,?,?)', (key, now, 1))
            db.execute('DELETE FROM throttle WHERE start<?', (now-86400,))
        if blocked:
            raise IdentityError('尝试次数较多，请稍后再试。')

    def _mail_action(self, db, user, purpose):
        token, now = secrets.token_urlsafe(32), self.clock()
        db.execute('UPDATE actions SET used=1 WHERE user_id=? AND purpose=?', (user['id'], purpose))
        db.execute("UPDATE outbox SET state='cancelled' WHERE recipient=? AND purpose=? AND state='pending'",
                   (user['email'], purpose))
        db.execute('INSERT INTO actions VALUES (?,?,?,?,0)', (token_hash(token), user['id'], purpose, now+1800))
        db.execute('INSERT INTO outbox(id,recipient,purpose,token,expires) VALUES (?,?,?,?,?)',
                   (uuid.uuid4().hex, user['email'], purpose, token, now+1800))

    def register(self, email, password):
        email = email_address(email)
        self.limit('register:'+email, 3)
        encoded = password_hash(password)
        with self.store.transaction() as db:
            if db.execute('SELECT 1 FROM accounts WHERE email=?', (email,)).fetchone():
                return
            uid = uuid.uuid4().hex
            db.execute('INSERT INTO accounts(id,email,password_hash,created) VALUES (?,?,?,?)',
                       (uid, email, encoded, self.clock()))
            self._mail_action(db, dict(id=uid, email=email), 'verify')
            self.store.audit(db, uid, 'account.registered', uid)

    def request_reset(self, email):
        email = email_address(email)
        self.limit('reset:'+email, 3)
        with self.store.transaction() as db:
            user = db.execute('SELECT * FROM accounts WHERE email=? AND verified=1 AND disabled=0', (email,)).fetchone()
            if user:
                self._mail_action(db, user, 'reset')

    def resend_verification(self, email):
        email = email_address(email)
        self.limit('verify-mail:'+email, 3)
        with self.store.transaction() as db:
            user = db.execute('SELECT * FROM accounts WHERE email=? AND verified=0 AND disabled=0', (email,)).fetchone()
            if user: self._mail_action(db, user, 'verify')

    def consume_action(self, token, purpose, password=None):
        if purpose not in ('verify','reset') or not isinstance(token,str) or len(token)>256:
            raise IdentityError('验证链接无效或已过期。')
        encoded = password_hash(password) if purpose == 'reset' else None
        with self.store.transaction() as db:
            row = db.execute('SELECT * FROM actions WHERE token_hash=? AND purpose=? AND used=0',
                             (token_hash(token),purpose)).fetchone()
            if not row or row['expires'] <= self.clock():
                raise IdentityError('验证链接无效或已过期。')
            if purpose == 'verify':
                db.execute('UPDATE accounts SET verified=1 WHERE id=? AND disabled=0', (row['user_id'],))
            else:
                db.execute('UPDATE accounts SET password_hash=?,revision=revision+1 WHERE id=? AND disabled=0',
                           (encoded,row['user_id']))
                db.execute('UPDATE sessions SET revoked=1 WHERE user_id=?', (row['user_id'],))
            db.execute('UPDATE actions SET used=1 WHERE user_id=? AND purpose=?', (row['user_id'],purpose))
            db.execute('DELETE FROM outbox WHERE token=?', (token,))
            self.store.audit(db,row['user_id'],'account.'+purpose,row['user_id'])

    def login(self,email,password):
        email=email_address(email)
        self.limit('login:'+email)
        with self.store.transaction() as db:
            user=db.execute('SELECT * FROM accounts WHERE email=?',(email,)).fetchone()
            matched=password_matches(password,user['password_hash'] if user else self.dummy_hash)
            if not matched or not user or not user['verified'] or user['disabled']:
                raise IdentityError('邮箱、密码或账号验证状态不正确。')
            raw=secrets.token_urlsafe(32)
            sid=uuid.uuid4().hex
            db.execute('INSERT INTO sessions VALUES (?,?,?,?,?,NULL,0)',
                       (sid,token_hash(raw),user['id'],user['revision'],self.clock()+8*3600))
            self.store.audit(db,user['id'],'session.created',sid)
            return {'token':raw,'expires_in':8*3600,'requires_mfa':bool(json.loads(user['roles']))}

    def current(self,db,token):
        if not isinstance(token,str) or len(token)>256:
            raise IdentityError('请重新登录。')
        session=db.execute('SELECT * FROM sessions WHERE token_hash=?',(token_hash(token),)).fetchone()
        user=db.execute('SELECT * FROM accounts WHERE id=?',(session['user_id'],)).fetchone() if session else None
        if (not session or not user or user['disabled'] or not user['verified'] or session['revoked']
                or session['expires']<=self.clock() or user['revision']!=session['revision']):
            raise IdentityError('请重新登录。')
        return user,session

    def authorize(self,db,token,capability):
        user,session=self.current(db,token)
        stamp=lambda value: datetime.fromtimestamp(value,timezone.utc)
        require_capability(AdminRecord(user['id'],frozenset(json.loads(user['roles'])),user['revision']),
            SessionEvidence(user['id'],session['revision'],stamp(session['expires']),
                            stamp(session['mfa_at']) if session['mfa_at'] is not None else None),
            capability,now=stamp(self.clock()))
        return user

    def verify_mfa(self,token,code):
        self.limit('mfa:'+token_hash(token),5,300)
        if not isinstance(code,str) or not re.fullmatch('[0-9]{6}',code):
            raise IdentityError('验证码无效。')
        with self.store.transaction() as db:
            user,session=self.current(db,token)
            if not user['totp_secret'] or not json.loads(user['roles']):
                raise IdentityError('账号尚未配置管理员验证。')
            counter=int(self.clock()//30)
            matched=None
            totp=TOTP(user['totp_secret'],6,SHA1(),30)
            for step in (counter,counter-1):
                if step<=user['totp_counter']:continue
                try:
                    totp.verify(code.encode(),step*30)
                    matched=step
                    break
                except InvalidToken:pass
            if matched is None:raise IdentityError('验证码无效、已使用或已过期。')
            db.execute('UPDATE accounts SET totp_counter=? WHERE id=?',(matched,user['id']))
            db.execute('UPDATE sessions SET mfa_at=? WHERE id=?',(self.clock(),session['id']))
            self.store.audit(db,user['id'],'session.mfa_verified',session['id'])

    def bootstrap_admin(self,email,password,roles):
        """Offline operator command only; no public route may call this."""
        if not roles or not set(roles).issubset(ROLE_CAPABILITIES):raise IdentityError('管理角色无效。')
        email=email_address(email)
        encoded=password_hash(password)
        secret=os.urandom(20)
        with self.store.transaction() as db:
            if db.execute("SELECT 1 FROM accounts WHERE roles!='[]'").fetchone():
                raise IdentityError('已存在管理员，请通过受保护的管理流程维护权限。')
            uid=uuid.uuid4().hex
            db.execute('INSERT INTO accounts(id,email,password_hash,verified,roles,totp_secret,created) VALUES (?,?,?,1,?,?,?)',
                       (uid,email,encoded,json.dumps(sorted(set(roles))),secret,self.clock()))
            self.store.audit(db,uid,'admin.bootstrapped',uid)
        return TOTP(secret,6,SHA1(),30).get_provisioning_uri(email,'InkRealm')
