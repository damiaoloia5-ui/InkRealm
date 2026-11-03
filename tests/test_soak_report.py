"""Windows report readers must not abort a multi-hour acceptance run."""
import ctypes
from ctypes import wintypes as w
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest

from tools.soak_packaged_engine import write_report


@unittest.skipUnless(os.name == 'nt', 'Windows file sharing regression')
class SoakReportTests(unittest.TestCase):
    def setUp(self):
        self.kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        self.kernel.CreateFileW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, ctypes.c_void_p,
                                      w.DWORD, w.DWORD, w.HANDLE]
        self.kernel.CreateFileW.restype = w.HANDLE
        self.kernel.CloseHandle.argtypes = [w.HANDLE]

    def hold_reader(self, path):
        handle = self.kernel.CreateFileW(str(path), 0x80000000, 3, None, 3, 0x80, None)
        self.assertNotEqual(handle, ctypes.c_void_p(-1).value)
        return handle

    def test_report_survives_temporary_reader_and_stays_valid_json(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'report.json'
            write_report(path, {'status': 'running', 'samples': 1})
            # Allow reading and writing, but hold off rename/delete as ordinary readers can.
            handle = self.hold_reader(path)
            release = threading.Timer(.2, lambda: self.kernel.CloseHandle(handle))
            release.start()
            try:
                write_report(path, {'status': 'running', 'samples': 2})
                self.assertEqual(json.loads(path.read_text()), {'status': 'running', 'samples': 2})
            finally:
                release.join()

    def test_persistent_reader_still_fails_without_losing_previous_report(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'report.json'
            write_report(path, {'status': 'running', 'samples': 1})
            handle = self.hold_reader(path)
            try:
                with self.assertRaises(PermissionError):
                    write_report(path, {'status': 'passed', 'samples': 2})
                self.assertEqual(json.loads(path.read_text()), {'status': 'running', 'samples': 1})
            finally:
                self.kernel.CloseHandle(handle)
            write_report(path, {'status': 'failed', 'samples': 2})
            self.assertEqual(json.loads(path.read_text()), {'status': 'failed', 'samples': 2})


if __name__ == '__main__':
    unittest.main()
