"""Behavioral tests for the process-local media kind cache."""

import os
import tempfile
import threading
import unittest

from lib.media_cache import MediaKindCache


def cache_key(path, marker=0):
    return (os.path.abspath(path), marker, marker, marker, marker, marker)


class MediaKindCacheTests(unittest.TestCase):
    def test_unknown_kind_is_a_cached_value_distinct_from_a_miss(self):
        cache = MediaKindCache()
        key = cache_key('unknown.bin')

        cache.put(key, None)

        self.assertEqual(cache.get(key), (True, None))
        self.assertEqual(cache.get(cache_key('missing.bin')), (False, None))
        self.assertEqual(cache.snapshot_stats(), {
            'hits': 1, 'misses': 1, 'evictions': 0, 'entries': 1,
        })

    def test_get_refreshes_lru_order_and_oldest_entry_is_evicted(self):
        cache = MediaKindCache(max_entries=2)
        first, second, third = (cache_key(path) for path in ('a', 'b', 'c'))
        cache.put(first, 'image')
        cache.put(second, 'video')
        self.assertEqual(cache.get(first), (True, 'image'))

        cache.put(third, 'image')

        self.assertEqual(cache.get(second), (False, None))
        self.assertEqual(cache.get(first), (True, 'image'))
        self.assertEqual(cache.snapshot_stats()['evictions'], 1)

    def test_zero_capacity_never_retains_values(self):
        cache = MediaKindCache(max_entries=0)
        key = cache_key('a')

        cache.put(key, 'image')

        self.assertEqual(cache.get(key), (False, None))
        self.assertEqual(cache.snapshot_stats(), {
            'hits': 0, 'misses': 1, 'evictions': 1, 'entries': 0,
        })

    def test_replacing_a_path_discards_its_previous_metadata_key(self):
        cache = MediaKindCache(max_entries=2)
        old_key = cache_key('same', 1)
        new_key = cache_key('same', 2)
        cache.put(old_key, 'image')

        cache.put(new_key, 'video')

        self.assertEqual(cache.get(old_key), (False, None))
        self.assertEqual(cache.get(new_key), (True, 'video'))
        self.assertEqual(cache.snapshot_stats()['entries'], 1)

    def test_prune_uses_component_boundaries_and_preserves_protected_roots(self):
        with tempfile.TemporaryDirectory() as temp:
            root = os.path.join(temp, 'scan')
            protected = os.path.join(root, 'failed')
            paths = {
                'keep_seen': os.path.join(root, 'keep.jpg'),
                'remove': os.path.join(root, 'gone.jpg'),
                'protected': os.path.join(protected, 'uncertain.jpg'),
                'boundary': root + '-sibling',
                'outside': os.path.join(temp, 'other', 'keep.jpg'),
            }
            cache = MediaKindCache()
            for name, path in paths.items():
                cache.put(cache_key(path), name)

            removed = cache.prune(
                roots=[root],
                seen_paths=[os.path.normpath(paths['keep_seen'])],
                protected_roots=[protected],
            )

            self.assertEqual(removed, 1)
            for name in ('keep_seen', 'protected', 'boundary', 'outside'):
                self.assertEqual(cache.get(cache_key(paths[name])), (True, name))
            self.assertEqual(cache.get(cache_key(paths['remove'])), (False, None))

    def test_clear_resets_entries_and_counters(self):
        cache = MediaKindCache()
        key = cache_key('a')
        cache.put(key, None)
        cache.get(key)
        cache.get(cache_key('b'))

        cache.clear()

        self.assertEqual(cache.snapshot_stats(), {
            'hits': 0, 'misses': 0, 'evictions': 0, 'entries': 0,
        })

    def test_concurrent_get_put_prune_and_clear_remain_bounded(self):
        cache = MediaKindCache(max_entries=32)
        failures = []

        def worker(worker_id):
            try:
                for index in range(500):
                    path = os.path.abspath('worker-{0}-{1}'.format(worker_id, index % 40))
                    key = cache_key(path, index)
                    cache.put(key, None if index % 2 else 'image')
                    cache.get(key)
                    if index % 37 == 0:
                        cache.prune([os.path.abspath('worker-{0}'.format(worker_id))], [])
                    if index % 113 == 0:
                        cache.snapshot_stats()
                    if index % 197 == 0:
                        cache.clear()
            except Exception as error:
                failures.append(error)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertEqual(failures, [])
        self.assertLessEqual(cache.snapshot_stats()['entries'], 32)


if __name__ == '__main__':
    unittest.main()
