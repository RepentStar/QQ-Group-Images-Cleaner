"""Bounded media identification, scoped scanning and snapshot-checked deletion.

No decoder or QQ database is needed. Each returned record represents one file;
preview associations never change its month or its deletion identity.
"""

import datetime
import os
import re
import stat
from collections import Counter, namedtuple

from lib.media_cache import MediaKindCache
from lib.media_types import DeletionResult, MediaFile, ScanResult


_HEADER_LIMIT = 4096
_MEDIA_TYPE_RULES_VERSION = 1
_MEDIA_KIND_CACHE = MediaKindCache()
_MONTH = re.compile(r'^[0-9]{4}-(0[1-9]|1[0-2])$')
_ORIGINAL_ID = re.compile(r'^([a-fA-F0-9]{32})(?:_[0-9]+)?$')
_COVER_ID = re.compile(r'^([a-fA-F0-9]{32})_0$')
_IGNORED_EXTENSIONS = {'.tmp', '.part', '.download', '.crdownload', '.partial',
                       '.ini', '.cfg', '.conf', '.json', '.xml', '.db',
                       '.sqlite', '.sqlite3', '.db-wal', '.db-shm'}
_TEMP_DIRECTORIES = {'oritemp', 'thumbtemp'}
_BMFF_AUDIO_BRANDS = {b'M4A ', b'M4B ', b'M4P ', b'F4A ', b'F4B '}
_ScanStat = namedtuple('_ScanStat', 'st_mode st_dev st_ino st_size st_mtime_ns st_file_attributes')


def _absolute(path):
    return os.path.abspath(os.path.normpath(path))


def _key(path):
    return os.path.normcase(_absolute(path))


def _inside(path, root):
    try:
        return os.path.commonpath([_key(path), _key(root)]) == _key(root)
    except ValueError:
        return False


def _linked(info):
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, 'st_file_attributes', 0) & 0x400)


def _ancestors(path):
    """Check every directory, including ancestors above the selected scope."""
    result = []
    directory = os.path.dirname(_absolute(path))
    while True:
        info = os.lstat(directory)
        if _linked(info) or not stat.S_ISDIR(info.st_mode):
            raise ValueError('linked or non-directory ancestor: ' + directory)
        result.append((directory, (info.st_dev, info.st_ino)))
        parent = os.path.dirname(directory)
        if parent == directory:
            return tuple(result)
        directory = parent


class _StatIdentity(tuple):
    """The public (device, inode) pair also retains scan-time directory identity."""

    def __new__(cls, info, ancestors):
        value = tuple.__new__(cls, (info.st_dev, info.st_ino))
        value.ancestors = ancestors
        return value


def _snapshot(path):
    ancestors = _ancestors(path)
    info = os.lstat(path)
    if _linked(info) or not stat.S_ISREG(info.st_mode):
        raise ValueError('linked or non-regular file: ' + path)
    return info, ancestors


def _regular_file_info(path):
    info = os.lstat(path)
    if _linked(info) or not stat.S_ISREG(info.st_mode):
        raise ValueError('linked or non-regular file: ' + path)
    return info


def _same_file(first, second):
    return (first.st_dev, first.st_ino, first.st_size, first.st_mtime_ns) == (
        second.st_dev, second.st_ino, second.st_size, second.st_mtime_ns)


def _cache_eligible(path, volume_memo):
    if os.name != 'nt':
        return False
    try:
        from lib.windows_scan import is_local_cache_volume
        return is_local_cache_volume(path, volume_memo)
    except Exception:
        return False


def _vint(header, start, keep_marker=False):
    if start >= len(header):
        return None
    first = header[start]
    width = 1
    marker = 0x80
    while width <= 8 and not first & marker:
        width += 1
        marker >>= 1
    if width > 8 or start + width > len(header):
        return None
    value = int.from_bytes(header[start:start + width], 'big')
    if not keep_marker:
        value &= (1 << (7 * width)) - 1
    return value, start + width


