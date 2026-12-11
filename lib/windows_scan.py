"""Batch Windows directory metadata, including file IDs, without following links."""

import ctypes
from ctypes import wintypes
import os
import stat
from collections import namedtuple


_Info = namedtuple('_Info', 'st_mode st_dev st_ino st_size st_mtime_ns st_file_attributes')
_kernel = ctypes.WinDLL('kernel32', use_last_error=True)
_create = _kernel.CreateFileW
_create.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                    wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
_create.restype = wintypes.HANDLE
_query = _kernel.GetFileInformationByHandleEx
_query.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
_query.restype = wintypes.BOOL
_close = _kernel.CloseHandle
_close.argtypes = (wintypes.HANDLE,)
_close.restype = wintypes.BOOL
_get_info = _kernel.GetFileInformationByHandle
_get_info.argtypes = (wintypes.HANDLE, ctypes.c_void_p)
_get_info.restype = wintypes.BOOL
_read_file = _kernel.ReadFile
_read_file.argtypes = (wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                       ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p)
_read_file.restype = wintypes.BOOL
_get_volume_path_name = _kernel.GetVolumePathNameW
_get_volume_path_name.argtypes = (wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD)
_get_volume_path_name.restype = wintypes.BOOL
_get_drive_type = _kernel.GetDriveTypeW
_get_drive_type.argtypes = (wintypes.LPCWSTR,)
_get_drive_type.restype = wintypes.UINT
_get_volume_information = _kernel.GetVolumeInformationW
_get_volume_information.argtypes = (
    wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD),
    ctypes.POINTER(wintypes.DWORD), wintypes.LPWSTR, wintypes.DWORD)
_get_volume_information.restype = wintypes.BOOL


def _volume_path(path):
    buffer = ctypes.create_unicode_buffer(32768)
    if not _get_volume_path_name(path, buffer, len(buffer)):
        raise ctypes.WinError(ctypes.get_last_error())
    return buffer.value


def _drive_type(root):
    return _get_drive_type(root)


def _volume_info(root):
    name = ctypes.create_unicode_buffer(261)
    filesystem = ctypes.create_unicode_buffer(261)
    serial, maximum, flags = wintypes.DWORD(), wintypes.DWORD(), wintypes.DWORD()
    if not _get_volume_information(root, name, len(name), ctypes.byref(serial),
                                   ctypes.byref(maximum), ctypes.byref(flags),
                                   filesystem, len(filesystem)):
        raise ctypes.WinError(ctypes.get_last_error())
    return filesystem.value, serial.value


def is_local_cache_volume(path, memo=None):
    """Return whether path resolves to a fixed NTFS/ReFS volume this scan queried."""
    if path.startswith('\\\\'):
        return False
    memo = memo if memo is not None else {}
    try:
        root = _volume_path(path)
        if root in memo:
            return memo[root]
        filesystem, serial = _volume_info(root) if _drive_type(root) == 3 else ('', 0)
        eligible = bool(serial and filesystem.upper() in ('NTFS', 'REFS'))
    except Exception:
        return False
    memo[root] = eligible
    return eligible


class _ByHandleInfo(ctypes.Structure):
    _fields_ = [('attributes', wintypes.DWORD), ('created', wintypes.FILETIME),
                ('accessed', wintypes.FILETIME), ('modified', wintypes.FILETIME),
                ('volume', wintypes.DWORD), ('size_high', wintypes.DWORD),
                ('size_low', wintypes.DWORD), ('links', wintypes.DWORD),
                ('index_high', wintypes.DWORD), ('index_low', wintypes.DWORD)]


class _Record(ctypes.Structure):
    # FILE_ID_BOTH_DIR_INFO, used by FileIdBothDirectory[Restart]Info (10/11).
    _fields_ = [('next', wintypes.DWORD), ('index', wintypes.DWORD),
                ('created', ctypes.c_longlong), ('accessed', ctypes.c_longlong),
                ('modified', ctypes.c_longlong), ('changed', ctypes.c_longlong),
                ('size', ctypes.c_longlong), ('allocated', ctypes.c_longlong),
                ('attrs', wintypes.DWORD), ('name_len', wintypes.DWORD),
                ('ea', wintypes.DWORD), ('short_len', ctypes.c_byte),
                ('short', wintypes.WCHAR * 12), ('file_id', ctypes.c_longlong),
                ('name', wintypes.WCHAR * 1)]


