"""Thread-safe, process-local LRU cache for media kind lookups."""

import os
import threading
from collections import OrderedDict


class MediaKindCache:
    """Cache media kinds by scan snapshot key, retaining one key per path."""

    def __init__(self, max_entries=100000):
        if max_entries < 0:
            raise ValueError('max_entries must be non-negative')
        self._max_entries = max_entries
        self._entries = OrderedDict()
        self._path_keys = {}
        self._lock = threading.Lock()
        self._hits = 0
        self._misses = 0
        self._evictions = 0

    def get(self, key):
        with self._lock:
            if key not in self._entries:
                self._misses += 1
                return False, None
            self._hits += 1
            self._entries.move_to_end(key)
            return True, self._entries[key]

    def put(self, key, kind):
        path = key[0]
        with self._lock:
            previous = self._path_keys.get(path)
            if previous is not None and previous != key:
                del self._entries[previous]
            if key in self._entries:
                self._entries[key] = kind
                self._entries.move_to_end(key)
                self._path_keys[path] = key
                return
            if self._max_entries == 0:
                self._evictions += 1
                return
            self._entries[key] = kind
            self._path_keys[path] = key
            if len(self._entries) > self._max_entries:
                oldest, _ = self._entries.popitem(last=False)
                del self._path_keys[oldest[0]]
                self._evictions += 1

    def clear(self):
        with self._lock:
            self._entries.clear()
            self._path_keys.clear()
            self._hits = 0
            self._misses = 0
            self._evictions = 0

    def snapshot_stats(self):
        with self._lock:
            return {
                'hits': self._hits,
                'misses': self._misses,
                'evictions': self._evictions,
                'entries': len(self._entries),
            }

    def prune(self, roots, seen_paths, protected_roots=()):
        normalized_roots = tuple(self._normalize(path) for path in roots)
        normalized_seen = set(self._normalize(path) for path in seen_paths)
        normalized_protected = tuple(self._normalize(path) for path in protected_roots)
        with self._lock:
            stale = []
            for key in self._entries:
                path = self._normalize(key[0])
                if (self._is_within_any(path, normalized_roots)
                        and path not in normalized_seen
                        and not self._is_within_any(path, normalized_protected)):
                    stale.append(key)
            for key in stale:
                del self._entries[key]
                del self._path_keys[key[0]]
            return len(stale)

    @staticmethod
    def _normalize(path):
        return os.path.normcase(os.path.abspath(os.path.normpath(path)))

    @classmethod
    def _is_within_any(cls, path, roots):
        for root in roots:
            try:
                if os.path.commonpath((path, root)) == root:
                    return True
            except ValueError:
                continue
        return False
