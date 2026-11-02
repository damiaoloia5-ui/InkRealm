import unittest
from unittest.mock import patch
from engine.connections import ConnectionManager
from engine.credential_vault import CredentialVault, VaultFailure
from engine.usage_policy import UsagePolicy
from engine.usage_ledger import UsageLedger, Records
from tests import test_connections as fixtures


class LedgerMigrationTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.ConnectionTests(); self.f.setUp(); self.addCleanup(self.f.tearDown)
        self.f.ready(); call = self.f.reserve(); self.f.policy.finish(call['id'], 'cancelled_before_dispatch')
        state = self.f.vault.read()
        self.value = {**state, 'budgets': dict(state['budgets']), 'calls': dict(state['calls'])}
        self.vault = CredentialVault(self.f.root / 'migration', protector=self.f.vault.protector)

    def manager(self):
        return ConnectionManager(self.vault, self.f.manager.redirect_uri, provider=self.f.provider)

    def test_large_history_migrates_and_new_budget_keeps_idempotency_without_loading_history(self):
        original = next(iter(self.value['calls'].values()))
        self.value['calls'] = {str(i): {**original, 'id': str(i), 'budget_id': 'old',
                              'state': 'completed', 'request_key': 'old-' + str(i)} for i in range(10001)}
        self.vault._write_file(self.value); encrypted = self.vault.path.read_bytes()
        manager = self.manager(); policy = UsagePolicy(manager)
        self.assertEqual((self.vault.directory / 'connections.pre-ledger.dpapi').read_bytes(), encrypted)
        policy.configure(3, 10000, 'subscription', True)
        current = manager.status()
        args = dict(connection_id=current['id'], revision=current['revision'], model='fixture-model',
                    input_hash='a'*64, estimated_input_tokens=128, request_key='new')
        with patch.object(Records, '__iter__', side_effect=AssertionError('full history scan')):
            call = policy.reserve(**args)
            self.assertEqual(policy.reserve(**args), call)
            self.assertEqual(policy.status()['calls_used_or_reserved'], 1)
        policy.dispatch(call['id']); policy.finish(call['id'], 'outcome_unknown')
        self.assertEqual(UsagePolicy(self.manager()).status()['pending'][0]['state'], 'outcome_unknown')
        self.assertNotIn(b'fixture-access-secret', (self.vault.directory / 'usage.sqlite3').read_bytes())

    def test_marker_failure_keeps_legacy_backup_and_retry_is_safe(self):
        self.vault._write_file(self.value); before = self.vault.path.read_bytes()
        with patch.object(self.vault, '_write_file', side_effect=VaultFailure('marker failure')):
            with self.assertRaises(VaultFailure): self.manager()
        self.assertEqual(self.vault.path.read_bytes(), before)
        self.manager()
        self.assertEqual(dict(self.vault.read()['calls']), self.value['calls'])

    def test_missing_ledger_never_recreates_or_dispatches(self):
        self.vault._write_file(self.value); self.manager()
        path = self.vault.directory / 'usage.sqlite3'; path.unlink()
        with self.assertRaises(VaultFailure): self.vault.read()
        self.assertFalse(path.exists())

    def test_missing_marker_cannot_reset_existing_history(self):
        self.vault._write_file(self.value); self.manager()
        self.vault.path.unlink()
        with self.assertRaises(VaultFailure): self.manager()
        self.assertFalse(self.vault.path.exists())
