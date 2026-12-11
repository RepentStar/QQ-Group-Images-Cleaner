"""Keep benchmark counters meaningful across portable and native readers."""

import importlib.util
import os
from pathlib import Path
import tempfile
import unittest


class ScanBenchmarkTests(unittest.TestCase):
    def test_benchmark_reports_entry_metadata_and_native_queries(self):
        spec = importlib.util.spec_from_file_location(
            'scan_benchmark', str(Path(__file__).with_name('benchmark_scan_performance.py')))
        benchmark = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(benchmark)
        with tempfile.TemporaryDirectory() as root:
            pic = Path(root) / '123' / 'nt_qq' / 'nt_data' / 'Pic'
            directory = pic / '2026-01' / 'Ori'
            directory.mkdir(parents=True)
            (directory / 'image').write_bytes(b'\xff\xd8\xff' + b'x' * 20)
            measured = benchmark.benchmark(benchmark._target(str(pic), None), 1)
        self.assertEqual(measured['files'], 1)
        self.assertEqual(measured['entry_stat_requests_per_run'], 3)
        self.assertEqual(measured['directory_enumerations_per_run'], 3)
        self.assertEqual(measured['errors_per_run'], [0])
        if os.name == 'nt':
            self.assertEqual(measured['native_header_reads_per_run'], 1)
            self.assertGreater(measured['win32_query_per_run'], 0)
        else:
            self.assertEqual(measured['header_open_per_run'], 1)


if __name__ == '__main__':
    unittest.main()
