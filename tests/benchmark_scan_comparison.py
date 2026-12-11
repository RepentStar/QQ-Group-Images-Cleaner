"""Synthetic scan A/B benchmark; subprocess isolation and complete result checks.

The fixture builder creates/reuses synthetic data. The performance benchmark leaves
supplied targets untouched; its one-file-change scenario uses temporary clones.

Example (use the project's Python environment):
  python tests/benchmark_scan_comparison.py --baseline C:/path/to/baseline \
    --data C:/temp/qq-scan-benchmark --output docs/benchmarks/scan-comparison.json
"""

import argparse
import cProfile
import json
import os
from pathlib import Path
import platform
import pstats
import runpy
import statistics
import subprocess
import sys


def _fixtures(root, count):
    targets = []
    jpeg = b'\xff\xd8\xff' + b'x' * 8189
    mp4 = b'\x00\x00\x00\x18ftypisom\x00\x00\x00\x00isommp42' + b'x' * 8168
    for name in ('ntqq_pic', 'ntqq_video', 'legacy', 'excluded_heavy'):
        account = root / name / '123'
        legacy = name == 'legacy'
        category_root = (account / 'Image' / 'Group2' if legacy else
                         account / 'nt_qq' / 'nt_data' /
                         ('Video' if name == 'ntqq_video' else 'Pic'))
        for index in range(count):
            role = 'Ori' if index % 2 == 0 else 'Thumb'
            folder = (category_root / '{:02x}'.format(index % 64) / 'images'
                      if legacy else category_root /
                      '2026-{:02d}'.format((index // 2) % 12 + 1) / role)
            folder.mkdir(parents=True, exist_ok=True)
            token = '{:032x}'.format(index // 2)
            filename = token + ('_0' if role == 'Thumb' else '')
            payload = mp4 if name == 'ntqq_video' and role == 'Ori' else jpeg
            residue = index % 10
            if residue < (7 if name == 'excluded_heavy' else 1):
                filename += '.tmp'
            elif residue < (9 if name == 'excluded_heavy' else 2):
                payload = b''
            path = folder / filename
            # Reuse an existing fixture only when its content has the expected size.
            if not path.exists() or path.stat().st_size != len(payload):
                path.write_bytes(payload)
                os.utime(str(path), ns=(1773547200000000000, 1773547200000000000))
        targets.append((name, str(category_root)))
    return targets


def _worker(source, target, profile):
    os.environ['QQ_SCAN_SOURCE'] = source
    namespace = runpy.run_path(str(Path(__file__).with_name('benchmark_scan_performance.py')))
    scan_target = namespace['_target'](target, None)
    measurement = namespace['benchmark'](
        scan_target, 1, include_scenarios=namespace['MediaKindCache'] is not None)
    scanner = namespace['scan_targets']
    profiler = cProfile.Profile()
    if profile:
        profiler.enable()
    result = scanner([scan_target])
    if profile:
        profiler.disable()
        entries = []
        for (filename, line, name), (primitive, calls, own, cumulative, _) in pstats.Stats(profiler).stats.items():
            entries.append({'function': name, 'file': os.path.basename(filename),
                            'line': line, 'calls': calls, 'own_seconds': own,
                            'cumulative_seconds': cumulative})
        measurement['profile'] = sorted(entries, key=lambda item: item['cumulative_seconds'],
                                        reverse=True)[:35]
    measurement['worker_result_sha256'] = namespace['_result_digest'](result)
    if measurement['result_sha256'] != measurement['worker_result_sha256']:
        raise RuntimeError('benchmark timing and worker results differ')
    print(json.dumps(measurement, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline')
    parser.add_argument('--data')
    parser.add_argument('--output')
    parser.add_argument('--files', type=int, default=12000)
    parser.add_argument('--rounds', type=int, default=5)
    parser.add_argument('--worker', nargs=2, metavar=('SOURCE', 'TARGET'))
    parser.add_argument('--profile', action='store_true')
    args = parser.parse_args()
    if args.worker:
        _worker(args.worker[0], args.worker[1], args.profile)
        return
    if not all((args.baseline, args.data, args.output)):
        parser.error('--baseline, --data and --output are required')
    if args.files < 10 or args.files % 10 or args.rounds < 1:
        parser.error('--files must be a positive multiple of 10; --rounds must be positive')
    current = str(Path(__file__).resolve().parent.parent)
    targets = _fixtures(Path(args.data), args.files)
    report = {'environment': {'platform': platform.platform(), 'python': sys.version,
                                'data': str(Path(args.data).resolve()),
                                'files_per_dataset': args.files,
                                'rounds': args.rounds,
                                'baseline': args.baseline, 'optimized': current,
                                'baseline_revision': subprocess.check_output(
                                    ['git', '-C', args.baseline, 'rev-parse', 'HEAD'],
                                    encoding='utf-8').strip(),
                                'optimized_revision': subprocess.check_output(
                                    ['git', '-C', current, 'rev-parse', 'HEAD'],
                                    encoding='utf-8').strip(),
                                'command': [sys.executable, str(Path(__file__).resolve()),
                                            '--baseline', args.baseline, '--data', args.data,
                                            '--output', args.output, '--files', str(args.files),
                                            '--rounds', str(args.rounds)]},
              'datasets': {}, 'notes': [
                  'Legacy top-level fields describe uncached scanning.',
                  'Counter and stage-time passes are instrumented separately from timing.',
                  'A baseline without cache support is marked cache_supported=false.']}
    for name, path in targets:
        runs = {'baseline': [], 'optimized': []}
        for round_index in range(args.rounds):
            order = ('baseline', 'optimized') if round_index % 2 == 0 else ('optimized', 'baseline')
            for label in order:
                source = args.baseline if label == 'baseline' else current
                command = [sys.executable, str(Path(__file__).resolve()),
                           '--worker', source, path]
                if round_index == 0:
                    command.append('--profile')
                finished = subprocess.run(command, check=True, capture_output=True,
                                          encoding='utf-8', env=dict(os.environ, PYTHONIOENCODING='utf-8'))
                runs[label].append(json.loads(finished.stdout))
        hashes = {item['result_sha256'] for values in runs.values() for item in values}
        if len(hashes) != 1:
            raise RuntimeError('complete scan result mismatch: ' + name)
        summary = {}
        for label, values in runs.items():
            times = [item['seconds'][0] for item in values]
            summary[label] = {'median_seconds': statistics.median(times),
                              'min_seconds': min(times), 'max_seconds': max(times),
                              'median_peak_mib': statistics.median(
                                  item['peak_working_set_bytes'] / 1048576 for item in values),
                              'median_cpu_seconds': statistics.median(
                                  item['cpu_seconds'][0] for item in values)}
        summary['speedup'] = summary['baseline']['median_seconds'] / summary['optimized']['median_seconds']
        cache_modes = {}
        for mode in ('cache_cold', 'cache_warm'):
            values = [item[mode]['median_seconds'] for item in runs['optimized']]
            cache_modes[mode] = {'median_seconds': statistics.median(values),
                                 'min_seconds': min(values), 'max_seconds': max(values)}
        cache_modes['warm_counters'] = runs['optimized'][-1]['cache_warm']['counters']
        cache_modes['capacity_thrash'] = runs['optimized'][-1].get('capacity_thrash')
        cache_modes['small_change'] = runs['optimized'][-1].get('small_change')
        summary['optimized_cache'] = cache_modes
        report['datasets'][name] = {'summary': summary, 'runs': runs}
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        print(name + ': ' + json.dumps(summary), flush=True)


if __name__ == '__main__':
    main()
