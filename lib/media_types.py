"""Shared immutable record interfaces for media discovery, scans and deletion."""

from collections import namedtuple


ScanTarget = namedtuple('ScanTarget', 'root category layout category_root')
DataSource = namedtuple('DataSource',
                        'account edition account_root discovered_from targets')
DiscoveryResult = namedtuple('DiscoveryResult', 'sources diagnostics')
MediaFile = namedtuple('MediaFile',
                       'path target_root category role size mtime_ns stat_identity '
                       'year month storage_month preview_path')
ScanResult = namedtuple('ScanResult', 'files skipped_counts errors')
DeletionResult = namedtuple('DeletionResult', 'succeeded failed')
