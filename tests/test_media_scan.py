"""Synthetic-only coverage of scan scope, media identity and verified removal."""

import builtins
import datetime
import importlib
import os
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from lib.media_types import ScanTarget


PNG = b'\x89PNG\r\n\x1a\n' + b'broken but identified image'
JPEG = b'\xff\xd8\xff\xe0' + b'identified JPEG'
MP4 = b'\x00\x00\x00\x18ftypisom\x00\x00\x00\x00isommp42'
TOKEN = '0123456789abcdef0123456789abcdef'


def bmff(brand, compatible=b''):
    return (16 + len(compatible)).to_bytes(4, 'big') + b'ftyp' + brand + b'\0' * 4 + compatible


class MediaScanTests(unittest.TestCase):
    def setUp(self):
        try:
            self.media = importlib.import_module('lib.media_scan')
        except ImportError:
            self.media = None
        self.assertIsNotNone(self.media, 'media scanner is not implemented')
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = self.temp.name
        self.pic = os.path.join(self.base, '123', 'nt_qq', 'nt_data', 'Pic')
        self.video = os.path.join(self.base, '123', 'nt_qq', 'nt_data', 'Video')
        self.legacy = os.path.join(self.base, '123', 'Image', 'Group2')

    def write(self, root, relative, contents=PNG, month=(2026, 3)):
        path = os.path.join(root, *relative.split('/'))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as stream:
            stream.write(contents)
        timestamp = datetime.datetime(month[0], month[1], 15, 12).timestamp()
        os.utime(path, (timestamp, timestamp))
        return path

    def target(self, category='image', root=None):
        category_root = {'image': self.pic, 'video': self.video,
                         'legacy_image': self.legacy}[category]
        return ScanTarget(root or category_root, category,
                          'legacy' if category == 'legacy_image' else 'ntqq', category_root)

    def scan(self, *targets):
        return self.media.scan_targets(targets or [self.target()])

    def test_only_exact_completed_ntqq_layout_is_scanned(self):
        original = self.write(self.pic, '2026-01/Ori/a.jpg')
        thumb = self.write(self.pic, '2026-02/Thumb/b')
        for relative in ('2026-01/OriTemp/a.jpg', '2026-01/ThumbTemp/a.jpg',
                         '2026-01/Ori/nested/a.jpg', '2026-01/File/a.jpg',
                         '2026-13/Ori/a.jpg', '0000-01/Ori/a.jpg',
                         '2026-1/Ori/a.jpg', 'a.jpg', '2026-01/a.jpg'):
            self.write(self.pic, relative)
        result = self.scan()
        self.assertEqual({item.path for item in result.files}, {original, thumb})
        self.assertEqual({item.role for item in result.files}, {'original', 'thumbnail'})
        self.assertTrue(result.skipped_counts)

    def test_local_month_and_role_scopes_do_not_expand(self):
        first = self.write(self.pic, '2026-01/Ori/a')
        second = self.write(self.pic, '2026-01/Thumb/b')
        self.write(self.pic, '2026-02/Ori/c')
        month = self.scan(self.target(root=os.path.join(self.pic, '2026-01')))
        role = self.scan(self.target(root=os.path.dirname(first)))
        self.assertEqual({item.path for item in month.files}, {first, second})
        self.assertEqual([item.path for item in role.files], [first])
        self.assertEqual(role.files[0].target_root, os.path.dirname(first))

    def test_invalid_target_scope_and_category_cannot_scan_other_resources(self):
        outside = self.write(self.base, 'File/2026-01/Ori/file')
        self.write(self.pic, '2026-01/Ori/a')
        targets = [ScanTarget(self.base, 'image', 'ntqq', self.pic),
                   ScanTarget(os.path.dirname(outside), 'image', 'ntqq', self.pic),
                   ScanTarget(self.pic, 'video', 'ntqq', self.pic),
                   ScanTarget(self.pic, 'image', 'legacy', self.pic)]
        result = self.scan(*targets)
        self.assertEqual(result.files, [])
        self.assertTrue(result.errors)

    def test_signature_controls_type_even_with_wrong_or_missing_extension(self):
        wanted = [self.write(self.pic, '2026-01/Ori/no-extension', JPEG),
                  self.write(self.pic, '2026-01/Ori/wrong.mp4', PNG),
                  self.write(self.pic, '2026-01/Ori/special.cache', PNG)]
        self.write(self.pic, '2026-01/Ori/fake.jpg', b'text, not media')
        self.write(self.pic, '2026-01/Ori/video.png', MP4)
        result = self.scan()
        self.assertEqual({item.path for item in result.files}, set(wanted))
        self.assertTrue(all(item.category == 'image' for item in result.files))

    def test_supported_image_signatures_include_bmff_brand_discrimination(self):
        signatures = [JPEG, PNG, b'GIF87a123', b'GIF89a123',
                      b'RIFF\x10\0\0\0WEBPVP8 ', b'BM' + b'\0' * 20,
                      bmff(b'avif'), bmff(b'heic'), bmff(b'mif1', b'heix'),
                      bmff(b'isom', b'avif')]
        wanted = [self.write(self.pic, '2026-01/Ori/image-{}'.format(index), data)
                  for index, data in enumerate(signatures)]
        self.write(self.pic, '2026-01/Ori/unknown.avif', bmff(b'zzzz'))
        self.write(self.pic, '2026-01/Ori/short.heic', b'\0\0\0\x18ftypheic')
        result = self.scan()
        self.assertEqual({item.path for item in result.files}, set(wanted))

    def test_video_containers_are_distinguished_from_images_and_unknown_ebml(self):
        signatures = [MP4, bmff(b'qt  '), bmff(b'3gp6'), bmff(b'M4V '),
                      b'RIFF\x10\0\0\0AVI LIST',
                      b'\x1a\x45\xdf\xa3\x87\x42\x82\x84webm',
                      b'\x1a\x45\xdf\xa3\x8b\x42\x82\x88matroska']
        wanted = [self.write(self.video, '2026-01/Ori/video-{}'.format(index), data)
                  for index, data in enumerate(signatures)]
        self.write(self.video, '2026-01/Ori/image.mp4', bmff(b'heic'))
        self.write(self.video, '2026-01/Ori/unknown.webm', b'\x1a\x45\xdf\xa3unknown')
        cover = self.write(self.video, '2026-01/Thumb/cover.png')
        self.write(self.video, '2026-01/Thumb/video.mp4', MP4)
        result = self.scan(self.target('video'))
        self.assertEqual({item.path for item in result.files}, set(wanted + [cover]))
        self.assertTrue(all(item.category == 'video' for item in result.files))

    def test_audio_bmff_major_brands_override_generic_video_compatibility(self):
        audio_brands = (b'M4A ', b'M4B ', b'M4P ', b'F4A ', b'F4B ')
        for index, brand in enumerate(audio_brands):
            for name in ('audio.m4a', 'extensionless', 'renamed.mp4'):
                self.write(self.video, '2026-01/Ori/{}-{}'.format(index, name),
                           bmff(brand, brand + b'isomiso2'))
        # Exact ftyp prefix of the reviewer's FFmpeg AAC-only reproduction.
        self.write(self.video, '2026-01/Ori/reproduced.mp4',
                   b'\x00\x00\x00\x1cftypM4A \x00\x00\x02\x00M4A isomiso2')
        result = self.scan(self.target('video'))
        self.assertEqual(result.files, [])
        self.assertEqual(result.skipped_counts.get('unknown_type'), 16)

    def test_explicit_audio_compatible_brand_vetoes_generic_video_major_brand(self):
        for index, brand in enumerate((b'M4A ', b'M4B ', b'M4P ', b'F4A ', b'F4B ')):
            self.write(self.video, '2026-01/Ori/renamed-{}.mp4'.format(index),
                       bmff(b'isom', b'iso2' + brand))
        result = self.scan(self.target('video'))
        self.assertEqual(result.files, [])

    def test_deletion_rejects_audio_brands_even_when_file_snapshot_is_unchanged(self):
        for brand in (b'M4A ', b'M4B ', b'M4P ', b'F4A ', b'F4B '):
            for name in ('audio.m4a', 'extensionless', 'renamed.mp4'):
                with self.subTest(brand=brand, name=name):
                    path = self.write(self.video, '2026-01/Ori/' + name,
                                      bmff(b'isom', b'isomiso2'))
                    item = next(item for item in self.scan(self.target('video')).files
                                if item.path == path)
                    # Preserve inode, size and mtime so only the type recheck can reject it.
                    with open(path, 'wb') as stream:
                        stream.write(bmff(brand, b'isomiso2'))
                    os.utime(path, ns=(item.mtime_ns, item.mtime_ns))
                    current = os.stat(path)
                    self.assertEqual((current.st_dev, current.st_ino), item.stat_identity)
                    self.assertEqual((current.st_size, current.st_mtime_ns),
                                     (item.size, item.mtime_ns))
                    result = self.media.delete_media_files([item])
                    self.assertEqual(result.succeeded, [])
                    self.assertEqual(result.failed, [path])
                    self.assertTrue(os.path.exists(path))

    def test_generic_mp4_and_video_brands_keep_extension_independent_support(self):
        headers = (MP4, bmff(b'isom', b'isomiso2avc1mp41'),
                   bmff(b'mp42', b'isomiso2'), bmff(b'M4V ', b'isomiso2'))
        wanted = []
        for index, header in enumerate(headers):
            for name in ('clip.mp4', 'extensionless', 'renamed.cache'):
                wanted.append(self.write(self.video, '2026-01/Ori/{}-{}'.format(index, name),
                                         header))
        result = self.scan(self.target('video'))
        self.assertEqual({item.path for item in result.files}, set(wanted))
        deleted = self.media.delete_media_files(result.files)
        self.assertEqual(set(deleted.succeeded), set(wanted))
        self.assertEqual(deleted.failed, [])

    def test_temporary_empty_database_and_config_files_are_never_candidates(self):
        for name in ('a.tmp', 'b.part', 'c.download', 'd.crdownload',
                     'e.mp4.part', 'settings.ini', 'data.db', 'data.sqlite', 'a.db-wal'):
            self.write(self.pic, '2026-01/Ori/' + name, PNG)
        self.write(self.pic, '2026-01/Ori/zero.png', b'')
        result = self.scan()
        self.assertEqual(result.files, [])
        self.assertEqual(sum(result.skipped_counts.values()), 10)

    def test_corrupt_but_identifiable_image_is_kept_without_decoding(self):
        path = self.write(self.pic, '2026-01/Ori/corrupt.png', PNG)
        result = self.scan()
        self.assertEqual([item.path for item in result.files], [path])
        self.assertEqual(result.files[0].preview_path, path)

    def test_mtime_nanoseconds_and_identity_are_preserved_not_storage_month(self):
        path = self.write(self.pic, '2025-12/Ori/a', month=(2026, 3))
        timestamp = os.stat(path).st_mtime_ns + 123400
        os.utime(path, ns=(timestamp, timestamp))
        item = self.scan().files[0]
        self.assertEqual((item.year, item.month, item.storage_month), (2026, 3, '2025-12'))
        self.assertEqual(item.mtime_ns, timestamp)
        self.assertEqual(item.stat_identity, (os.stat(path).st_dev, os.stat(path).st_ino))
        self.assertEqual(item.size, len(PNG))

    def test_last_representable_instant_of_month_uses_exact_mtime_month(self):
        path = self.write(self.pic, '2025-12/Ori/boundary')
        april_ns = int(datetime.datetime(2026, 4, 1).timestamp()) * 1000000000
        timestamp = april_ns - 100
        os.utime(path, ns=(timestamp, timestamp))
        item = self.scan().files[0]
        self.assertEqual(item.mtime_ns, timestamp)
        self.assertEqual((item.year, item.month), (2026, 3))

    def test_replaced_regular_source_directory_is_rejected_even_if_file_moved_back(self):
        path = self.write(self.pic, '2026-01/Ori/first')
        files = self.scan().files
        directory = os.path.dirname(path)
        saved = directory + '-saved'
        os.rename(directory, saved)
        os.makedirs(directory)
        os.rename(os.path.join(saved, 'first'), path)
        result = self.media.delete_media_files(files)
        self.assertEqual(result.failed, [path])
        self.assertTrue(os.path.exists(path))

    def test_ambiguous_duplicate_cover_variants_are_not_paired(self):
        video, cover = self.video_pair()
        self.write(self.video, '2026-01/Thumb/' + TOKEN + '_0.jpg', JPEG)
        files = self.scan(self.target('video')).files
        original = next(item for item in files if item.path == video)
        self.assertIsNone(original.preview_path)
        self.assertEqual([item.path for item in self.media.build_deletion_records(files, [video])], [video])

    def test_original_numeric_suffix_can_match_confirmed_zero_cover(self):
        video = self.write(self.video, '2026-01/Ori/' + TOKEN + '_123.mp4', MP4)
        cover = self.write(self.video, '2026-01/Thumb/' + TOKEN + '_0.png')
        files = self.scan(self.target('video')).files
        self.assertEqual(next(item.preview_path for item in files if item.path == video), cover)

    def test_malformed_container_markers_are_not_identified_as_media(self):
        for index, data in enumerate((b'RIFF', b'\0\0\0\x08ftypheic',
                                      bmff(b'zzzz', b'abcd'), b'\x1a\x45\xdf\xa3webm',
                                      b'\x1a\x45\xdf\xa3\x87\x42\x82\x88webm')):
            self.write(self.pic, '2026-01/Ori/fake-{}.heic'.format(index), data)
            self.write(self.video, '2026-01/Ori/fake-{}.webm'.format(index), data)
        self.assertEqual(self.scan(self.target(), self.target('video')).files, [])

    def test_ebml_doctype_outside_header_or_inside_other_element_is_not_video(self):
        invalid = [b'\x1a\x45\xdf\xa3\x80\x42\x82\x84webm',
                   b'\x1a\x45\xdf\xa3\x89\xec\x87\x42\x82\x84webm']
        for index, data in enumerate(invalid):
            self.write(self.video, '2026-01/Ori/fake-{}.webm'.format(index), data)
        self.assertEqual(self.scan(self.target('video')).files, [])

    def test_multiple_originals_with_same_identifier_do_not_claim_one_cover(self):
        video, cover = self.video_pair()
        another = self.write(self.video, '2026-01/Ori/' + TOKEN + '_123.mp4', MP4)
        files = self.scan(self.target('video')).files
        originals = [item for item in files if item.role == 'original']
        self.assertEqual(len(originals), 2)
        self.assertTrue(all(item.preview_path is None for item in originals))
        self.assertEqual([item.path for item in self.media.build_deletion_records(files, [video])], [video])
        self.assertEqual([item.path for item in self.media.build_deletion_records(files, [another])], [another])

    @patch('lib.media_scan.os.name', 'portable')
    def test_snapshot_change_while_header_is_read_skips_the_file(self):
        path = self.write(self.pic, '2026-01/Ori/first')
        real_open = builtins.open

        class ChangingReader:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def read(self, size):
                with real_open(path, 'ab') as stream:
                    stream.write(b'changed')
                return PNG

        with patch('builtins.open', return_value=ChangingReader()):
            result = self.scan()
        self.assertEqual(result.files, [])
        self.assertEqual(result.skipped_counts.get('changed'), 1)

    @patch('lib.media_scan.os.name', 'portable')
    def test_same_size_same_mtime_replacement_while_header_is_read_is_skipped(self):
        path = self.write(self.pic, '2026-01/Ori/first')
        replacement = self.write(self.base, 'replacement',
                                 b'\xff\xd8\xff' + b'x' * (len(PNG) - 3))
        timestamp = os.stat(path).st_mtime_ns

        class ReplacingReader:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def read(self, size):
                os.replace(replacement, path)
                os.utime(path, ns=(timestamp, timestamp))
                return PNG

        with patch('builtins.open', return_value=ReplacingReader()):
            result = self.scan()

        self.assertEqual(result.files, [])
        self.assertEqual(result.skipped_counts.get('changed'), 1)

    @patch('lib.media_scan.os.name', 'portable')
    def test_path_replacement_after_header_open_is_skipped(self):
        path = self.write(self.pic, '2026-01/Ori/first')
        replacement = self.write(self.base, 'replacement', JPEG)
        timestamp = os.stat(path).st_mtime_ns
        real_read = self.media._read_kind_snapshot

        def replacing_after_read(filename):
            result = real_read(filename)
            os.replace(replacement, path)
            os.utime(path, ns=(timestamp, timestamp))
            return result

        with patch('lib.media_scan._read_kind_snapshot', side_effect=replacing_after_read):
            result = self.scan()

        self.assertEqual(result.files, [])
        self.assertEqual(result.skipped_counts.get('changed'), 1)

    def test_directory_replaced_after_enumeration_is_not_traversed(self):
        self.write(self.pic, '2026-01/Ori/original')
        month = os.path.join(self.pic, '2026-01')
        saved = month + '-saved'
        real_entries = self.media._entries
        replaced = [False]

        def replace_after_listing(directory, errors, expected_identity=None):
            entries = real_entries(directory, errors, expected_identity)
            if os.path.normcase(directory) == os.path.normcase(self.pic) and not replaced[0]:
                replaced[0] = True
                os.rename(month, saved)
                self.write(self.pic, '2026-01/Ori/replacement')
            return entries

        with patch('lib.media_scan._entries', side_effect=replace_after_listing):
            result = self.scan()

        self.assertTrue(replaced[0])
        self.assertEqual(result.files, [])
        self.assertTrue(any('changed' in str(error) for error in result.errors))

    def test_snapshot_change_during_deletion_type_check_retains_file(self):
        path = self.write(self.pic, '2026-01/Ori/first')
        files = self.scan().files
        real_open = builtins.open

        class ChangingReader:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def read(self, size):
                with real_open(path, 'ab') as stream:
                    stream.write(b'changed')
                return PNG

        with patch('builtins.open', return_value=ChangingReader()):
            result = self.media.delete_media_files(files)
        self.assertEqual(result.failed, [path])
        self.assertTrue(os.path.exists(path))

    def test_missing_files_fail_individually_and_empty_deletion_completes_progress(self):
        path = self.write(self.pic, '2026-01/Ori/first')
        files = self.scan().files
        os.remove(path)
        self.assertEqual(self.media.delete_media_files(files).failed, [path])
        progress = []
        result = self.media.delete_media_files([], lambda *args: progress.append(args))
        self.assertEqual(result.succeeded, [])
        self.assertEqual(result.failed, [])
        self.assertEqual(progress[-1], (0, 0))

    def test_legacy_recurses_but_only_confirmed_images(self):
        first = self.write(self.legacy, 'a/b/c/one')
        second = self.write(self.legacy, 'two.jpg', JPEG)
        self.write(self.legacy, 'a/video.mp4', MP4)
        self.write(self.legacy, 'a/OriTemp/temporary.jpg')
        self.write(self.legacy, 'a/ThumbTemp/temporary.jpg')
        result = self.scan(self.target('legacy_image'))
        self.assertEqual({item.path for item in result.files}, {first, second})
        self.assertTrue(all(item.storage_month is None and item.role == 'original'
                            for item in result.files))

    def test_scan_reuses_directory_ancestor_snapshots(self):
        expected = {self.write(self.legacy, 'a/b/file-{}'.format(index), PNG if index % 2 else JPEG)
                    for index in range(8)}
        real_lstat = os.lstat
        calls = []

        def counted_lstat(path, *args, **kwargs):
            calls.append(path)
            return real_lstat(path, *args, **kwargs)

        with patch('lib.media_scan.os.lstat', side_effect=counted_lstat):
            result = self.scan(self.target('legacy_image'))

        self.assertEqual({item.path for item in result.files}, expected)
        self.assertLess(len(calls), 26)

    def test_duplicate_and_overlapping_targets_count_each_path_once(self):
        first = self.write(self.pic, '2026-01/Ori/a')
        second = self.write(self.pic, '2026-01/Thumb/b')
        result = self.scan(self.target(), self.target(),
                           self.target(root=os.path.dirname(first)))
        self.assertEqual(len(result.files), 2)
        self.assertEqual({item.path for item in result.files}, {first, second})

    def test_empty_targets_complete_progress_without_errors(self):
        os.makedirs(self.pic)
        progress = []
        result = self.media.scan_targets([self.target()], lambda *args: progress.append(args))
        self.assertEqual(result.files, [])
        self.assertEqual(result.errors, [])
        self.assertEqual(progress[-1], (0, 0))

    def test_scan_progress_finishes_with_all_candidates_accounted_for(self):
        self.write(self.pic, '2026-01/Ori/a')
        self.write(self.pic, '2026-01/Ori/b', b'unknown')
        progress = []
        self.media.scan_targets([self.target()], lambda *args: progress.append(args))
        self.assertEqual(progress[-1], (2, 2))
        self.assertTrue(all(0 <= current <= total for current, total in progress))

    def test_scan_progress_excludes_ignored_and_empty_files(self):
        self.write(self.pic, '2026-01/Ori/ignored.tmp')
        self.write(self.pic, '2026-01/Ori/empty', b'')
        accepted = self.write(self.pic, '2026-01/Ori/accepted')
        progress = []

        result = self.media.scan_targets(
            [self.target()], lambda current, total: progress.append((current, total)))

        self.assertEqual([item.path for item in result.files], [accepted])
        self.assertEqual(result.skipped_counts, {'excluded_extension': 1, 'empty': 1})
        self.assertEqual(progress[-1], (1, 1))

    def test_ntqq_local_role_scan_keeps_only_direct_media_and_reports_filtered_files(self):
        accepted = self.write(self.pic, '2026-01/Ori/accepted')
        self.write(self.pic, '2026-01/Ori/ignored.json')
        self.write(self.pic, '2026-01/Ori/nested/hidden')
        self.write(self.pic, '2026-01/Thumb/other')
        progress = []
        role_root = os.path.join(self.pic, '2026-01', 'Ori')

        result = self.media.scan_targets(
            [self.target(root=role_root)],
            lambda current, total: progress.append((current, total)))

        self.assertEqual([item.path for item in result.files], [accepted])
        self.assertEqual(result.skipped_counts.get('excluded_extension'), 1)
        self.assertEqual(result.skipped_counts.get('layout'), 1)
        self.assertEqual(progress[-1], (1, 1))

    def test_permission_errors_are_reported_and_other_files_survive(self):
        denied = self.write(self.pic, '2026-01/Ori/denied')
        good = self.write(self.pic, '2026-01/Thumb/good')
        real_entries = self.media._entries

        def entries(path, errors, expected_identity=None):
            if os.path.normcase(str(path)) == os.path.normcase(os.path.dirname(denied)):
                errors.append('fixture directory denied')
                return []
            return real_entries(path, errors, expected_identity)

        with patch('lib.media_scan._entries', side_effect=entries):
            result = self.scan()
        self.assertEqual([item.path for item in result.files], [good])
        self.assertTrue(any('denied' in str(error) for error in result.errors))

    @patch('lib.media_scan.os.name', 'portable')
    def test_unreadable_headers_are_reported_without_including_file(self):
        denied = self.write(self.pic, '2026-01/Ori/denied')
        real_open = builtins.open

        def open_file(path, *args, **kwargs):
            if str(path) == denied:
                raise PermissionError('fixture header denied')
            return real_open(path, *args, **kwargs)

        with patch('builtins.open', side_effect=open_file):
            result = self.scan()
        self.assertEqual(result.files, [])
        self.assertTrue(result.errors)

    @patch('lib.media_scan.os.name', 'portable')
    def test_large_video_reads_only_a_fixed_header(self):
        path = self.write(self.video, '2026-01/Ori/large.mp4', MP4)
        with open(path, 'ab') as stream:
            stream.truncate(100 * 1024 * 1024)
        real_open = builtins.open
        reads = []

        class HeaderReader:
            def __enter__(self):
                self.stream = real_open(path, 'rb')
                return self

            def __exit__(self, *args):
                self.stream.close()

            def read(self, size=-1):
                reads.append(size)
                if not 0 < size <= 4096:
                    raise AssertionError('unbounded media read')
                return self.stream.read(size)

        def open_file(filename, *args, **kwargs):
            return HeaderReader() if str(filename) == path else real_open(filename, *args, **kwargs)

        with patch('builtins.open', side_effect=open_file):
            result = self.scan(self.target('video'))
        self.assertEqual([item.path for item in result.files], [path])
        self.assertEqual(len(reads), 1)

    def video_pair(self, cover_month=(2026, 3), cover_name=None):
        video = self.write(self.video, '2026-01/Ori/' + TOKEN + '.mp4', MP4)
        cover = self.write(self.video, '2026-01/Thumb/' + (cover_name or TOKEN + '_0.png'),
                           month=cover_month)
        return video, cover

    def test_video_preview_uses_only_confirmed_complete_identifier_cover(self):
        video, cover = self.video_pair()
        orphan = self.write(self.video, '2026-01/Thumb/orphan_0.png')
        self.write(self.video, '2026-01/Thumb/' + TOKEN + '_720.png')
        self.write(self.video, '2026-01/Thumb/' + TOKEN[:16] + '_0.png')
        files = self.scan(self.target('video')).files
        by_path = {item.path: item for item in files}
        self.assertEqual(by_path[video].preview_path, cover)
        self.assertEqual(by_path[orphan].preview_path, orphan)
        records = self.media.build_deletion_records(files, [video])
        self.assertEqual({item.path for item in records}, {video, cover})

    def test_cross_mtime_cover_is_preview_only_and_never_added_to_single_delete(self):
        video, cover = self.video_pair(cover_month=(2026, 4))
        files = self.scan(self.target('video')).files
        original = next(item for item in files if item.path == video)
        self.assertEqual(original.preview_path, cover)
        self.assertEqual([item.path for item in self.media.build_deletion_records(files, [video])], [video])
        march = [item for item in files if (item.year, item.month) == (2026, 3)]
        self.assertEqual([item.path for item in self.media.build_deletion_records(march, [video])], [video])

    def test_storage_month_other_category_and_other_account_cannot_supply_cover(self):
        video = self.write(self.video, '2026-01/Ori/' + TOKEN + '.mp4', MP4)
        self.write(self.video, '2026-02/Thumb/' + TOKEN + '_0.png')
        self.write(self.pic, '2026-01/Thumb/' + TOKEN + '_0.png')
        other = os.path.join(self.base, '456', 'nt_qq', 'nt_data', 'Video')
        self.write(other, '2026-01/Thumb/' + TOKEN + '_0.png')
        files = self.scan(self.target('video'), self.target(),
                          ScanTarget(other, 'video', 'ntqq', other)).files
        original = next(item for item in files if item.path == video)
        self.assertIsNone(original.preview_path)
        self.assertEqual([item.path for item in self.media.build_deletion_records(files, [video])], [video])

    def test_local_original_scope_cannot_preview_or_delete_unscanned_cover(self):
        video, cover = self.video_pair()
        files = self.scan(self.target('video', os.path.dirname(video))).files
        self.assertIsNone(files[0].preview_path)
        records = self.media.build_deletion_records(files, [video, cover, video])
        self.assertEqual([item.path for item in records], [video])

    def test_deletion_builder_deduplicates_rejects_unknown_and_can_disable_related(self):
        video, cover = self.video_pair()
        files = self.scan(self.target('video')).files
        records = self.media.build_deletion_records(files + files, [video, video, 'unknown'], False)
        self.assertEqual([item.path for item in records], [video])
        records = self.media.build_deletion_records(files, [cover])
        self.assertEqual([item.path for item in records], [cover])

    def test_confirmed_deletion_list_is_fixed_before_files_or_selection_change(self):
        video, cover = self.video_pair()
        files = self.scan(self.target('video')).files
        records = self.media.build_deletion_records(files, [video])
        files.clear()
        later = self.write(self.video, '2026-01/Thumb/' + TOKEN + '_720.png')
        result = self.media.delete_media_files(records)
        self.assertEqual(set(result.succeeded), {video, cover})
        self.assertEqual(result.failed, [])
        self.assertTrue(os.path.exists(later))

    def test_changed_size_or_nanosecond_mtime_is_retained(self):
        first = self.write(self.pic, '2026-01/Ori/first')
        second = self.write(self.pic, '2026-01/Ori/second')
        files = self.scan().files
        with open(first, 'ab') as stream:
            stream.write(b'changed')
        timestamp = os.stat(second).st_mtime_ns + 100
        os.utime(second, ns=(timestamp, timestamp))
        result = self.media.delete_media_files(files)
        self.assertEqual(result.succeeded, [])
        self.assertEqual(set(result.failed), {first, second})
        self.assertTrue(os.path.exists(first) and os.path.exists(second))

    def test_same_size_and_mtime_replacement_is_retained_by_file_identity(self):
        path = self.write(self.pic, '2026-01/Ori/first')
        files = self.scan().files
        replacement = self.write(self.base, 'replacement', PNG)
        os.utime(replacement, ns=(files[0].mtime_ns, files[0].mtime_ns))
        os.replace(replacement, path)
        result = self.media.delete_media_files(files)
        self.assertEqual(result.failed, [path])
        self.assertTrue(os.path.exists(path))

    def test_changed_signature_is_retained_even_with_preserved_snapshot_fields(self):
        path = self.write(self.pic, '2026-01/Ori/first')
        files = self.scan().files
        with open(path, 'wb') as stream:
            stream.write(b'x' * len(PNG))
        os.utime(path, ns=(files[0].mtime_ns, files[0].mtime_ns))
        result = self.media.delete_media_files(files)
        self.assertEqual(result.failed, [path])
        self.assertTrue(os.path.exists(path))

    def test_outside_scope_and_illegal_layout_records_cannot_delete(self):
        path = self.write(self.pic, '2026-01/Ori/first')
        item = self.scan().files[0]
        outside = self.write(self.base, 'outside.png')
        outside_stat = os.stat(outside)
        forged = item._replace(path=outside, size=outside_stat.st_size,
                               mtime_ns=outside_stat.st_mtime_ns,
                               stat_identity=(outside_stat.st_dev, outside_stat.st_ino))
        invalid_scope = item._replace(target_root=self.base)
        result = self.media.delete_media_files([forged, invalid_scope])
        self.assertEqual(result.succeeded, [])
        self.assertTrue(os.path.exists(path) and os.path.exists(outside))

    def test_partial_remove_failure_keeps_failure_and_reports_unique_progress(self):
        first = self.write(self.pic, '2026-01/Ori/first')
        second = self.write(self.pic, '2026-01/Ori/second')
        files = self.scan().files
        real_remove = os.remove

        def remove(path):
            if path == second:
                raise PermissionError('fixture in use')
            return real_remove(path)

        progress = []
        with patch('lib.media_scan.os.remove', side_effect=remove):
            result = self.media.delete_media_files(files + files,
                                                   lambda *args: progress.append(args))
        self.assertEqual(result.succeeded, [first])
        self.assertEqual(result.failed, [second])
        self.assertFalse(os.path.exists(first))
        self.assertTrue(os.path.exists(second))
        self.assertEqual(progress[-1], (2, 2))

    def link_directory(self, destination, link):
        try:
            os.symlink(destination, link, target_is_directory=True)
        except OSError:
            if os.name != 'nt':
                self.skipTest('directory links unavailable')
            result = subprocess.run(['cmd', '/c', 'mklink', '/J', link, destination],
                                    capture_output=True)
            if result.returncode:
                self.skipTest('directory junctions unavailable')
        self.addCleanup(lambda: os.rmdir(link) if os.path.isdir(link) and
                        not os.path.islink(link) else os.unlink(link))

    def test_scan_does_not_traverse_directory_link_or_junction(self):
        outside = self.write(self.base, 'outside/linked.png')
        os.makedirs(os.path.join(self.pic, '2026-01'))
        self.link_directory(os.path.dirname(outside), os.path.join(self.pic, '2026-01', 'Ori'))
        self.assertEqual(self.scan().files, [])
        self.assertTrue(os.path.exists(outside))

    def test_replaced_target_root_link_or_junction_is_rejected(self):
        path = self.write(self.pic, '2026-01/Ori/first')
        files = self.scan().files
        saved = self.pic + '-saved'
        os.rename(self.pic, saved)
        self.link_directory(saved, self.pic)
        result = self.media.delete_media_files(files)
        self.assertEqual(result.failed, [path])
        self.assertTrue(os.path.exists(os.path.join(saved, '2026-01', 'Ori', 'first')))

    def test_replaced_ancestor_above_local_scope_is_rejected(self):
        path = self.write(self.pic, '2026-01/Ori/first')
        files = self.scan(self.target(root=os.path.dirname(path))).files
        account = os.path.dirname(os.path.dirname(os.path.dirname(self.pic)))
        saved = account + '-saved'
        os.rename(account, saved)
        self.link_directory(saved, account)
        result = self.media.delete_media_files(files)
        self.assertEqual(result.failed, [path])
        self.assertTrue(os.path.exists(path))

    def test_regular_looking_windows_reparse_file_is_skipped_on_scan_and_delete(self):
        path = self.write(self.pic, '2026-01/Ori/first')
        files = self.scan().files
        real_lstat = os.lstat
        real_entry_stat = self.media._entry_stat

        def lstat(filename, *args, **kwargs):
            result = real_lstat(filename, *args, **kwargs)
            if os.path.normcase(str(filename)) == os.path.normcase(path):
                return SimpleNamespace(st_mode=result.st_mode, st_file_attributes=0x400)
            return result

        def entry_stat(entry, device):
            result = real_entry_stat(entry, device)
            if os.path.normcase(entry.path) == os.path.normcase(path):
                return result._replace(st_file_attributes=0x400)
            return result

        with patch('lib.media_scan._entry_stat', side_effect=entry_stat), \
                patch('lib.media_scan.os.lstat', side_effect=lstat):
            self.assertEqual(self.scan().files, [])
            result = self.media.delete_media_files(files)
        self.assertEqual(result.failed, [path])
        self.assertTrue(os.path.exists(path))


if __name__ == '__main__':
    unittest.main()
