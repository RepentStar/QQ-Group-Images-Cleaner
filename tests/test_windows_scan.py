"""Exercise batch enumeration against real Windows file metadata."""

import os
import stat
from pathlib import Path
import tempfile
import unittest
import ctypes
from unittest.mock import patch


@unittest.skipUnless(os.name == 'nt', 'Windows batch directory enumeration')
class WindowsScanTests(unittest.TestCase):
    def test_cache_volume_qualification_uses_actual_root_and_per_scan_memo(self):
        from lib import windows_scan
        roots = []

        def volume_path(path):
            roots.append(path)
            return 'C:\\mounted\\'

        def volume_info(root):
            return 'NTFS', 123

        memo = {}
        with patch.object(windows_scan, '_volume_path', side_effect=volume_path, create=True), \
                patch.object(windows_scan, '_drive_type', return_value=3, create=True) as drive, \
                patch.object(windows_scan, '_volume_info', side_effect=volume_info, create=True) as info:
            self.assertTrue(windows_scan.is_local_cache_volume('C:\\mounted\\Pic', memo))
            self.assertTrue(windows_scan.is_local_cache_volume('C:\\mounted\\Video', memo))
            self.assertEqual(info.call_count, 1)
            self.assertEqual(drive.call_args.args[0], 'C:\\mounted\\')
            self.assertTrue(windows_scan.is_local_cache_volume('C:\\mounted\\Pic', {}))
            self.assertEqual(info.call_count, 2)
        self.assertEqual(len(roots), 3)

    def test_cache_volume_qualification_rejects_remote_unknown_and_query_failure(self):
        from lib import windows_scan

        for drive_type, filesystem, serial, succeeded in ((4, 'NTFS', 1, 1),
                                                        (3, 'FAT32', 1, 1),
                                                        (3, 'NTFS', 0, 1),
                                                        (3, 'ReFS', 1, 0),
                                                        (0, 'NTFS', 1, 1)):
            with self.subTest(drive=drive_type, filesystem=filesystem, serial=serial):
                def volume_info(root):
                    if not succeeded:
                        raise OSError('volume query failed')
                    return filesystem, serial
                with patch.object(windows_scan, '_volume_path', return_value='Z:\\', create=True), \
                        patch.object(windows_scan, '_drive_type', return_value=drive_type, create=True), \
                        patch.object(windows_scan, '_volume_info', side_effect=volume_info, create=True):
                    self.assertFalse(windows_scan.is_local_cache_volume('Z:\\Pic', {}))
        with patch.object(windows_scan, '_volume_path', side_effect=OSError('query failed'), create=True):
            self.assertFalse(windows_scan.is_local_cache_volume('C:\\Pic', {}))
        self.assertFalse(windows_scan.is_local_cache_volume('\\\\server\\share\\Pic', {}))

    def test_handle_header_read_returns_kind_and_matching_file_snapshot(self):
        from lib.windows_scan import read_kind_snapshot
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'image.bin'
            path.write_bytes(b'\x89PNG\r\n\x1a\n' + b'x' * 10000)
            kind, info = read_kind_snapshot(str(path))
            expected = os.lstat(str(path))
            self.assertEqual(kind, 'image')
            self.assertEqual((stat.S_IFMT(info.st_mode), info.st_dev, info.st_ino, info.st_size,
                              info.st_mtime_ns, info.st_file_attributes),
                             (stat.S_IFMT(expected.st_mode), expected.st_dev, expected.st_ino,
                              expected.st_size, expected.st_mtime_ns,
                              expected.st_file_attributes))

    def test_header_read_reports_incompatible_file_sharing(self):
        from lib.windows_scan import _close, _create, read_kind_snapshot
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'busy.bin'
            path.write_bytes(b'\x89PNG\r\n\x1a\n')
            handle = _create(str(path), 0x80000000, 0, None, 3, 0x00200000, None)
            self.assertNotEqual(handle, ctypes.c_void_p(-1).value)
            try:
                with self.assertRaises(OSError):
                    read_kind_snapshot(str(path))
            finally:
                _close(handle)

    def test_header_read_is_bounded_and_prevents_replacement_until_verified(self):
        from lib import windows_scan
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'image'
            replacement = Path(root) / 'replacement'
            path.write_bytes(b'\x89PNG\r\n\x1a\n' + b'x' * 10000)
            replacement.write_bytes(b'\xff\xd8\xff' + b'y' * 10005)
            real_read = windows_scan._read_file
            attempts = []

            def read(handle, buffer, size, count, overlapped):
                self.assertEqual(size, 4096)
                with self.assertRaises(OSError) as failure:
                    os.replace(str(replacement), str(path))
                attempts.append(failure.exception.winerror)
                return real_read(handle, buffer, size, count, overlapped)

            with patch('lib.windows_scan._read_file', side_effect=read):
                kind, info = windows_scan.read_kind_snapshot(str(path))
            self.assertEqual(kind, 'image')
            self.assertEqual(len(attempts), 1)
            self.assertIn(attempts[0], (5, 32))
            self.assertEqual(info.st_size, 10008)
            # Closing the read handle releases the rename restriction.
            os.replace(str(replacement), str(path))

    def test_scan_detects_write_during_native_read_and_keeps_other_files(self):
        from lib import windows_scan
        from lib.media_scan import scan_targets
        from lib.media_types import ScanTarget
        with tempfile.TemporaryDirectory() as root:
            pic = Path(root) / '123' / 'nt_qq' / 'nt_data' / 'Pic'
            directory = pic / '2026-01' / 'Ori'
            directory.mkdir(parents=True)
            path = directory / 'changed'
            good = directory / 'good'
            path.write_bytes(b'\x89PNG\r\n\x1a\n')
            good.write_bytes(b'\x89PNG\r\n\x1a\n')
            real_read = windows_scan._read_file

            def read(handle, buffer, size, count, overlapped):
                with open(str(path), 'ab') as stream:
                    stream.write(b'changed')
                return real_read(handle, buffer, size, count, overlapped)

            with patch('lib.windows_scan._read_file', side_effect=read):
                result = scan_targets([ScanTarget(str(pic), 'image', 'ntqq', str(pic))])
            self.assertEqual([item.path for item in result.files], [str(good)])
            self.assertEqual(result.skipped_counts, {'changed': 1})
            self.assertEqual(result.errors, [])

    def test_scan_compares_native_handle_with_enumerated_identity(self):
        from lib import media_scan, windows_scan
        from lib.media_types import ScanTarget
        with tempfile.TemporaryDirectory() as root:
            pic = Path(root) / '123' / 'nt_qq' / 'nt_data' / 'Pic'
            directory = pic / '2026-01' / 'Ori'
            directory.mkdir(parents=True)
            path = directory / 'image'
            replacement = Path(root) / 'replacement'
            contents = b'\x89PNG\r\n\x1a\n'
            path.write_bytes(contents)
            replacement.write_bytes(contents)
            timestamp = os.lstat(str(path)).st_mtime_ns
            os.utime(str(replacement), ns=(timestamp, timestamp))
            real_read = windows_scan.read_kind_snapshot

            def read(filename):
                os.replace(str(replacement), str(path))
                return real_read(filename)

            with patch('lib.windows_scan.read_kind_snapshot', side_effect=read):
                result = media_scan.scan_targets(
                    [ScanTarget(str(pic), 'image', 'ntqq', str(pic))])
            self.assertEqual(result.files, [])
            self.assertEqual(result.skipped_counts, {'changed': 1})

    def test_native_reader_rejects_directory_and_releases_handle_on_read_error(self):
        from lib import windows_scan
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaises((OSError, ValueError)):
                windows_scan.read_kind_snapshot(root)
            path = Path(root) / 'image'
            path.write_bytes(b'\x89PNG\r\n\x1a\n')
            with patch('lib.windows_scan._read_file', side_effect=OSError('read failed')):
                with self.assertRaises(OSError):
                    windows_scan.read_kind_snapshot(str(path))
            os.remove(str(path))

    def test_native_reader_rejects_reparse_file_before_reading_contents(self):
        from lib import windows_scan
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'image'
            path.write_bytes(b'\x89PNG\r\n\x1a\n')
            real_info = windows_scan._get_info

            def reparse_info(handle, pointer):
                result = real_info(handle, pointer)
                info = ctypes.cast(pointer, ctypes.POINTER(windows_scan._ByHandleInfo)).contents
                info.attributes |= 0x400
                return result

            # Emulate a cloud/filter reparse file without requiring symlink privileges.
            with patch('lib.windows_scan._get_info', side_effect=reparse_info):
                with self.assertRaises(ValueError):
                    windows_scan.read_kind_snapshot(str(path))
            os.remove(str(path))

    def test_scan_busy_native_file_reports_error_and_keeps_good_file(self):
        from lib import media_scan, windows_scan
        from lib.media_types import ScanTarget
        with tempfile.TemporaryDirectory() as root:
            pic = Path(root) / '123' / 'nt_qq' / 'nt_data' / 'Pic'
            directory = pic / '2026-01' / 'Ori'
            directory.mkdir(parents=True)
            busy = directory / 'busy'
            good = directory / 'good'
            busy.write_bytes(b'\x89PNG\r\n\x1a\n')
            good.write_bytes(b'\x89PNG\r\n\x1a\n')
            handle = windows_scan._create(str(busy), 0x80000000, 0, None, 3, 0, None)
            self.assertNotEqual(handle, ctypes.c_void_p(-1).value)
            try:
                result = media_scan.scan_targets(
                    [ScanTarget(str(pic), 'image', 'ntqq', str(pic))])
            finally:
                windows_scan._close(handle)
            self.assertEqual([item.path for item in result.files], [str(good)])
            self.assertEqual(len(result.errors), 1)
            self.assertIn(str(busy), result.errors[0])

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