class _Entry:
    def __init__(self, directory, name, record):
        self.name = name
        self.path = os.path.join(directory, name)
        self._info = _Info(stat.S_IFDIR if record.attrs & 0x10 else stat.S_IFREG,
                           0, record.file_id & ((1 << 64) - 1), record.size,
                           (record.modified - 116444736000000000) * 100,
                           record.attrs)

    def stat(self, follow_symlinks=False):
        return self._info

    def inode(self):
        return self._info.st_ino


def entries(directory, expected_identity=None):
    """Return one directory's entries; reject a reparse directory before enumeration.

    OSError propagates so callers can fall back on unsupported filesystems.
    Each call owns its handle and buffer; no handles survive this function.
    """
    # FILE_LIST_DIRECTORY, read/write/delete sharing, OPEN_EXISTING,
    # FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT.
    handle = _create(directory, 1, 7, None, 3, 0x02200000, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    buffer = ctypes.create_string_buffer(65536)
    result = []
    try:
        # FILE_ATTRIBUTE_TAG_INFO: reject junctions even if replaced since discovery.
        attributes = (wintypes.DWORD * 2)()
        if not _query(handle, 9, attributes, ctypes.sizeof(attributes)):
            raise ctypes.WinError(ctypes.get_last_error())
        if attributes[0] & 0x400:
            raise ValueError('linked directory: ' + directory)
        if expected_identity is not None:
            handle_info = _ByHandleInfo()
            if not _get_info(handle, ctypes.byref(handle_info)):
                raise ctypes.WinError(ctypes.get_last_error())
            file_id = (handle_info.index_high << 32) | handle_info.index_low
            if (handle_info.volume != expected_identity[0]
                    or file_id != expected_identity[1]):
                raise ValueError('directory changed before traversal: ' + directory)
        first = True
        while True:
            if not _query(handle, 11 if first else 10, buffer, len(buffer)):
                error = ctypes.get_last_error()
                if error in (2, 18):  # ERROR_FILE_NOT_FOUND / ERROR_NO_MORE_FILES
                    break
                raise ctypes.WinError(error)
            first = False
            offset = 0
            while True:
                record = _Record.from_buffer(buffer, offset)
                name = ctypes.wstring_at(ctypes.addressof(buffer) + offset + _Record.name.offset,
                                          record.name_len // 2)
                if name not in ('.', '..'):
                    result.append(_Entry(directory, name, record))
                if not record.next:
                    break
                offset += record.next
        return result
    finally:
        _close(handle)


def read_kind_snapshot(path):
    """Identify a bounded media header and snapshot the exact opened file handle."""
    # Keep the path stable until the post-read handle snapshot has been captured.
    handle = _create(path, 0x80000000, 0x3, None, 3, 0x00200000, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        info = _ByHandleInfo()
        if not _get_info(handle, ctypes.byref(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        if info.attributes & 0x410:
            raise ValueError('reparse or non-regular file: ' + path)
        buffer = ctypes.create_string_buffer(4096)
        bytes_read = wintypes.DWORD()
        if not _read_file(handle, buffer, len(buffer), ctypes.byref(bytes_read), None):
            raise ctypes.WinError(ctypes.get_last_error())
        if not _get_info(handle, ctypes.byref(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        if info.attributes & 0x400:
            raise ValueError('reparse file: ' + path)
        if info.attributes & 0x10:
            raise ValueError('non-regular file: ' + path)
        snapshot = _Info(stat.S_IFREG, info.volume,
                         (info.index_high << 32) | info.index_low,
                         (info.size_high << 32) | info.size_low,
                         (((info.modified.dwHighDateTime << 32)
                           | info.modified.dwLowDateTime)
                          - 116444736000000000) * 100,
                         info.attributes)
        from lib.media_scan import _media_kind
        return _media_kind(buffer.raw[:bytes_read.value]), snapshot
    finally:
        _close(handle)
