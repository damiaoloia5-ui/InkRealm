import json
import os
from pathlib import Path
import tempfile
import unittest

from tools.portable_update_lab import MARKER, MARKER_CONTENT, PROGRAMS, UpdateLab, UpdateLabError


def seed(root):
    (root / MARKER).write_bytes(MARKER_CONTENT)
    for name in PROGRAMS:
        (root / name).write_bytes(('old:' + name).encode())
    (root / 'UserData').mkdir()
    (root / 'UserData' / 'opaque.irdata').write_bytes(os.urandom(64))
    (root / 'user-extra.txt').write_bytes(b'synthetic-extra')


def new_files():
    return {name: ('new:' + name).encode() for name in PROGRAMS}


class UpdateLabTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        seed(self.root)
        self.before_user = (self.root / 'UserData/opaque.irdata').read_bytes()
        self.lab = UpdateLab(self.root)

    def tearDown(self):
        self.assertEqual(self.before_user, (self.root / 'UserData/opaque.irdata').read_bytes())
        self.assertEqual(b'synthetic-extra', (self.root / 'user-extra.txt').read_bytes())
        self.temp.cleanup()

    def assert_old(self):
        for name in PROGRAMS:
            self.assertEqual(('old:' + name).encode(), (self.root / name).read_bytes())

    def test_reject_unmarked_directory(self):
        (self.root / MARKER).unlink()
        with self.assertRaises(UpdateLabError):
            UpdateLab(self.root)

    def test_reject_code_repository(self):
        (self.root / '.git').mkdir()
        with self.assertRaises(UpdateLabError):
            UpdateLab(self.root)

    def test_commit_only_after_health(self):
        self.lab.prepare(new_files())
        with self.assertRaises(UpdateLabError):
            self.lab.accept_health()
        self.lab.install()
        self.lab.accept_health()
        self.assertEqual('committed', UpdateLab(self.root).recover())
        for name in PROGRAMS:
            self.assertEqual(new_files()[name], (self.root / name).read_bytes())

    def test_health_failure_rolls_back_and_recovery_is_idempotent(self):
        self.lab.prepare(new_files())
        self.lab.install()
        self.assertEqual('rolled_back', self.lab.recover())
        self.assertEqual('rolled_back', self.lab.recover())
        self.assert_old()

    def test_reject_extra_missing_traversal_and_userdata_targets(self):
        for name in ('UserData/opaque.irdata', '../outside', 'C:/outside', 'extra.exe'):
            with self.subTest(name=name), self.assertRaises(UpdateLabError):
                self.lab.prepare({**new_files(), name: b'bad'})
        with self.assertRaises(UpdateLabError):
            self.lab.prepare({PROGRAMS[0]: b'new'})
        self.assert_old()

    def test_staged_corruption_rejected_before_first_replace(self):
        self.lab.prepare(new_files())
        (self.lab.area / 'staged' / PROGRAMS[1]).write_bytes(b'bad')
        with self.assertRaises(UpdateLabError):
            self.lab.install()
        self.assert_old()

    def test_changed_original_not_overwritten(self):
        self.lab.prepare(new_files())
        (self.root / PROGRAMS[1]).write_bytes(b'unknown user change')
        with self.assertRaises(UpdateLabError):
            self.lab.install()
        with self.assertRaises(UpdateLabError):
            self.lab.recover()
        self.assertEqual(b'unknown user change', (self.root / PROGRAMS[1]).read_bytes())
        self.assertEqual(b'old:inkrealm.exe', (self.root / PROGRAMS[0]).read_bytes())

    def test_bad_backup_does_not_start_partial_restore(self):
        self.lab.prepare(new_files())
        self.lab.install()
        (self.lab.area / 'backup' / PROGRAMS[1]).write_bytes(b'corrupt')
        with self.assertRaises(UpdateLabError):
            self.lab.recover()
        for name in PROGRAMS:
            self.assertEqual(new_files()[name], (self.root / name).read_bytes())

    def test_bad_journal_preserves_files(self):
        self.lab.prepare(new_files())
        for value in ('{broken', '{}', json.dumps({'version': 1, 'state': 'prepared', 'files': {'../escape': {}}})):
            (self.lab.area / 'journal.json').write_text(value, encoding='utf-8')
            with self.assertRaises(UpdateLabError):
                self.lab.recover()
            self.assert_old()

    def test_concurrent_operation_refused(self):
        with self.lab._lock():
            with self.assertRaises(UpdateLabError):
                UpdateLab(self.root).prepare(new_files())
        self.lab.prepare(new_files())
        self.assertEqual('rolled_back', self.lab.recover())

    def test_relocatable_journal_has_no_absolute_path(self):
        self.lab.prepare(new_files())
        raw = (self.lab.area / 'journal.json').read_bytes()
        self.assertNotIn(str(self.root).encode(), raw)
        self.assertNotIn(b'UserData', raw)

    @unittest.skipUnless(os.name == 'nt', 'Windows file sharing semantics')
    def test_locked_executable_keeps_recovery_available(self):
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                      ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        kernel.CreateFileW.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        self.lab.prepare(new_files())
        # Allow reads, deny replacement of the second target; first replacement succeeds.
        handle = kernel.CreateFileW(str(self.root / PROGRAMS[1]), 0x80000000, 1, None, 3, 0, None)
        self.assertNotEqual(handle, ctypes.c_void_p(-1).value)
        try:
            with self.assertRaises(OSError):
                self.lab.install()
            self.assertEqual(new_files()[PROGRAMS[0]], (self.root / PROGRAMS[0]).read_bytes())
        finally:
            kernel.CloseHandle(handle)
        self.assertEqual('rolled_back', self.lab.recover())
        self.assert_old()


if __name__ == '__main__':
    unittest.main()
