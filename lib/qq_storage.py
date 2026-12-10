"""Read-only, bounded discovery of QQ account media directories.

Paths remain lexical absolute paths: resolving links here would hide the very
reparse points that discovery must reject. No media files or databases are read.
"""

import codecs
import configparser
import ctypes
import locale
import os
from pathlib import Path
import re
import stat
import uuid

from .media_types import DataSource, DiscoveryResult, ScanTarget


_ACCOUNT = re.compile(r'[0-9]+\Z')
_MONTH = re.compile(r'[0-9]{4}-(?:0[1-9]|1[0-2])\Z')
_REPARSE_POINT = 0x400


def _known_folder(identifier, fallback):
    if os.name != 'nt':
        return fallback

    class GUID(ctypes.Structure):
        _fields_ = [('data1', ctypes.c_uint32), ('data2', ctypes.c_uint16),
                    ('data3', ctypes.c_uint16), ('data4', ctypes.c_ubyte * 8)]

    pointer = ctypes.c_void_p()
    try:
        folder_id = GUID.from_buffer_copy(uuid.UUID(identifier).bytes_le)
        shell = ctypes.windll.shell32
        shell.SHGetKnownFolderPath.argtypes = [ctypes.POINTER(GUID), ctypes.c_uint32,
                                              ctypes.c_void_p,
                                              ctypes.POINTER(ctypes.c_void_p)]
        shell.SHGetKnownFolderPath.restype = ctypes.c_long
        result = shell.SHGetKnownFolderPath(ctypes.byref(folder_id), 0, None,
                                            ctypes.byref(pointer))
        if result == 0 and pointer.value:
            return ctypes.wstring_at(pointer.value)
    except (AttributeError, OSError, ValueError):
        pass
    finally:
        if pointer.value:
            ctypes.windll.ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
            ctypes.windll.ole32.CoTaskMemFree(pointer)
    return fallback


def get_documents_path():
    """Return the current user's actual (possibly redirected) Documents folder."""
    return _known_folder('FDD39AD0-238F-46AF-ADB4-6C85480369C7',
                         str(Path.home() / 'Documents'))


def get_public_documents_path():
    """Return Windows Public Documents, with a Documents fallback elsewhere."""
    fallback = Path(os.environ.get('PUBLIC', str(Path.home()))) / 'Documents'
    return _known_folder('ED4824AF-DCE4-45A8-81E2-FC7965083634', str(fallback))


def _normalized(path):
    value = os.fspath(path)
    if not isinstance(value, str) or not value or '\x00' in value:
        raise ValueError('path must be a nonempty string without NUL characters')
    return Path(os.path.abspath(os.path.normpath(value)))


def _key(path):
    value = os.path.normcase(str(path))
    if os.name == 'nt':
        # Compare ordinary and extended drive/UNC spellings without resolving
        # links or altering the lexical path used for ancestor validation.
        if value.startswith('\\\\?\\unc\\'):
            value = '\\\\' + value[8:]
        elif value.startswith('\\\\?\\') and re.match(r'[a-z]:\\', value[4:]):
            value = value[4:]
    return value


def _directory(path, diagnostics):
    """Reject links/reparse points in the directory or any ancestor."""
    for component in reversed((path,) + tuple(path.parents)):
        try:
            info = os.lstat(str(component))
        except OSError as error:
            diagnostics.append('{}: {}'.format(component, error))
            return False
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & _REPARSE_POINT:
            diagnostics.append('{}: linked or reparse directory is excluded'.format(component))
            return False
        if not stat.S_ISDIR(info.st_mode):
            diagnostics.append('{}: not a directory'.format(component))
            return False
    return True


def _target(root, category, layout, category_root, diagnostics):
    if not _directory(root, diagnostics):
        return None
    try:
        with os.scandir(str(root)) as entries:
            if next(entries, None) is None:
                diagnostics.append('{}: empty directory; currently no local media'.format(root))
    except OSError as error:
        diagnostics.append('{}: {}'.format(root, error))
        return None
    return ScanTarget(str(root), category, layout, str(category_root))


