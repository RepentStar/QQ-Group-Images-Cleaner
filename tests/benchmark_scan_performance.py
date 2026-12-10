"""Read-only benchmark for QQ media directory scanning."""

import argparse
import builtins
import gc
import json
import os
import statistics
import sys
import time
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lib.media_scan import scan_targets
from lib.media_types import ScanTarget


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
    real_scandir = os.scandir
    real_open = builtins.open
    from lib import media_scan
    real_entries = media_scan._entries

    def counted_lstat(path, *args, **kwargs):
        counts['lstat'] += 1
        return real_lstat(path, *args, **kwargs)

    def counted_scandir(path, *args, **kwargs):
        counts['scandir'] += 1
        return real_scandir(path, *args, **kwargs)

    def counted_open(path, *args, **kwargs):
        counts['header_open'] += 1
        return real_open(path, *args, **kwargs)

    def counted_entries(path, errors, expected_identity=None):
        counts['directory_enumerations'] += 1
        return real_entries(path, errors, expected_identity)

    elapsed = []
    results = []
    gc_was_enabled = gc.isenabled()
    gc.disable()
    try:
        for _ in range(repeats):
            started = time.perf_counter()
            result = scan_targets([target])
            elapsed.append(time.perf_counter() - started)
            results.append(result)

        os.lstat = counted_lstat
        os.scandir = counted_scandir
        builtins.open = counted_open
        media_scan._entries = counted_entries
        measured = scan_targets([target])
    finally:
        os.lstat = real_lstat
        os.scandir = real_scandir
        builtins.open = real_open
        media_scan._entries = real_entries
        if gc_was_enabled:
            gc.enable()
    if len(measured.files) != len(results[-1].files):
        raise RuntimeError('counted scan result differs from timed scan')

    file_counts = {len(result.files) for result in results}
    if len(file_counts) != 1:
        raise RuntimeError('scan result count changed between benchmark runs')
    return {
        'path': target.root,
        'category': target.category,
        'repeats': repeats,
        'seconds': [round(value, 3) for value in elapsed],
        'median_seconds': round(statistics.median(elapsed), 3),
        'files': file_counts.pop(),
        'lstat_per_run': counts['lstat'],
        'scandir_per_run': counts['scandir'],
        'directory_enumerations_per_run': counts['directory_enumerations'],
        'header_open_per_run': counts['header_open'],
        'errors_per_run': [len(result.errors) for result in results],
        'skipped_per_run': [result.skipped_counts for result in results],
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
