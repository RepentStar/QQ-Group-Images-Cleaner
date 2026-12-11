import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from lib import media_scan
from lib.media_types import ScanResult, ScanTarget
from tests import benchmark_scan_performance as benchmark


JPEG = b'\xff\xd8\xff' + b'x' * 64
MP4 = b'\x00\x00\x00\x18ftypisom' + b'x' * 64


class ScanBenchmarkTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = os.path.join(self.temp.name, '123', 'nt_qq', 'nt_data', 'Video')
        self.target = ScanTarget(self.root, 'video', 'ntqq', self.root)
        token = '0123456789abcdef0123456789abcdef'
        self.write('2026-03', 'Ori', token + '.mp4', MP4)
        self.write('2026-03', 'Thumb', token + '_0.jpg', JPEG)
        self.write('2026-03', 'Ori', 'unknown.mp4', b'unknown payload')

    def write(self, month, role, name, payload):
        folder = os.path.join(self.root, month, role)
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, name), 'wb') as stream:
            stream.write(payload)

    def test_cache_cold_and_warm_are_separate_and_preserve_complete_result(self):
        with patch.object(media_scan, '_cache_eligible', return_value=True):
            result = benchmark.benchmark(self.target, 1)

        self.assertIn('cache_cold', result)
        self.assertIn('cache_warm', result)
        self.assertEqual(result['cache_cold']['counters']['header_reads_per_run'], 3)
        self.assertEqual(result['cache_warm']['counters']['header_reads_per_run'], 0)
        self.assertEqual(result['cache_cold']['counters']['cache_stats']['misses'], 3)
        self.assertEqual(result['cache_warm']['counters']['cache_stats']['hits'], 3)
        self.assertEqual(result['result_sha256'], result['cache_cold']['result_sha256'])
        self.assertEqual(result['result_sha256'], result['cache_warm']['result_sha256'])
        self.assertEqual(result['result_summary']['files'], 2)
        self.assertEqual(result['result_summary']['preview_pairs'], 1)
        self.assertEqual(result['result_summary']['skipped']['unknown_type'], 1)

    def test_counter_scans_are_separate_from_timed_scans(self):
        with patch.object(media_scan, '_cache_eligible', return_value=True):
            result = benchmark.benchmark(self.target, 2)

        self.assertEqual(result['seconds'].__len__(), 2)
        self.assertEqual(result['cache_cold']['seconds'].__len__(), 2)
        self.assertEqual(result['cache_warm']['seconds'].__len__(), 2)
        self.assertEqual(result['counter_scans_per_mode'], 1)
        self.assertTrue(result['timing_uninstrumented'])

    def test_capacity_thrash_and_small_change_are_explicitly_measured(self):
        with patch.object(media_scan, '_cache_eligible', return_value=True):
            result = benchmark.benchmark(self.target, 1, include_scenarios=True)

        self.assertIn('capacity_thrash', result)
        self.assertIn('small_change', result)
        self.assertEqual(result['capacity_thrash']['cache_capacity'], 2)
        self.assertEqual(result['capacity_thrash']['counters']['cache_stats']['entries'], 2)
        self.assertEqual(result['capacity_thrash']['timing']['result_sha256'],
                         result['result_sha256'])
        self.assertEqual(result['capacity_thrash']['counters']['result_sha256'],
                         result['capacity_thrash']['timing']['result_sha256'])
        self.assertEqual(result['small_change']['changed_files'], 1)
        self.assertGreater(result['small_change']['counters']['cache_stats']['hits'], 0)
        self.assertEqual(result['small_change']['counters']['cache_stats']['misses'], 1)
        self.assertTrue(result['small_change']['fixture_isolated'])
        self.assertTrue(result['small_change']['counter_result_matches_uncached'])
        self.assertEqual(result['small_change']['timing']['result_sha256'],
                         result['small_change']['uncached_comparison']['result_sha256'])
        self.assertFalse(os.path.exists(os.path.join(
            self.root, '2026-12', 'Ori', 'benchmark-small-change.mp4')))

    def test_capacity_counter_digest_mismatch_is_rejected(self):
        real_count = benchmark._count_run

        def wrong_capacity_digest(target, mode, capacity=None, **kwargs):
            result = real_count(target, mode, capacity, **kwargs)
            if capacity == 2:
                result['result_sha256'] = 'mismatched-capacity-counter'
            return result

        with patch.object(media_scan, '_cache_eligible', return_value=True), \
                patch.object(benchmark, '_count_run', wrong_capacity_digest):
            with self.assertRaisesRegex(RuntimeError, 'capacity-thrash counter'):
                benchmark.benchmark(self.target, 1, include_scenarios=True)

    def test_capacity_counter_digest_matches_timed_result(self):
        with patch.object(media_scan, '_cache_eligible', return_value=True):
            result = benchmark._scenario_runs(self.target, 1)
        capacity = result['capacity_thrash']
        self.assertEqual(capacity['counters']['result_sha256'],
                         capacity['timing']['result_sha256'])

    def test_result_digest_includes_ancestors_errors_and_preview_summary(self):
        original = media_scan.scan_targets([self.target])
        digest = benchmark._result_digest(original)
        original.files[0].stat_identity.ancestors += (('extra', (1, 2)),)
        self.assertNotEqual(digest, benchmark._result_digest(original))

    def test_baseline_scanner_without_cache_argument_remains_supported(self):
        def baseline_scan(targets):
            return ScanResult([], {}, [])

        with patch.object(benchmark, 'scan_targets', baseline_scan):
            result = benchmark.benchmark(self.target, 1)

        self.assertFalse(result['cache_cold']['cache_supported'])
        self.assertFalse(result['cache_warm']['cache_supported'])
        self.assertEqual(result['files'], 0)
        self.assertIsNone(result['cache_warm']['counters']['cache_stats'])

    def test_baseline_counters_are_real_even_without_cache_interface(self):
        def baseline_scan(targets):
            return media_scan.scan_targets(targets)

        with patch.object(benchmark, 'scan_targets', baseline_scan), \
                patch.object(benchmark, 'MediaKindCache', None):
            result = benchmark.benchmark(self.target, 1)
        self.assertEqual(result['native_header_reads_per_run'] if os.name == 'nt'
                         else result['header_open_per_run'], 3)

    def test_uncached_counter_pass_never_touches_cache(self):
        real_scan = media_scan.scan_targets
        caches = []

        def observe(targets, progress=None, cache=None):
            caches.append(cache)
            return real_scan(targets, progress, cache)

        with patch.object(benchmark, 'scan_targets', observe):
            counted = benchmark._count_run(self.target, 'uncached')
        self.assertEqual(caches, [None])
        self.assertIsNone(counted['cache_stats'])

    def test_instrumented_result_mismatch_is_rejected(self):
        real_count = benchmark._count_run

        def wrong_digest(*args, **kwargs):
            value = real_count(*args, **kwargs)
            value['result_sha256'] = 'mismatched'
            return value

        with patch.object(benchmark, '_count_run', wrong_digest):
            with self.assertRaisesRegex(RuntimeError, 'count'):
                benchmark.benchmark(self.target, 1)

    def test_digest_detects_error_and_preview_changes(self):
        result = media_scan.scan_targets([self.target])
        digest = benchmark._result_digest(result)
        result.errors.append('new error')
        self.assertNotEqual(digest, benchmark._result_digest(result))
        result.errors.clear()
        original = next(item for item in result.files if item.role == 'original')
        result.files[result.files.index(original)] = original._replace(preview_path=None)
        self.assertNotEqual(digest, benchmark._result_digest(result))

    def test_preview_summary_excludes_image_self_preview_paths(self):
        root = os.path.join(self.temp.name, 'Image', 'Group2')
        folder = os.path.join(root, 'ab', 'images')
        os.makedirs(folder, exist_ok=True)
        image = os.path.join(folder, 'image')
        with open(image, 'wb') as stream:
            stream.write(JPEG)
        target = ScanTarget(root, 'legacy_image', 'legacy', root)
        result = media_scan.scan_targets([target])
        self.assertEqual(len(result.files), 1)
        self.assertEqual(result.files[0].preview_path, image)
        self.assertEqual(benchmark._result_summary(result)['preview_pairs'], 0)

    def test_small_change_refuses_to_overwrite_existing_hardlinked_fixture(self):
        self.write('2026-12', 'Ori', 'benchmark-small-change.mp4', b'protected source')
        path = os.path.join(self.root, '2026-12', 'Ori', 'benchmark-small-change.mp4')
        with self.assertRaises(FileExistsError):
            benchmark._scenario_runs(self.target, 1)
        with open(path, 'rb') as stream:
            self.assertEqual(stream.read(), b'protected source')

    def test_peak_working_set_keeps_posix_resource_fallback(self):
        fake_resource = types.SimpleNamespace(
            RUSAGE_SELF=0,
            getrusage=lambda _who: types.SimpleNamespace(ru_maxrss=4096))
        with patch.object(benchmark.os, 'name', 'posix'), \
                patch.object(benchmark.sys, 'platform', 'linux'), \
                patch.dict(sys.modules, {'resource': fake_resource}):
            self.assertEqual(benchmark._peak_working_set(), 4096 * 1024)

    def test_warm_memory_pass_reports_cache_fill_and_retained_scan_deltas(self):
        with patch.object(benchmark, '_scan'), \
                patch.object(benchmark, '_working_set', side_effect=(100, 150, 155)):
            memory = benchmark._memory_run(self.target, 'warm')
        self.assertEqual(memory['working_set_before_bytes'], 100)
        self.assertEqual(memory['working_set_after_fill_bytes'], 150)
        self.assertEqual(memory['working_set_after_warm_bytes'], 155)
        self.assertEqual(memory['cache_fill_working_set_delta_bytes'], 50)
        self.assertEqual(memory['warm_scan_working_set_delta_bytes'], 5)

    def test_legacy_benchmark_fields_keep_native_call_counts(self):
        with tempfile.TemporaryDirectory() as root:
            pic = Path(root) / '123' / 'nt_qq' / 'nt_data' / 'Pic'
            directory = pic / '2026-01' / 'Ori'
            directory.mkdir(parents=True)
            (directory / 'image').write_bytes(JPEG)
            with patch.object(media_scan, '_cache_eligible', return_value=True):
                measured = benchmark.benchmark(ScanTarget(str(pic), 'image', 'ntqq', str(pic)), 1)
        self.assertEqual(measured['files'], 1)
        self.assertEqual(measured['entry_stat_requests_per_run'], 3)
        self.assertEqual(measured['directory_enumerations_per_run'], 3)
        self.assertEqual(measured['errors_per_run'], [0])
        self.assertEqual(measured['native_header_reads_per_run'] if os.name == 'nt'
                         else measured['header_open_per_run'], 1)


if __name__ == '__main__':
    unittest.main()