def _account_sources(account_root, origins, diagnostics, editions=('ntqq', 'legacy')):
    if not _directory(account_root, diagnostics):
        return []
    sources = []
    for edition in editions:
        if edition == 'ntqq':
            data = account_root / 'nt_qq' / 'nt_data'
            candidates = [(data / 'Pic', 'image'), (data / 'Video', 'video')]
        else:
            candidates = [(account_root / 'Image' / 'Group2', 'legacy_image')]
        targets = []
        for root, category in candidates:
            target = _target(root, category, edition, root, diagnostics)
            if target is not None:
                targets.append(target)
        if targets:
            sources.append(DataSource(account_root.name, edition, str(account_root),
                                      list(origins), targets))
    return sources


def _ini_root(path, diagnostics):
    try:
        raw = path.read_bytes()
        if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
            text = raw.decode('utf-16')
        else:
            try:
                text = raw.decode('utf-8-sig')
            except UnicodeDecodeError:
                encoding = 'mbcs' if os.name == 'nt' else locale.getpreferredencoding(False)
                text = raw.decode(encoding)
        parser = configparser.ConfigParser(interpolation=None)
        parser.read_string(text)
        path_type = parser.get('UserDataSet', 'UserDataSavePathType')
        if path_type not in ('1', '2'):
            diagnostics.append('{}: unknown UserDataSavePathType {}'.format(path, path_type))
            return None
        value = parser.get('UserDataSet', 'UserDataSavePath', fallback='').strip().strip('"')
        if not value:
            if path_type == '2':
                diagnostics.append('{}: missing UserDataSavePath'.format(path))
            return None
        value = os.path.expandvars(value)
        candidate = Path(value)
        if not candidate.is_absolute():
            diagnostics.append('{}: relative UserDataSavePath is excluded: {}'.format(path, value))
            return None
        return _normalized(candidate)
    except (OSError, UnicodeError, configparser.Error, ValueError) as error:
        diagnostics.append('{}: INI could not be read: {}'.format(path, error))
        return None


def discover_sources(qq_number, roots=None, ini_path=None):
    """Discover one ASCII-numeric account in explicit, INI and default roots.

    `discovered_from` is a list of human-readable origins; duplicate normalized
    roots merge these origins while preserving candidate priority.
    """
    diagnostics = []
    if not isinstance(qq_number, str) or not _ACCOUNT.fullmatch(qq_number):
        return DiscoveryResult([], ['QQ account must contain ASCII digits only'])
    candidates = {}

    def add(path, origin):
        try:
            normalized = _normalized(path)
        except (TypeError, ValueError, OSError) as error:
            diagnostics.append('{}: invalid candidate path: {}'.format(path, error))
            return
        key = _key(normalized)
        if key not in candidates:
            candidates[key] = (normalized, [])
        if origin not in candidates[key][1]:
            candidates[key][1].append(origin)

    for root in roots or []:
        add(root, 'user-selected root: {}'.format(root))
    try:
        config_path = _normalized(ini_path if ini_path is not None else
                                  Path(get_public_documents_path()) / 'Tencent' / 'QQ' /
                                  'UserDataInfo.ini')
        configured = _ini_root(config_path, diagnostics)
        if configured is not None:
            add(configured, 'INI: {}'.format(config_path))
    except (OSError, TypeError, ValueError) as error:
        diagnostics.append('INI path unavailable: {}'.format(error))
    add(Path(get_documents_path()) / 'Tencent Files', 'default Documents directory')
    sources = []
    for root, origins in candidates.values():
        sources.extend(_account_sources(root / qq_number, origins, diagnostics))
    return DiscoveryResult(sources, diagnostics)


def _category_account(path):
    """Return the account only for the exact <account>/nt_qq/nt_data layout."""
    data = path.parent
    nt_qq = data.parent
    account = nt_qq.parent
    if (data.name.lower() == 'nt_data' and nt_qq.name.lower() == 'nt_qq'
            and _ACCOUNT.fullmatch(account.name)):
        return account
    return None