def _ebml_doctype(header):
    declared = _vint(header, 4)
    if declared is None:
        return None
    size, position = declared
    end = position + size
    if end > len(header):
        return None
    while position < end:
        identifier = _vint(header, position, keep_marker=True)
        if identifier is None:
            return None
        element_id, position = identifier
        declared = _vint(header, position)
        if declared is None:
            return None
        size, position = declared
        if position + size > end:
            return None
        if element_id == 0x4282:
            return header[position:position + size]
        position += size
    return None


def _media_kind(header):
    if (header.startswith(b'\xff\xd8\xff') or header.startswith(b'\x89PNG\r\n\x1a\n')
            or header.startswith((b'GIF87a', b'GIF89a'))
            or (len(header) >= 14 and header.startswith(b'BM'))):
        return 'image'
    if len(header) >= 12 and header[:4] == b'RIFF':
        if header[8:12] == b'WEBP':
            return 'image'
        if header[8:12] == b'AVI ':
            return 'video'
    if len(header) >= 16 and header[4:8] == b'ftyp':
        size = int.from_bytes(header[:4], 'big')
        # Inspect only complete, ordinary-size ftyp boxes inside the bounded head.
        if size < 16 or size > len(header) or (size - 16) % 4:
            return None
        brands = [header[8:12]] + [header[index:index + 4] for index in range(16, size, 4)]
        # Explicit audio designations override generic MP4 compatibility, regardless
        # of filename. Both scanning and deletion use this bounded type check.
        if any(brand in _BMFF_AUDIO_BRANDS for brand in brands):
            return None
        if any(brand in {b'avif', b'avis', b'heic', b'heix', b'hevc', b'hevx',
                         b'heim', b'heis', b'mif1', b'msf1'} for brand in brands):
            return 'image'
        # Generic brands remain container inference, not proof of a video track.
        if any(brand in {b'isom', b'iso2', b'iso3', b'iso4', b'iso5', b'iso6',
                         b'mp41', b'mp42', b'avc1', b'M4V ', b'M4VH', b'M4VP', b'qt  '}
               or brand.startswith((b'3gp', b'3g2')) for brand in brands):
            return 'video'
    if header.startswith(b'\x1a\x45\xdf\xa3') and _ebml_doctype(header) in (b'webm', b'matroska'):
        return 'video'
    return None


def _read_kind(path):
    with open(path, 'rb') as stream:
        return _media_kind(stream.read(_HEADER_LIMIT))


def _read_kind_snapshot(path):
    if os.name == 'nt':
        from lib.windows_scan import read_kind_snapshot
        return read_kind_snapshot(path)
    with open(path, 'rb') as stream:
        header = stream.read(_HEADER_LIMIT)
        try:
            info = os.fstat(stream.fileno())
        except AttributeError:
            # Some stream adapters expose read() without a file descriptor.
            info = None
    return _media_kind(header), info


def _month(name):
    return bool(_MONTH.fullmatch(name)) and not name.startswith('0000-')


def _category_root_valid(root, category, layout):
    name = os.path.basename(root).lower()
    parent = os.path.dirname(root)
    if layout == 'legacy':
        return (category == 'legacy_image' and name == 'group2'
                and os.path.basename(parent).lower() == 'image')
    return (layout == 'ntqq' and name == {'image': 'pic', 'video': 'video'}.get(category)
            and os.path.basename(parent).lower() == 'nt_data'
            and os.path.basename(os.path.dirname(parent)).lower() == 'nt_qq')


def _valid_scope(root, category_root, layout):
    if not _inside(root, category_root):
        return False
    relative = os.path.relpath(root, category_root)
    parts = [] if relative == '.' else relative.split(os.sep)
    if layout == 'legacy':
        return not any(part.lower() in _TEMP_DIRECTORIES for part in parts)
    return (not parts or (len(parts) <= 2 and _month(parts[0])
                         and (len(parts) == 1 or parts[1].lower() in ('ori', 'thumb'))))


def _layout_file(path, category_root, layout):
    relative = os.path.relpath(path, category_root).split(os.sep)
    if layout == 'legacy':
        if any(part.lower() in _TEMP_DIRECTORIES for part in relative[:-1]):
            return None
        return 'original', None
    if (len(relative) == 3 and _month(relative[0])
            and relative[1].lower() in ('ori', 'thumb')):
        return ('original' if relative[1].lower() == 'ori' else 'thumbnail', relative[0])
    return None


