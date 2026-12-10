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
