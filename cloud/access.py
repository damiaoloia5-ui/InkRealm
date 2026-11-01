"""Server-side authorization policy. Never construct these records from request JSON.

The future session repository must load current roles/revision for each request and
verify login/MFA before providing SessionEvidence. This module does not authenticate.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta
from types import MappingProxyType


ROLE_CAPABILITIES = MappingProxyType({
    'operations': frozenset({'announcement.edit', 'announcement.publish', 'community.edit'}),
    'support': frozenset({'support.read', 'support.reply'}),
    'quality': frozenset({'metrics.read', 'contribution.review', 'evaluation.edit'}),
    'publisher': frozenset({'release.publish', 'release.pause'}),
    'administrator': frozenset({'account.manage', 'role.manage', 'audit.read', 'backup.manage'}),
})
CAPABILITIES = frozenset().union(*ROLE_CAPABILITIES.values())
MFA_WINDOW = timedelta(minutes=15)


class AccessDenied(PermissionError):
    pass


@dataclass(frozen=True)
class AdminRecord:
    user_id: str
    roles: frozenset[str]
    permission_revision: int
    disabled: bool = False


@dataclass(frozen=True)
class SessionEvidence:
    user_id: str
    permission_revision: int
    expires_at: datetime
    mfa_verified_at: datetime | None
    revoked: bool = False


def _aware(value):
    return isinstance(value, datetime) and value.tzinfo is not None and value.utcoffset() is not None


def require_capability(admin: AdminRecord, session: SessionEvidence, capability: str, *, now: datetime):
    """Deny unknown, stale, cross-user and non-MFA sessions before checking a role."""
    if not isinstance(admin, AdminRecord) or not isinstance(session, SessionEvidence):
        raise AccessDenied('请重新验证管理员身份。')
    if (not admin.user_id or admin.disabled or session.revoked or admin.user_id != session.user_id
            or type(admin.permission_revision) is not int or admin.permission_revision < 1
            or type(session.permission_revision) is not int
            or admin.permission_revision != session.permission_revision):
        raise AccessDenied('管理员权限或登录状态已变化，请重新登录。')
    if not all(_aware(value) for value in (now, session.expires_at, session.mfa_verified_at)):
        raise AccessDenied('请完成管理员二次验证。')
    if session.expires_at <= now or not timedelta(0) <= now - session.mfa_verified_at < MFA_WINDOW:
        raise AccessDenied('管理员验证已过期，请重新验证。')
    if not isinstance(admin.roles, frozenset) or not admin.roles or not admin.roles.issubset(ROLE_CAPABILITIES):
        raise AccessDenied('没有有效的管理角色。')
    if capability not in CAPABILITIES or not any(capability in ROLE_CAPABILITIES[role] for role in admin.roles):
        raise AccessDenied('当前角色没有这项操作权限。')
