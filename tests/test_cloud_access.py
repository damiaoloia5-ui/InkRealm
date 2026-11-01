from dataclasses import replace
from datetime import datetime, timedelta, timezone
import unittest

from cloud.access import AdminRecord, SessionEvidence, require_capability, AccessDenied


class CloudAccessTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 2, tzinfo=timezone.utc)
        self.admin = AdminRecord('operator', frozenset({'operations'}), 1)
        self.session = SessionEvidence('operator', 1, self.now + timedelta(hours=1), self.now)

    def check(self, capability, admin=None, session=None):
        require_capability(admin or self.admin, session or self.session, capability, now=self.now)

    def test_operations_can_manage_content_not_releases_or_samples(self):
        for capability in ('announcement.edit', 'announcement.publish', 'community.edit'):
            self.check(capability)
        for capability in ('release.publish', 'contribution.review', 'role.manage', 'unknown'):
            with self.subTest(capability=capability), self.assertRaises(AccessDenied):
                self.check(capability)

    def test_roles_do_not_inherit_all_privileges(self):
        matrix = [('support', 'support.reply', 'contribution.review'),
                  ('publisher', 'release.publish', 'community.edit'),
                  ('quality', 'evaluation.edit', 'role.manage'),
                  ('administrator', 'role.manage', 'release.publish')]
        for role, allowed, denied in matrix:
            admin = replace(self.admin, roles=frozenset({role}))
            self.check(allowed, admin)
            with self.subTest(role=role), self.assertRaises(AccessDenied):
                self.check(denied, admin)

    def test_current_permission_revision_revokes_old_session(self):
        with self.assertRaises(AccessDenied):
            self.check('community.edit', replace(self.admin, permission_revision=2))

    def test_missing_expired_future_or_naive_mfa_denied(self):
        for value in (None, self.now-timedelta(minutes=15), self.now+timedelta(seconds=1), self.now.replace(tzinfo=None)):
            with self.subTest(value=value), self.assertRaises(AccessDenied):
                self.check('community.edit', session=replace(self.session, mfa_verified_at=value))

    def test_expired_revoked_disabled_and_cross_user_denied(self):
        for session in (replace(self.session, revoked=True), replace(self.session, expires_at=self.now),
                        replace(self.session, user_id='someone_else')):
            with self.subTest(session=session), self.assertRaises(AccessDenied):
                self.check('community.edit', session=session)
        with self.assertRaises(AccessDenied):
            self.check('community.edit', replace(self.admin, disabled=True))

    def test_ordinary_unknown_and_request_shaped_identity_denied(self):
        for roles in (frozenset(), frozenset({'superuser'}), frozenset({'operations', 'unknown'})):
            with self.subTest(roles=roles), self.assertRaises(AccessDenied):
                self.check('community.edit', replace(self.admin, roles=roles))
        with self.assertRaises(AccessDenied):
            require_capability({'roles':['operations']}, self.session, 'community.edit', now=self.now)

    def test_combined_explicit_roles_and_valid_recent_mfa(self):
        admin = replace(self.admin, roles=frozenset({'operations','publisher'}))
        session = replace(self.session, mfa_verified_at=self.now-timedelta(minutes=14))
        self.check('release.publish', admin, session)
        self.check('community.edit', admin, session)
