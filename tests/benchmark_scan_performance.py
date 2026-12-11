"""Read-only benchmark for QQ media directory scanning."""

import argparse
import builtins
import ctypes
import gc
import json
import os
import statistics
import sys
import time
from collections import Counter
from contextlib import ExitStack
from unittest.mock import patch

sys.path.insert(0, os.environ.get('QQ_SCAN_SOURCE') or
                os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lib.media_scan import scan_targets
from lib.media_types import ScanTarget


def _peak_working_set():
    if os.name == 'nt':
        class _MemoryCounters(ctypes.Structure):
            _fields_ = [('cb', ctypes.c_ulong), ('page_fault_count', ctypes.c_ulong),
                        ('peak_working_set_size', ctypes.c_size_t),
                        ('working_set_size', ctypes.c_size_t),
                        ('quota_peak_paged_pool_usage', ctypes.c_size_t),
                        ('quota_paged_pool_usage', ctypes.c_size_t),
                        ('quota_peak_non_paged_pool_usage', ctypes.c_size_t),
                        ('quota_non_paged_pool_usage', ctypes.c_size_t),
                        ('pagefile_usage', ctypes.c_size_t),
                        ('peak_pagefile_usage', ctypes.c_size_t)]

        counters = _MemoryCounters()
        counters.cb = ctypes.sizeof(counters)
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        psapi = ctypes.WinDLL('psapi', use_last_error=True)
        current = kernel.GetCurrentProcess
        current.restype = ctypes.c_void_p
        get_memory = psapi.GetProcessMemoryInfo
        get_memory.argtypes = (ctypes.c_void_p, ctypes.POINTER(_MemoryCounters), ctypes.c_ulong)
        get_memory.restype = ctypes.c_int
        if get_memory(current(), ctypes.byref(counters), counters.cb):
            return counters.peak_working_set_size
        return None
    try:
        import resource
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return peak if sys.platform == 'darwin' else peak * 1024
    except ImportError:
        return None


def _target(path, category):
    path = os.path.abspath(os.path.normpath(path))
    name = os.path.basename(path).lower()
    if category is None:
        if name == 'group2':
            category = 'legacy_image'
        elif name == 'pic':
            category = 'image'
        elif name == 'video':
            category = 'video'
        else:
            raise ValueError('infer category only from Group2, Pic or Video; pass --category')

    if category == 'legacy_image':
        layout = 'legacy'
        category_root = path if name == 'group2' else None
        if category_root is None:
            for parent in (path,) + tuple(_parents(path)):
                if os.path.basename(parent).lower() == 'group2':
                    category_root = parent
                    break
    else:
        layout = 'ntqq'
        category_root = path if name == {'image': 'pic', 'video': 'video'}[category] else None
        if category_root is None:
            expected = {'image': 'pic', 'video': 'video'}[category]
            for parent in (path,) + tuple(_parents(path)):
                if os.path.basename(parent).lower() == expected:
                    category_root = parent
                    break
    if category_root is None:
        raise ValueError('could not find the category root above the scan path')
    return ScanTarget(path, category, layout, category_root)


def _parents(path):
    current = os.path.dirname(path)
    while current != path:
        yield current
        path, current = current, os.path.dirname(current)


def benchmark(target, repeats):
    counts = Counter()
    real_lstat = os.lstat
    real_fstat = os.fstat
    real_scandir = os.scandir
    real_open = builtins.open
    from lib import media_scan
    real_entries = media_scan._entries
    real_entry_stat = media_scan._entry_stat

    def counted_lstat(path, *args, **kwargs):
        counts['lstat'] += 1
        return real_lstat(path, *args, **kwargs)

    def counted_scandir(path, *args, **kwargs):
        counts['scandir'] += 1
        return real_scandir(path, *args, **kwargs)

    def counted_fstat(*args, **kwargs):
        counts['fstat'] += 1
        return real_fstat(*args, **kwargs)

    def counted_open(path, *args, **kwargs):
        counts['header_open'] += 1
        return real_open(path, *args, **kwargs)

    def counted_entries(path, errors, expected_identity=None):
        counts['directory_enumerations'] += 1
        return real_entries(path, errors, expected_identity)

    def counted_entry_stat(entry, device):
        counts['entry_stat_requests'] += 1
        return real_entry_stat(entry, device)

    elapsed = []
    cpu_elapsed = []
    results = []
    last_result = None
    gc_was_enabled = gc.isenabled()
    gc.disable()
    try:
        for _ in range(repeats):
            started = time.perf_counter()
            cpu_started = time.process_time()
            result = scan_targets([target])
            elapsed.append(time.perf_counter() - started)
            cpu_elapsed.append(time.process_time() - cpu_started)
            results.append((len(result.files), len(result.errors), result.skipped_counts))
            last_result = result

        os.lstat = counted_lstat
        os.fstat = counted_fstat
        os.scandir = counted_scandir
        builtins.open = counted_open
        media_scan._entries = counted_entries
        media_scan._entry_stat = counted_entry_stat
        with ExitStack() as stack:
            if os.name == 'nt':
                from lib import windows_scan
                for name, label in (('_create', 'win32_open'),
                                    ('_read_file', 'win32_read'),
                                    ('_get_info', 'win32_handle_info'),
                                    ('_query', 'win32_query')):
                    original = getattr(windows_scan, name, None)
                    if original is not None:
                        def counted(*args, _original=original, _label=label):
                            counts[_label] += 1
                            return _original(*args)
                        stack.enter_context(patch.object(windows_scan, name, counted))
            measured = scan_targets([target])
    finally:
        os.lstat = real_lstat
        os.fstat = real_fstat
        os.scandir = real_scandir
        builtins.open = real_open
        media_scan._entries = real_entries
        media_scan._entry_stat = real_entry_stat
        if gc_was_enabled:
            gc.enable()
    if len(measured.files) != len(last_result.files):
        raise RuntimeError('counted scan result differs from timed scan')

    file_counts = {result[0] for result in results}
    if len(file_counts) != 1:
        raise RuntimeError('scan result count changed between benchmark runs')
    return {
        'path': target.root,
        'category': target.category,
        'repeats': repeats,
        'seconds': [round(value, 3) for value in elapsed],
        'cpu_seconds': [round(value, 3) for value in cpu_elapsed],
        'median_seconds': round(statistics.median(elapsed), 3),
        'files': file_counts.pop(),
        'lstat_per_run': counts['lstat'],
        'fstat_per_run': counts['fstat'],
        'scandir_per_run': counts['scandir'],
        'directory_enumerations_per_run': counts['directory_enumerations'],
        'entry_stat_requests_per_run': counts['entry_stat_requests'],
        'header_open_per_run': counts['header_open'],
        'native_header_reads_per_run': counts['win32_read'],
        'win32_open_per_run': counts['win32_open'],
        'win32_handle_info_per_run': counts['win32_handle_info'],
        'win32_query_per_run': counts['win32_query'],
        'peak_working_set_bytes': _peak_working_set(),
        'errors_per_run': [result[1] for result in results],
        'skipped_per_run': [result[2] for result in results],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('path', help='Group2, Pic, Video, or a supported subdirectory')
    parser.add_argument('--category', choices=('legacy_image', 'image', 'video'))
    parser.add_argument('--repeat', type=int, default=3)
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error('--repeat must be at least 1')
    try:
        target = _target(args.path, args.category)
        print(json.dumps(benchmark(target, args.repeat), ensure_ascii=False, indent=2))
    except (OSError, ValueError, RuntimeError) as error:
        parser.error(str(error))


if __name__ == '__main__':
    main()