def resolve_selection(path):
    """Normalize a supported manual selection without expanding local scopes."""
    diagnostics = []
    try:
        selected = _normalized(path)
    except (TypeError, ValueError, OSError) as error:
        return DiscoveryResult([], ['Invalid selection: {}'.format(error)])
    if not _directory(selected, diagnostics):
        return DiscoveryResult([], diagnostics)
    origins = ['manual selection: {}'.format(selected)]
    # A protected NTQQ subtree must never become a new account container just
    # because a numeric child happens to contain another recognizable layout.
    for ancestor in (selected,) + tuple(selected.parents):
        if ancestor.name.lower() != 'nt_qq' or not _ACCOUNT.fullmatch(ancestor.parent.name):
            continue
        parts = [part.lower() for part in selected.relative_to(ancestor).parts]
        valid = not parts or parts == ['nt_data']
        if len(parts) in (2, 3, 4) and parts[:1] == ['nt_data'] and parts[1] in ('pic', 'video'):
            valid = (len(parts) == 2 or bool(_MONTH.fullmatch(parts[2])))
            if len(parts) == 4:
                valid = valid and parts[3] in ('ori', 'thumb')
        if not valid:
            return DiscoveryResult([], ['{}: excluded or unrecognized NTQQ subtree'.format(selected)])
    name = selected.name.lower()
    if _ACCOUNT.fullmatch(selected.name):
        sources = _account_sources(selected, origins, diagnostics)
        if sources:
            return DiscoveryResult(sources, diagnostics)
    if name == 'nt_qq' and _ACCOUNT.fullmatch(selected.parent.name):
        return DiscoveryResult(_account_sources(selected.parent, origins, diagnostics,
                                                ('ntqq',)), diagnostics)
    if (name == 'nt_data' and selected.parent.name.lower() == 'nt_qq'
            and _ACCOUNT.fullmatch(selected.parent.parent.name)):
        return DiscoveryResult(_account_sources(selected.parent.parent, origins,
                                                diagnostics, ('ntqq',)), diagnostics)

    category_root = selected
    if name in ('ori', 'thumb'):
        category_root = selected.parent.parent
        local_month = selected.parent.name
    elif _MONTH.fullmatch(selected.name):
        category_root = selected.parent
        local_month = selected.name
    else:
        local_month = None
    valid_month = (local_month is None or
                   (_MONTH.fullmatch(local_month) and not local_month.startswith('0000-')))
    account = _category_account(category_root)
    if category_root.name.lower() in ('pic', 'video') and account is not None and valid_month:
        category = 'image' if category_root.name.lower() == 'pic' else 'video'
        target = _target(selected, category, 'ntqq', category_root, diagnostics)
        sources = [DataSource(account.name, 'ntqq', str(account), origins, [target])] if target else []
        return DiscoveryResult(sources, diagnostics)
    if (name == 'group2' and selected.parent.name.lower() == 'image'
            and _ACCOUNT.fullmatch(selected.parent.parent.name)):
        account = selected.parent.parent
        target = _target(selected, 'legacy_image', 'legacy', selected, diagnostics)
        sources = [DataSource(account.name, 'legacy', str(account), origins, [target])] if target else []
        return DiscoveryResult(sources, diagnostics)

    # Only direct numeric children are inspected; never recurse through a disk.
    sources = []
    try:
        with os.scandir(str(selected)) as entries:
            accounts = sorted(entry.name for entry in entries if _ACCOUNT.fullmatch(entry.name))
        for account in accounts:
            sources.extend(_account_sources(selected / account, origins, diagnostics))
    except OSError as error:
        diagnostics.append('{}: {}'.format(selected, error))
    if not sources:
        diagnostics.append('{}: unrecognized QQ media layout; choose a data root, account, '
                           'nt_qq, nt_data, Pic, Video, YYYY-MM, Ori, Thumb or Group2'.format(selected))
    return DiscoveryResult(sources, diagnostics)
