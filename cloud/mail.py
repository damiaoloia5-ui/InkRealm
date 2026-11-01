"""Explicit operator-run delivery. Uncertain sends are never retried automatically."""
from dataclasses import dataclass, field
from email.message import EmailMessage
import os
import smtplib
import ssl
import time
from urllib.parse import quote
from cloud.identity import email_address


@dataclass(frozen=True)
class MailSettings:
    host: str
    username: str
    password: str = field(repr=False)
    sender: str
    port: int = 465

    def __post_init__(self):
        email_address(self.sender)
        if not self.host or any(c in self.host for c in '/\r\n') or not self.username or not self.password:
            raise ValueError('邮件服务配置不完整。')
        if not 1 <= self.port <= 65535: raise ValueError('邮件端口无效。')

    @classmethod
    def from_environment(cls):
        names = ['INKREALM_SMTP_HOST', 'INKREALM_SMTP_USERNAME', 'INKREALM_SMTP_PASSWORD', 'INKREALM_SMTP_SENDER']
        if any(not os.environ.get(k) for k in names): raise ValueError('邮件服务尚未配置。')
        return cls(*(os.environ[k] for k in names), port=int(os.environ.get('INKREALM_SMTP_PORT', '465')))


def send_pending(store, settings, *, clock=time.time, connect=smtplib.SMTP_SSL, limit=20):
    results = {'sent': 0, 'uncertain': 0, 'expired': 0}
    for _ in range(min(max(limit, 0), 100)):
        with store.transaction() as db:
            results['expired'] += db.execute("DELETE FROM outbox WHERE expires<=?", (clock(),)).rowcount
            row = db.execute("SELECT * FROM outbox WHERE state='pending' ORDER BY expires LIMIT 1").fetchone()
            if not row: break
            row = dict(row)
            # Reserve before contacting SMTP: a process crash must not duplicate mail.
            db.execute("UPDATE outbox SET state='sending' WHERE id=?", (row['id'],))
        link = store.settings.public_origin.rstrip('/') + '/account/#' + row['purpose'] + '=' + quote(row['token'], safe='')
        message = EmailMessage()
        message['From'] = settings.sender
        message['To'] = row['recipient']
        message['Subject'] = '墨境邮箱验证' if row['purpose'] == 'verify' else '墨境密码重置'
        message.set_content('请使用以下链接完成操作。链接在半小时内有效，仅可使用一次。\n\n' + link +
                            '\n\n若不是你本人操作，请忽略这封邮件。墨境不会通过邮件索要密码。')
        try:
            with connect(settings.host, settings.port, timeout=20, context=ssl.create_default_context()) as smtp:
                smtp.login(settings.username, settings.password)
                refused = smtp.send_message(message)
                if refused: raise smtplib.SMTPException('delivery refused')
        except (OSError, smtplib.SMTPException):
            with store.transaction() as db:
                db.execute("UPDATE outbox SET state='uncertain',token='' WHERE id=?", (row['id'],))
            results['uncertain'] += 1
        else:
            with store.transaction() as db: db.execute('DELETE FROM outbox WHERE id=?', (row['id'],))
            results['sent'] += 1
    return results