def _expected_kind(category, role):
    return 'video' if category == 'video' and role == 'original' else 'image'


def _entries(directory, errors, expected_identity=None):
    try:
        if os.name == 'nt':
            from lib.windows_scan import entries
            try:
                return entries(directory, expected_identity)
            except OSError as error:
                if getattr(error, 'winerror', None) not in (1, 50, 87, 120):
                    raise
                # Filesystem/OS lacks the batch API; retain portable enumeration.
        if expected_identity is not None:
            before = os.lstat(directory)
            if (_linked(before) or not stat.S_ISDIR(before.st_mode)
                    or (before.st_dev, before.st_ino) != expected_identity):
                raise ValueError('directory changed before traversal: ' + directory)
        with os.scandir(directory) as iterator:
            result = sorted(iterator, key=lambda entry: entry.name.lower())
        if expected_identity is not None:
            after = os.lstat(directory)
            if (_linked(after) or not stat.S_ISDIR(after.st_mode)
                    or (after.st_dev, after.st_ino) != expected_identity):
                raise ValueError('directory changed during traversal: ' + directory)
        return result
    except (OSError, ValueError) as error:
        errors.append('{}: {}'.format(directory, error))
        return []


def _entry_stat(entry, device):
    info = entry.stat(follow_symlinks=False)
    inode = info.st_ino or entry.inode()
    return _ScanStat(info.st_mode, info.st_dev or device,
                     inode, info.st_size, info.st_mtime_ns,
                     getattr(info, 'st_file_attributes', 0))


