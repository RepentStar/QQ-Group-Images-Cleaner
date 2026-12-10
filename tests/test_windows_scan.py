"""Exercise batch enumeration against real Windows file metadata."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


@unittest.skipUnless(os.name == 'nt', 'Windows batch directory enumeration')
class WindowsScanTests(unittest.TestCase):
    def test_batch_entries_match_lstat_across_multiple_buffers(self):
        from lib.windows_scan import entries
        with tempfile.TemporaryDirectory() as root:
            for index in range(400):
                path = Path(root) / ('图片 {} '.format(index) + 'x' * 80)
                path.write_bytes(b'contents')
            (Path(root) / '子目录').mkdir()
            root_info = os.lstat(root)
            records = entries(root)
            self.assertEqual({item.name for item in records}, set(os.listdir(root)))
            for item in records:
                info = item.stat(follow_symlinks=False)
                expected = os.lstat(item.path)
                self.assertEqual((info.st_ino, info.st_size, info.st_mtime_ns,
                                  info.st_file_attributes),
                                 (expected.st_ino, expected.st_size, expected.st_mtime_ns,
                                  expected.st_file_attributes))
            entries(root, (root_info.st_dev, root_info.st_ino))

    def test_unsupported_batch_api_falls_back_and_preserves_errors(self):
        from lib.media_scan import _entries
        with tempfile.TemporaryDirectory() as root:
            (Path(root) / 'image').write_bytes(b'contents')
            error = OSError('unsupported')
            error.winerror = 50
            diagnostics = []
            with patch('lib.windows_scan.entries', side_effect=error):
                self.assertEqual([item.name for item in _entries(root, diagnostics)], ['image'])
            self.assertEqual(diagnostics, [])
            error = PermissionError('denied')
            error.winerror = 5
            with patch('lib.windows_scan.entries', side_effect=error):
                self.assertEqual(_entries(root, diagnostics), [])
            self.assertEqual(len(diagnostics), 1)
