import datetime
import os
import tempfile
import unittest
from unittest.mock import patch

from lib.media_cache import MediaKindCache
from lib.media_types import ScanTarget


PNG = b'\x89PNG\r\n\x1a\n' + b'image data'
MP4 = b'\x00\x00\x00\x18ftypisom\x00\x00\x00\x00isommp42'


class MediaScanCacheTests(unittest.TestCase):
    def setUp(self):
        from lib import media_scan
        self.media = media_scan
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.pic = os.path.join(self.temp.name, '123', 'nt_qq', 'nt_data', 'Pic')
        self.video = os.path.join(self.temp.name, '123', 'nt_qq', 'nt_data', 'Video')
        self.cache = MediaKindCache()

    def write(self, category, relative, data=PNG):
        root = self.pic if category == 'image' else self.video
        path = os.path.join(root, *relative.split('/'))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as stream:
            stream.write(data)
        timestamp = datetime.datetime(2026, 3, 15).timestamp()
        os.utime(path, (timestamp, timestamp))
        return path

    def target(self, category='image', root=None):
        category_root = self.pic if category == 'image' else self.video
        return ScanTarget(root or category_root, category, 'ntqq', category_root)

    def scan(self, target=None, progress=None):
        with patch.object(self.media, '_cache_eligible', return_value=True, create=True):
            return self.media.scan_targets([target or self.target()], progress,
                                           cache=self.cache)

    def test_cache_hits_reuse_known_unknown_and_wrong_type_results(self):
        image = self.write('image', '2026-03/Ori/image')
        unknown = self.write('image', '2026-03/Ori/unknown', b'not media')
        wrong = self.write('image', '2026-03/Ori/wrong', MP4)
        real_read = self.media._read_kind_snapshot
        with patch.object(self.media, '_read_kind_snapshot', wraps=real_read) as read:
            first = self.scan()
            second = self.scan()
        self.assertEqual([item.path for item in first.files], [image])
        self.assertEqual([item.path for item in second.files], [image])
        self.assertEqual(read.call_count, 3)
        self.assertEqual(self.cache.snapshot_stats()['hits'], 3)
        self.assertEqual(self.cache.snapshot_stats()['entries'], 3)
        self.assertTrue(os.path.exists(unknown) and os.path.exists(wrong))

    def test_cache_key_changes_on_file_snapshot_or_rules_version(self):
        path = self.write('image', '2026-03/Ori/image')
        with patch.object(self.media, '_read_kind_snapshot', wraps=self.media._read_kind_snapshot) as read:
            self.scan()
            self.scan()
            with open(path, 'wb') as stream:
                stream.write(b'\xff\xd8\xff' + b'changed payload')
            os.utime(path, ns=(os.stat(path).st_mtime_ns + 1000,) * 2)
            self.scan()
            with patch.object(self.media, '_MEDIA_TYPE_RULES_VERSION', 2):
                self.scan()
        self.assertEqual(read.call_count, 3)

    def test_replacing_file_with_same_size_and_time_forces_a_new_read(self):
        path = self.write('image', '2026-03/Ori/image')
        replacement = os.path.join(self.temp.name, 'replacement')
        with open(replacement, 'wb') as stream:
            stream.write(PNG)
        timestamp = os.stat(path).st_mtime_ns
        os.utime(replacement, ns=(timestamp, timestamp))
        real_read = self.media._read_kind_snapshot
        with patch.object(self.media, '_read_kind_snapshot', wraps=real_read) as read:
            self.scan()
            os.replace(replacement, path)
            os.utime(path, ns=(timestamp, timestamp))
            self.scan()
        self.assertEqual(read.call_count, 2)

    def test_local_scope_scan_prunes_only_its_own_subtree(self):
        local = self.write('image', '2026-03/Ori/local')
        outside = self.write('image', '2026-03/Thumb/outside')
        self.scan()
        os.remove(local)
        role = os.path.dirname(local)
        with patch.object(self.media, '_cache_eligible', return_value=True, create=True):
            self.media.scan_targets([self.target(root=role)], cache=self.cache)
        self.assertEqual(self.cache.snapshot_stats()['entries'], 1)
        self.assertEqual(self.cache.get((self.media._key(outside), os.stat(outside).st_dev,
                                         os.stat(outside).st_ino, os.stat(outside).st_size,
                                         os.stat(outside).st_mtime_ns,
                                         self.media._MEDIA_TYPE_RULES_VERSION)), (True, 'image'))

    def test_replaced_directory_rebuilds_ancestors_and_old_records_stay_rejected(self):
        path = self.write('image', '2026-03/Ori/image')
        old_record = self.scan().files[0]
        directory = os.path.dirname(path)
        saved = directory + '-saved'
        os.rename(directory, saved)
        os.makedirs(directory)
        os.rename(os.path.join(saved, os.path.basename(path)), path)
        current = self.scan().files[0]
        self.assertEqual(current.stat_identity, old_record.stat_identity)
        self.assertNotEqual(current.stat_identity.ancestors, old_record.stat_identity.ancestors)
        self.assertEqual(self.media.delete_media_files([old_record]).failed, [path])
        self.assertEqual(self.media.delete_media_files([current]).succeeded, [path])

    def test_cache_rebuilds_current_previews_and_progress_on_every_scan(self):
        token = '0123456789abcdef0123456789abcdef'
        video = self.write('video', '2026-03/Ori/' + token, MP4)
        cover = self.write('video', '2026-03/Thumb/' + token + '_0', PNG)
        progress = []
        with patch.object(self.media, '_cache_eligible', return_value=True, create=True):
            result = self.media.scan_targets([self.target('video')],
                                             lambda *args: progress.append(args),
                                             cache=self.cache)
            os.remove(cover)
            again = self.media.scan_targets([self.target('video')], cache=self.cache)
        self.assertEqual(next(item for item in result.files if item.path == video).preview_path,
                         cover)
        self.assertIsNone(next(item for item in again.files if item.path == video).preview_path)
        self.assertEqual(progress[-1], (2, 2))

    def test_header_errors_and_changed_snapshots_are_not_cached(self):
        self.write('image', '2026-03/Ori/image')
        with patch.object(self.media, '_cache_eligible', return_value=True, create=True), \
                patch.object(self.media, '_read_kind_snapshot', side_effect=PermissionError('denied')) as read:
            first = self.media.scan_targets([self.target()], cache=self.cache)
            second = self.media.scan_targets([self.target()], cache=self.cache)
        self.assertEqual(first.files, [])
        self.assertEqual(second.files, [])
        self.assertEqual(read.call_count, 2)
        self.assertEqual(self.cache.snapshot_stats()['entries'], 0)
        self.assertTrue(first.errors and second.errors)

        real_read = self.media._read_kind_snapshot
        path = os.path.join(self.pic, '2026-03', 'Ori', 'image')
        with patch.object(self.media, '_cache_eligible', return_value=True, create=True), \
                patch.object(self.media.os, 'name', 'portable'), \
                patch.object(self.media, '_read_kind_snapshot', wraps=real_read) as read:
            def changed_during_read(filename):
                result = real_read(filename)
                with open(filename, 'ab') as stream:
                    stream.write(b'changed')
                return result
            read.side_effect = changed_during_read
            self.media.scan_targets([self.target()], cache=self.cache)
            self.media.scan_targets([self.target()], cache=self.cache)
        self.assertEqual(read.call_count, 2)
        self.assertTrue(os.path.exists(path))
        self.assertEqual(self.cache.snapshot_stats()['entries'], 0)

    def test_pruning_keeps_enumerated_paths_after_header_failure_or_ineligible_scan(self):
        path = self.write('image', '2026-03/Ori/image')
        self.scan()
        with patch.object(self.media, '_cache_eligible', return_value=False):
            self.media.scan_targets([self.target()], cache=self.cache)
        self.assertEqual(self.cache.snapshot_stats()['entries'], 1)
        with open(path, 'ab') as stream:
            stream.write(b'new snapshot')
        with patch.object(self.media, '_read_kind_snapshot', side_effect=PermissionError('denied')):
            result = self.scan()
        self.assertTrue(result.errors)
        self.assertEqual(self.cache.snapshot_stats()['entries'], 1)

    def test_qualification_resolves_each_target_and_refreshes_on_next_scan(self):
        self.write('image', '2026-03/Ori/image')
        self.write('video', '2026-03/Ori/video', MP4)
        targets = [self.target(), self.target('video')]
        with patch.object(self.media, '_cache_eligible', side_effect=[True, False, False, False],
                          create=True) as eligible, \
                patch.object(self.media, '_read_kind_snapshot', wraps=self.media._read_kind_snapshot) as read:
            self.media.scan_targets(targets, cache=self.cache)
            self.assertEqual(self.cache.snapshot_stats()['entries'], 1)
            self.media.scan_targets(targets, cache=self.cache)
        self.assertEqual(eligible.call_count, 4)
        self.assertEqual(read.call_count, 4)

    def test_cache_hits_do_not_lstat_or_reopen_each_file(self):
        path = self.write('image', '2026-03/Ori/image')
        self.scan()
        real_lstat = os.lstat

        def no_file_stat(filename, *args, **kwargs):
            if os.path.normcase(filename) == os.path.normcase(path):
                raise AssertionError('cache hit restatted file')
            return real_lstat(filename, *args, **kwargs)

        with patch.object(self.media, '_read_kind_snapshot', side_effect=AssertionError('cache hit reopened')), \
                patch.object(self.media.os, 'lstat', side_effect=no_file_stat):
            result = self.scan()
        self.assertEqual([item.path for item in result.files], [path])

    def test_zero_file_identity_and_portable_platform_never_cache(self):
        path = self.write('image', '2026-03/Ori/image')
        real_entry_stat = self.media._entry_stat
        real_read = self.media._read_kind_snapshot

        def zero_identity(entry, device):
            info = real_entry_stat(entry, device)
            return info._replace(st_dev=0, st_ino=0) if os.path.isfile(entry.path) else info

        with patch.object(self.media, '_cache_eligible', return_value=True, create=True), \
                patch.object(self.media, '_entry_stat', side_effect=zero_identity), \
                patch.object(self.media, '_read_kind_snapshot', wraps=real_read) as read:
            self.media.scan_targets([self.target()], cache=self.cache)
            self.media.scan_targets([self.target()], cache=self.cache)
        self.assertEqual(read.call_count, 2)
        self.assertEqual(self.cache.snapshot_stats()['entries'], 0)

        with patch.object(self.media.os, 'name', 'portable'), \
                patch.object(self.media, '_read_kind_snapshot', wraps=real_read) as read:
            self.media.scan_targets([self.target()], cache=self.cache)
            self.media.scan_targets([self.target()], cache=self.cache)
        self.assertEqual(read.call_count, 2)

    def test_cached_same_key_rewrite_is_rejected_by_live_deletion_check(self):
        path = self.write('image', '2026-03/Ori/image')
        first = self.scan().files[0]
        timestamp = first.mtime_ns
        with open(path, 'wb') as stream:
            stream.write(b'x' * len(PNG))
        os.utime(path, ns=(timestamp, timestamp))
        second = self.scan().files
        self.assertEqual([item.path for item in second], [path])
        deleted = self.media.delete_media_files(second)
        self.assertEqual(deleted.succeeded, [])
        self.assertEqual(deleted.failed, [path])
        self.assertTrue(os.path.exists(path))

    def test_entry_metadata_error_protects_the_entire_target_from_pruning(self):
        stale = self.write('image', '2026-03/Ori/stale')
        current = self.write('image', '2026-03/Ori/current')
        self.scan()
        os.remove(stale)
        real_entry_stat = self.media._entry_stat

        def failing_stat(entry, device):
            if os.path.normcase(entry.path) == os.path.normcase(current):
                raise OSError('fixture metadata failure')
            return real_entry_stat(entry, device)

        with patch.object(self.media, '_entry_stat', side_effect=failing_stat):
            result = self.scan()
        self.assertTrue(result.errors)
        self.assertEqual(self.cache.snapshot_stats()['entries'], 2)

    def test_unsupported_or_failed_qualification_and_uncached_call_reread(self):
        self.write('image', '2026-03/Ori/image')
        real_read = self.media._read_kind_snapshot
        with patch.object(self.media, '_cache_eligible', return_value=False, create=True), \
                patch.object(self.media, '_read_kind_snapshot', wraps=real_read) as read:
            self.media.scan_targets([self.target()], cache=self.cache)
            self.media.scan_targets([self.target()], cache=self.cache)
            self.media.scan_targets([self.target()])
        self.assertEqual(read.call_count, 3)
        self.assertEqual(self.cache.snapshot_stats()['entries'], 0)

        with patch.object(self.media, '_cache_eligible', side_effect=OSError('volume query failed'),
                          create=True), \
                patch.object(self.media, '_read_kind_snapshot', wraps=real_read) as read:
            self.media.scan_targets([self.target()], cache=self.cache)
        self.assertEqual(read.call_count, 1)
        self.assertEqual(self.cache.snapshot_stats()['entries'], 0)

        with patch.object(self.media, '_cache_eligible', side_effect=RuntimeError('native query failed'),
                          create=True), \
                patch.object(self.media, '_read_kind_snapshot', wraps=real_read) as read:
            result = self.media.scan_targets([self.target()], cache=self.cache)
        self.assertEqual(read.call_count, 1)
        self.assertEqual(len(result.files), 1)

    def test_overlapping_failed_scope_is_protected_in_either_target_order(self):
        for broad_first in (True, False):
            with self.subTest(broad_first=broad_first):
                self.cache = MediaKindCache()
                protected = self.write('image', '2026-03/Ori/missing')
                overlap_seen = self.write('image', '2026-03/Ori/seen')
                sibling_missing = self.write('image', '2026-03/Thumb/missing')
                sibling_seen = self.write('image', '2026-03/Thumb/seen')
                outside = self.write('video', '2026-03/Ori/outside', MP4)
                paths = (protected, overlap_seen, sibling_missing, sibling_seen, outside)
                keys = {}
                for path in paths:
                    info = os.stat(path)
                    keys[path] = (self.media._key(path), info.st_dev, info.st_ino,
                                  info.st_size, info.st_mtime_ns,
                                  self.media._MEDIA_TYPE_RULES_VERSION)
                self.scan()
                self.scan(self.target('video'))
                self.assertEqual(self.cache.snapshot_stats()['entries'], 5)
                for path in (protected, sibling_missing, outside):
                    os.remove(path)

                role = os.path.dirname(protected)
                targets = [self.target(), self.target(root=role)]
                if not broad_first:
                    targets.reverse()
                real_entries = self.media._entries
                role_calls = []
                failed_call = 2 if broad_first else 1

                def failing_entries(directory, errors, expected_identity=None):
                    if self.media._key(directory) == self.media._key(role):
                        role_calls.append(directory)
                        if len(role_calls) == failed_call:
                            errors.append(directory + ': fixture enumeration denied')
                            return []
                    return real_entries(directory, errors, expected_identity)

                progress = []
                hits = self.cache.snapshot_stats()['hits']
                with patch.object(self.media, '_cache_eligible', return_value=True), \
                        patch.object(self.media, '_entries', side_effect=failing_entries), \
                        patch.object(self.media, '_read_kind_snapshot',
                                     wraps=self.media._read_kind_snapshot) as read:
                    result = self.media.scan_targets(
                        targets, lambda *args: progress.append(args), cache=self.cache)
                self.assertEqual(len(role_calls), 2)
                self.assertEqual(result.errors, [role + ': fixture enumeration denied'])
                self.assertCountEqual([item.path for item in result.files],
                                      [overlap_seen, sibling_seen])
                self.assertEqual(progress[-1], (2, 2))
                self.assertEqual(read.call_count, 0)
                self.assertEqual(self.cache.snapshot_stats()['hits'] - hits, 2)
                self.assertEqual(self.cache.snapshot_stats()['entries'], 4)
                for path in (protected, overlap_seen, sibling_seen):
                    self.assertEqual(self.cache.get(keys[path]), (True, 'image'))
                self.assertEqual(self.cache.get(keys[outside]), (True, 'video'))
                self.assertEqual(self.cache.get(keys[sibling_missing]), (False, None))

                with patch.object(self.media, '_cache_eligible', return_value=True):
                    complete = self.media.scan_targets(targets, cache=self.cache)
                self.assertEqual(complete.errors, [])
                self.assertCountEqual([item.path for item in complete.files],
                                      [overlap_seen, sibling_seen])
                self.assertEqual(self.cache.snapshot_stats()['entries'], 3)
                self.assertEqual(self.cache.get(keys[protected]), (False, None))
                for path in (overlap_seen, sibling_seen):
                    self.assertEqual(self.cache.get(keys[path]), (True, 'image'))
                self.assertEqual(self.cache.get(keys[outside]), (True, 'video'))

    def test_successful_scope_prunes_missing_paths_but_failed_scope_is_protected(self):
        removed = self.write('image', '2026-03/Ori/removed')
        retained = self.write('image', '2026-03/Ori/retained')
        self.scan()
        os.remove(removed)
        original_entries = self.media._entries

        def failing_entries(directory, errors, expected_identity=None):
            if os.path.normcase(directory) == os.path.normcase(os.path.dirname(retained)):
                errors.append(directory + ': fixture failure')
                return []
            return original_entries(directory, errors, expected_identity)

        with patch.object(self.media, '_entries', side_effect=failing_entries):
            self.scan()
        self.assertEqual(self.cache.snapshot_stats()['entries'], 2)
        self.scan()
        self.assertEqual(self.cache.snapshot_stats()['entries'], 1)
        self.assertEqual(self.cache.snapshot_stats()['hits'], 1)


if __name__ == '__main__':
    unittest.main()