def scan_targets(targets, progress=None, cache=None):
    """Scan precise allowlisted scopes, returning records and recoverable diagnostics.

    Progress counts unique candidate files; directory exclusions appear in skipped_counts.
    Every media read is limited to the first 4096 bytes.
    """
    skipped, errors, candidates, seen = Counter(), [], [], set()
    cache_seen, successful_roots, protected_roots = set(), [], []
    volume_memo = {}
    for target in targets:
        root, category_root = _absolute(target.root), _absolute(target.category_root)
        if (not _category_root_valid(category_root, target.category, target.layout)
                or not _valid_scope(root, category_root, target.layout)):
            errors.append('invalid scan target: ' + root)
            continue
        try:
            root_ancestors = _ancestors(os.path.join(root, '_scope_check'))
            device = root_ancestors[0][1][0]
        except (OSError, ValueError) as error:
            errors.append('{}: {}'.format(root, error))
            if cache is not None:
                protected_roots.append(root)
            continue
        cache_enabled = False
        if cache is not None and device:
            try:
                cache_enabled = bool(_cache_eligible(root, volume_memo))
            except Exception:
                pass
        if cache is not None and not cache_enabled:
            protected_roots.append(root)
        ancestor_cache = {_key(root): root_ancestors}

        def directory_ancestors(path, entries):
            key = _key(path)
            if key not in ancestor_cache:
                ancestor_cache[key] = tuple(
                    (entry.path, (device, entry.inode())) for entry in entries
                ) + root_ancestors
            return ancestor_cache[key]

        relative_root = os.path.relpath(root, category_root)
        root_parts = [] if relative_root == '.' else relative_root.split(os.sep)
        root_month = root_parts[0] if target.layout == 'ntqq' and root_parts else None
        root_role = (root_parts[1].lower() if target.layout == 'ntqq'
                     and len(root_parts) == 2 else None)
        pending = [(root, (), root_ancestors[0][1], root_month, root_role)]
        target_failed = False
        while pending:
            directory, directory_entries, identity, month, role = pending.pop()
            error_count = len(errors)
            for entry in _entries(directory, errors, identity):
                path = entry.path
                try:
                    info = _entry_stat(entry, device)
                    if _linked(info):
                        skipped['linked'] += 1
                    elif stat.S_ISDIR(info.st_mode):
                        child_month, child_role = month, role
                        if target.layout == 'legacy':
                            valid_directory = entry.name.lower() not in _TEMP_DIRECTORIES
                        elif month is None:
                            child_month = entry.name
                            valid_directory = _month(child_month)
                        elif role is None:
                            child_role = entry.name.lower()
                            valid_directory = child_role in ('ori', 'thumb')
                        else:
                            valid_directory = False
                        if valid_directory:
                            pending.append((path, (entry,) + directory_entries,
                                            (info.st_dev, info.st_ino),
                                            child_month, child_role))
                        else:
                            skipped['layout'] += 1
                    elif stat.S_ISREG(info.st_mode):
                        layout = (('original', None) if target.layout == 'legacy' else
                                  (('original' if role == 'ori' else 'thumbnail', month)
                                   if role is not None else None))
                        if layout is None:
                            skipped['layout'] += 1
                        elif _key(path) not in seen:
                            seen.add(_key(path))
                            extension = os.path.splitext(entry.name)[1].lower()
                            if extension in _IGNORED_EXTENSIONS:
                                skipped['excluded_extension'] += 1
                            elif info.st_size == 0:
                                skipped['empty'] += 1
                            else:
                                candidates.append((path, root, target.category, layout,
                                                   info, directory_ancestors(directory,
                                                                              directory_entries),
                                                   (_key(path), info.st_dev, info.st_ino,
                                                    info.st_size, info.st_mtime_ns,
                                                    _MEDIA_TYPE_RULES_VERSION)
                                                   if cache_enabled and info.st_dev and info.st_ino
                                                   else None))
                    else:
                        skipped['non_regular'] += 1
                except (OSError, ValueError) as error:
                    errors.append('{}: {}'.format(path, error))
                    target_failed = True
            if len(errors) > error_count:
                target_failed = True
        if cache is not None:
            if target_failed:
                protected_roots.append(root)
            else:
                successful_roots.append(root)
    files = []
    total = len(candidates)
    interval = max(1, (total + 99) // 100)
    for index, (path, root, category, (role, storage_month), info, ancestors,
                cache_key) in enumerate(candidates, 1):
        try:
            if cache_key is not None:
                cache_seen.add(cache_key[0])
            hit, kind = cache.get(cache_key) if cache_key is not None else (False, None)
            if hit:
                changed = False
            else:
                kind, after = _read_kind_snapshot(path)
                if after is None:
                    after = _regular_file_info(path)
                changed = not _same_file(info, after)
                if os.name != 'nt':
                    current_path = _regular_file_info(path)
                    changed = changed or not _same_file(after, current_path)
                if not changed and cache_key is not None:
                    cache.put(cache_key, kind)
            if changed:
                skipped['changed'] += 1
            elif kind != _expected_kind(category, role):
                skipped['unknown_type' if kind is None else 'wrong_type'] += 1
            else:
                # Float st_mtime can round the last 100 ns into the next month.
                modified = datetime.datetime.fromtimestamp(info.st_mtime_ns // 1000000000)
                files.append(MediaFile(path, root, category, role, info.st_size,
                                       info.st_mtime_ns, _StatIdentity(info, ancestors),
                                       modified.year, modified.month, storage_month,
                                       path if kind == 'image' else None))
        except (OSError, ValueError, OverflowError) as error:
            errors.append('{}: {}'.format(path, error))
        if progress and (index % interval == 0 or index == total):
            progress(index, total)
    if cache is not None and successful_roots:
        cache.prune(successful_roots, cache_seen, protected_roots)
    if progress and not total:
        progress(0, 0)
    return ScanResult(_pair_previews(files), dict(skipped), errors)


def _association_key(item, thumbnail=False):
    pattern = _COVER_ID if thumbnail else _ORIGINAL_ID
    match = pattern.fullmatch(os.path.splitext(os.path.basename(item.path))[0])
    if item.category != 'video' or item.storage_month is None or match is None:
        return None
    # The shared month directory also establishes account and category identity.
    return (_key(os.path.dirname(os.path.dirname(item.path))),
            item.category, item.storage_month, match.group(1).lower())


def _pair_previews(files):
    covers = {}
    original_counts = Counter(_association_key(item) for item in files
                              if item.category == 'video' and item.role == 'original')
    for item in files:
        if item.role == 'thumbnail':
            key = _association_key(item, True)
            if key is not None:
                covers.setdefault(key, []).append(item)
    result = []
    for item in files:
        if item.category == 'video' and item.role == 'original':
            matches = covers.get(_association_key(item), [])
            if len(matches) == 1 and original_counts[_association_key(item)] == 1:
                item = item._replace(preview_path=matches[0].path)
        result.append(item)
    return result


def build_deletion_records(files, paths, include_related=True):
    """Freeze a unique subset of scanned records, optionally including proven covers.

    Related covers must already be present in files, in the same precise scan root,
    storage month and mtime month. A preview path alone never authorizes deletion.
    """
    by_path = {}
    for item in files:
        by_path.setdefault(_key(item.path), item)
    selected, seen = [], set()
    covers = {}
    original_counts = Counter()
    for item in by_path.values():
        if item.category == 'video' and item.role == 'original':
            original_counts[_association_key(item)] += 1
        elif item.role == 'thumbnail':
            key = _association_key(item, True)
            if key is not None:
                covers.setdefault(key, []).append(item)

    def append(item):
        if _key(item.path) not in seen:
            seen.add(_key(item.path))
            selected.append(item)

    for path in paths:
        item = by_path.get(_key(path))
        if item is None:
            continue
        append(item)
        if include_related and item.category == 'video' and item.role == 'original':
            key = _association_key(item)
            candidates = covers.get(key, [])
            if len(candidates) == 1 and original_counts[key] == 1:
                cover = candidates[0]
                if (_key(cover.target_root) == _key(item.target_root)
                        and (cover.year, cover.month) == (item.year, item.month)):
                    append(cover)
    return selected


def _record_scope_valid(item):
    path, root = _absolute(item.path), _absolute(item.target_root)
    if not _inside(path, root) or _key(path) == _key(root):
        return False
    layout = 'legacy' if item.category == 'legacy_image' else 'ntqq'
    candidate = root
    while True:
        if _category_root_valid(candidate, item.category, layout):
            return (_valid_scope(root, candidate, layout)
                    and _layout_file(path, candidate, layout) == (item.role, item.storage_month))
        parent = os.path.dirname(candidate)
        if parent == candidate:
            return False
        candidate = parent


def _verify_record(item):
    if not _record_scope_valid(item):
        raise ValueError('record is outside supported scan scope')
    info, ancestors = _snapshot(item.path)
    if (info.st_size != item.size or info.st_mtime_ns != item.mtime_ns
            or (info.st_dev, info.st_ino) != item.stat_identity):
        raise ValueError('file changed since scan')
    source_ancestors = getattr(item.stat_identity, 'ancestors', None)
    if source_ancestors is not None and ancestors != source_ancestors:
        raise ValueError('source directory changed since scan')
    if (not info.st_size or os.path.splitext(item.path)[1].lower() in _IGNORED_EXTENSIONS
            or _read_kind(item.path) != _expected_kind(item.category, item.role)):
        raise ValueError('media type no longer matches')
    after, after_ancestors = _snapshot(item.path)
    if not _same_file(info, after) or ancestors != after_ancestors:
        raise ValueError('file changed during verification')


def delete_media_files(records, progress=None):
    """Revalidate a fixed record list and report success/failure paths independently."""
    unique, seen = [], set()
    for item in records:
        if _key(item.path) not in seen:
            seen.add(_key(item.path))
            unique.append(item)
    succeeded, failed = [], []
    total = len(unique)
    interval = max(1, (total + 99) // 100)
    for index, item in enumerate(unique, 1):
        try:
            _verify_record(item)
            os.remove(item.path)
            succeeded.append(item.path)
        except (OSError, ValueError, OverflowError):
            failed.append(item.path)
        if progress and (index % interval == 0 or index == total):
            progress(index, total)
    if progress and not total:
        progress(0, 0)
    return DeletionResult(succeeded, failed)
