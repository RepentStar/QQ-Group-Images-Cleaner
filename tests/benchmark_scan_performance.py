"""Benchmark QQ scans without changing supplied targets (scenarios use disposable clones)."""

import argparse
import builtins
import ctypes
import gc
import hashlib
import inspect
import json
import os
import shutil
import statistics
import sys
import tempfile
import time
from collections import Counter
from contextlib import ExitStack
from unittest.mock import patch

sys.path.insert(0, os.environ.get('QQ_SCAN_SOURCE') or
                os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lib.media_scan import scan_targets
from lib.media_types import ScanTarget
try:
    from lib.media_cache import MediaKindCache
except ImportError:
    MediaKindCache = None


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
    try:
        import resource
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return peak if sys.platform == 'darwin' else peak * 1024
    except ImportError:
        return None


def _working_set():
    if os.name != 'nt':
        return None
    try:
        class _Counters(ctypes.Structure):
            _fields_ = [('cb', ctypes.c_ulong), ('page_fault_count', ctypes.c_ulong),
                        ('peak_working_set_size', ctypes.c_size_t),
                        ('working_set_size', ctypes.c_size_t),
                        ('quota_peak_paged_pool_usage', ctypes.c_size_t),
                        ('quota_paged_pool_usage', ctypes.c_size_t),
                        ('quota_peak_non_paged_pool_usage', ctypes.c_size_t),
                        ('quota_non_paged_pool_usage', ctypes.c_size_t),
                        ('pagefile_usage', ctypes.c_size_t),
                        ('peak_pagefile_usage', ctypes.c_size_t)]
        counters = _Counters()
        counters.cb = ctypes.sizeof(counters)
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        psapi = ctypes.WinDLL('psapi', use_last_error=True)
        current = kernel.GetCurrentProcess
        current.restype = ctypes.c_void_p
        get_memory = psapi.GetProcessMemoryInfo
        get_memory.argtypes = (ctypes.c_void_p, ctypes.POINTER(_Counters), ctypes.c_ulong)
        get_memory.restype = ctypes.c_int
        if get_memory(current(), ctypes.byref(counters), counters.cb):
            return counters.working_set_size
    except (AttributeError, OSError):
        pass
    return None


def _result_summary(result):
    return {
        'skipped': dict(sorted(result.skipped_counts.items())),
        'errors': list(result.errors),
        'files': len(result.files),
        'preview_pairs': sum(1 for item in result.files
                             if item.role == 'original' and item.preview_path
                             and item.preview_path != item.path),
    }


def _result_digest(result):
    records = sorted((tuple(item), getattr(item.stat_identity, 'ancestors', None))
                     for item in result.files)
    full_result = {'records': records,
                   'skipped': dict(sorted(result.skipped_counts.items())),
                   'errors': list(result.errors)}
    canonical = json.dumps(full_result, ensure_ascii=False,
                           sort_keys=True, separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(canonical).hexdigest()


def _supports_cache():
    try:
        return 'cache' in inspect.signature(scan_targets).parameters
    except (TypeError, ValueError):
        return False


def _scan(target, cache=None):
    if _supports_cache():
        return scan_targets([target], cache=cache)
    return scan_targets([target])


def _run_times(target, repeats, mode, capacity=None, after_warm=None):
    times, cpu_times, results = [], [], []
    supports_cache = _supports_cache() and MediaKindCache is not None
    factory = lambda: MediaKindCache(max_entries=capacity or 100000)
    retained = factory() if mode == 'warm' and supports_cache else None
    if retained is not None:
        _scan(target, retained)
        if after_warm:
            after_warm()
    for _ in range(repeats):
        cache = (factory() if mode == 'cold' and supports_cache else retained)
        if mode == 'uncached':
            cache = None
        started, cpu_started = time.perf_counter(), time.process_time()
        result = _scan(target, cache)
        times.append(time.perf_counter() - started)
        cpu_times.append(time.process_time() - cpu_started)
        results.append(result)
    hashes = {_result_digest(result) for result in results}
    if len(hashes) != 1:
        raise RuntimeError('scan result changed during {} timing'.format(mode))
    return {'seconds': [round(value, 6) for value in times],
            'cpu_seconds': [round(value, 6) for value in cpu_times],
            'median_seconds': round(statistics.median(times), 6),
            'result_sha256': hashes.pop(), 'result_summary': _result_summary(results[-1]),
            'cache_supported': supports_cache}


def _count_run(target, mode, capacity=None, after_warm=None):
    from lib import media_scan
    supports_cache = MediaKindCache is not None and _supports_cache()
    cache = (MediaKindCache(max_entries=capacity or 100000)
             if supports_cache and mode != 'uncached' else None)
    if mode == 'warm' and cache is not None:
        _scan(target, cache)
        if after_warm:
            after_warm()
    before = cache.snapshot_stats() if cache is not None else None
    counts = Counter()
    stages = Counter()
    real_read = media_scan._read_kind_snapshot
    real_entries = media_scan._entries
    real_pair = media_scan._pair_previews
    real_open, real_lstat = builtins.open, os.lstat
    real_fstat, real_scandir = os.fstat, os.scandir
    real_entry_stat = media_scan._entry_stat

    def timed(label, function):
        def wrapped(*args, **kwargs):
            started = time.perf_counter()
            try:
                return function(*args, **kwargs)
            finally:
                stages[label] += time.perf_counter() - started
        return wrapped

    def counted_read(*args, **kwargs):
        counts['header_reads'] += 1
        return timed('header_read', real_read)(*args, **kwargs)

    def counted_open(*args, **kwargs):
        counts['header_open'] += 1
        return real_open(*args, **kwargs)

    def counted_lstat(*args, **kwargs):
        counts['lstat'] += 1
        return real_lstat(*args, **kwargs)

    def counted_fstat(*args, **kwargs):
        counts['fstat'] += 1
        return real_fstat(*args, **kwargs)

    def counted_scandir(*args, **kwargs):
        counts['scandir'] += 1
        return real_scandir(*args, **kwargs)

    def counted_entries(*args, **kwargs):
        counts['directory_enumerations'] += 1
        return timed('enumeration', real_entries)(*args, **kwargs)

    def counted_entry_stat(*args, **kwargs):
        counts['entry_stat_requests'] += 1
        return real_entry_stat(*args, **kwargs)

    gc.collect()
    gc_was_enabled = gc.isenabled()
    gc.disable()
    try:
        with ExitStack() as stack:
            stack.enter_context(patch.object(media_scan, '_read_kind_snapshot', counted_read))
            stack.enter_context(patch.object(media_scan, '_entries', counted_entries))
            stack.enter_context(patch.object(media_scan, '_entry_stat', counted_entry_stat))
            stack.enter_context(patch.object(media_scan, '_pair_previews',
                                             timed('preview_pairing', real_pair)))
            stack.enter_context(patch.object(builtins, 'open', counted_open))
            stack.enter_context(patch.object(os, 'lstat', counted_lstat))
            stack.enter_context(patch.object(os, 'fstat', counted_fstat))
            stack.enter_context(patch.object(os, 'scandir', counted_scandir))
            if os.name == 'nt':
                from lib import windows_scan
                for name, label in (('_create', 'win32_open'), ('_read_file', 'win32_read'),
                                    ('_get_info', 'win32_handle_info'), ('_query', 'win32_query')):
                    original = getattr(windows_scan, name, None)
                    if original:
                        def wrapped(*args, _fn=original, _label=label, **kwargs):
                            counts[_label] += 1
                            return _fn(*args, **kwargs)
                        stack.enter_context(patch.object(windows_scan, name, wrapped))
            result = _scan(target, cache)
    finally:
        if gc_was_enabled:
            gc.enable()
    after = cache.snapshot_stats() if cache is not None else None
    counts['native_header_reads'] = counts['win32_read']
    return {'header_reads_per_run': counts['header_reads'],
            'header_open_per_run': counts['header_open'],
            'native_header_reads_per_run': counts['native_header_reads'],
            'lstat_per_run': counts['lstat'], 'fstat_per_run': counts['fstat'],
            'scandir_per_run': counts['scandir'],
            'directory_enumerations_per_run': counts['directory_enumerations'],
            'entry_stat_requests_per_run': counts['entry_stat_requests'],
            'win32_open_per_run': counts['win32_open'],
            'win32_handle_info_per_run': counts['win32_handle_info'],
            'win32_query_per_run': counts['win32_query'],
            'cache_stats': ({key: after[key] - before[key] if key != 'entries' else after[key]
                             for key in after} if after is not None else None),
            'stage_seconds_instrumented': {key: round(value, 6)
                                           for key, value in stages.items()},
            'result_sha256': _result_digest(result),
            'result_summary': _result_summary(result)}


def _memory_run(target, mode, capacity=None, after_warm=None):
    if MediaKindCache is None or not _supports_cache():
        return None
    cache = (MediaKindCache(max_entries=capacity or 100000)
             if mode != 'uncached' else None)
    gc.collect()
    before = _working_set()
    if mode == 'warm':
        _scan(target, cache)
        after_fill = _working_set()
        if after_warm:
            after_warm()
        _scan(target, cache)
        after = _working_set()
    else:
        _scan(target, cache)
        after_fill = _working_set()
        after = after_fill
    return {'working_set_before_bytes': before,
            'working_set_after_fill_bytes': after_fill,
            'working_set_after_warm_bytes': after,
            'cache_fill_working_set_delta_bytes': (
                after_fill - before if after_fill is not None and before is not None else None),
            'warm_scan_working_set_delta_bytes': (
                after - after_fill if after is not None and after_fill is not None else None),
            'working_set_after_bytes': after,
            'working_set_delta_bytes': (after - before if after is not None and before is not None else None),
            'peak_working_set_bytes': _peak_working_set(),
            'cache_stats_after_scan': cache.snapshot_stats() if cache is not None else None}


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


def benchmark(target, repeats, include_scenarios=False):
    modes = {}
    for mode in ('uncached', 'cold', 'warm'):
        modes[mode] = _run_times(target, repeats, mode)
    for mode in ('uncached', 'cold', 'warm'):
        modes[mode]['counters'] = _count_run(target, mode)
        modes[mode]['memory'] = _memory_run(target, mode)
        if (modes[mode]['counters'] is not None
                and modes[mode]['counters']['result_sha256'] != modes[mode]['result_sha256']):
            raise RuntimeError('{} counter scan result differs from timed scan'.format(mode))

    hashes = {item['result_sha256'] for item in modes.values()}
    if len(hashes) != 1:
        raise RuntimeError('uncached, cold and warm scan results differ')
    scenarios = _scenario_runs(target, repeats) if include_scenarios else {}
    if scenarios.get('cache_scenarios_supported'):
        baseline_hash = modes['uncached']['result_sha256']
        capacity_hash = scenarios['capacity_thrash']['timing']['result_sha256']
        if baseline_hash != capacity_hash:
            raise RuntimeError('capacity-thrash result differs from uncached scan')
        small = scenarios['small_change']
        if small['timing']['result_sha256'] != small['uncached_comparison']['result_sha256']:
            raise RuntimeError('small-change result differs across cache modes')
    # Legacy top-level fields intentionally continue to describe uncached scanning.
    uncached = modes['uncached']
    counters = uncached['counters'] or {}
    memory = uncached['memory'] or {}
    summary = uncached['result_summary']
    errors_per_run = [len(summary['errors'])] * repeats
    skipped_per_run = [summary['skipped']] * repeats
    return {
        'path': target.root, 'category': target.category, 'repeats': repeats,
        'seconds': uncached['seconds'], 'cpu_seconds': uncached['cpu_seconds'],
        'median_seconds': uncached['median_seconds'], 'files': summary['files'],
        'lstat_per_run': counters.get('lstat_per_run', 0),
        'fstat_per_run': counters.get('fstat_per_run', 0),
        'scandir_per_run': counters.get('scandir_per_run', 0),
        'directory_enumerations_per_run': counters.get('directory_enumerations_per_run', 0),
        'entry_stat_requests_per_run': counters.get('entry_stat_requests_per_run', 0),
        'header_open_per_run': counters.get('header_open_per_run', 0),
        'native_header_reads_per_run': counters.get('native_header_reads_per_run', 0),
        'win32_open_per_run': counters.get('win32_open_per_run', 0),
        'win32_handle_info_per_run': counters.get('win32_handle_info_per_run', 0),
        'win32_query_per_run': counters.get('win32_query_per_run', 0),
        'peak_working_set_bytes': memory.get('peak_working_set_bytes') or _peak_working_set(),
        'errors_per_run': errors_per_run, 'skipped_per_run': skipped_per_run,
        'result_summary': summary, 'result_sha256': uncached['result_sha256'],
        'timing_uninstrumented': True, 'counter_scans_per_mode': 1,
        'cache_cold': modes['cold'], 'cache_warm': modes['warm'],
        **scenarios,
    }


def _scenario_runs(target, repeats):
    if MediaKindCache is None or not _supports_cache():
        return {'cache_scenarios_supported': False}
    capacity = 2
    capacity_result = _run_times(target, repeats, 'warm', capacity)
    capacity_result['counters'] = _count_run(target, 'warm', capacity)
    if (capacity_result['counters'] is not None
            and capacity_result['counters']['result_sha256']
            != capacity_result['result_sha256']):
        raise RuntimeError('capacity-thrash counter result differs from timed scan')
    capacity_result['memory'] = _memory_run(target, 'warm', capacity)
    capacity_result['cache_capacity'] = capacity

    with tempfile.TemporaryDirectory(prefix='media-type-cache-small-change-') as temporary:
        def link_or_copy(source, destination):
            try:
                os.link(source, destination)
            except OSError:
                shutil.copy2(source, destination)

        def clone_target(label):
            clone_base = os.path.join(temporary, label)
            category_basename = os.path.basename(os.path.normpath(target.category_root))
            cloned_category = (os.path.join(clone_base, 'Image', 'Group2')
                               if target.layout == 'legacy' else
                               os.path.join(clone_base, '123', 'nt_qq', 'nt_data',
                                            category_basename))
            os.makedirs(os.path.dirname(cloned_category), exist_ok=True)
            shutil.copytree(target.category_root, cloned_category, copy_function=link_or_copy)
            relative_root = os.path.relpath(target.root, target.category_root)
            cloned_root = (cloned_category if relative_root == '.' else
                           os.path.join(cloned_category, relative_root))
            return ScanTarget(cloned_root, target.category, target.layout, cloned_category)

        def change_callback(cloned_target):
            extension = '.mp4' if target.category == 'video' else ''
            role_dir = os.path.join(cloned_target.root, '2026-12', 'Ori')
            os.makedirs(role_dir, exist_ok=True)
            changed_path = os.path.join(role_dir, 'benchmark-small-change' + extension)

            def add_change():
                with builtins.open(changed_path, 'xb') as stream:
                    stream.write(b'\x00\x00\x00\x18ftypisom' + b'x' * 64
                                 if target.category == 'video' else b'\xff\xd8\xff' + b'x' * 64)
            return add_change

        timing_target = clone_target('timing')
        small_timing = _run_times(timing_target, repeats, 'warm',
                                  after_warm=change_callback(timing_target))
        small_uncached = _run_times(timing_target, repeats, 'uncached')

        counter_target = clone_target('counts')
        small_counters = _count_run(counter_target, 'warm',
                                    after_warm=change_callback(counter_target))
        small_uncached_counter = _scan(counter_target)
        if small_counters['result_sha256'] != _result_digest(small_uncached_counter):
            raise RuntimeError('small-change counter result differs from uncached scan')

        memory_target = clone_target('memory')
        small_memory = _memory_run(memory_target, 'warm',
                                   after_warm=change_callback(memory_target))
    return {
        'cache_scenarios_supported': True,
        'capacity_thrash': {'cache_capacity': capacity, 'timing': capacity_result,
                            'counters': capacity_result['counters'],
                            'memory': capacity_result['memory']},
        'small_change': {'changed_files': 1, 'fixture_isolated': True, 'timing': small_timing,
                         'counters': small_counters, 'memory': small_memory,
                         'counter_result_matches_uncached': True,
                         'uncached_comparison': small_uncached},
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
