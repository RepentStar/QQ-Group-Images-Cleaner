import importlib
import unittest


class SharedTypesTests(unittest.TestCase):
    def test_shared_records_accept_the_consumer_contract(self):
        try:
            types = importlib.import_module('lib.media_types')
        except ImportError:
            types = None
        self.assertIsNotNone(types, 'Shared media records are not implemented')
        target = types.ScanTarget('scope', 'image', 'ntqq', 'Pic')
        source = types.DataSource('123', 'ntqq', 'account', ['manual'], [target])
        result = types.DiscoveryResult([source], [])
        self.assertEqual(result.sources[0].targets[0].category_root, 'Pic')
        media = types.MediaFile('file', 'scope', 'image', 'original', 8, 12,
                                (1, 2), 2026, 12, '2026-11', None)
        self.assertEqual(types.ScanResult([media], {}, []).files[0].stat_identity, (1, 2))
        self.assertEqual(types.DeletionResult(['file'], []).succeeded, ['file'])

import os
import codecs
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch


def _native_fixture_name(encoding):
    """Choose a safe native name whose bytes expose a wrong UTF-8 fallback."""
    if codecs.lookup(encoding).name == 'utf-8':
        raise unittest.SkipTest('Native UTF-8 cannot distinguish the decoding fallback')
    for codepoint in range(0xA1, 0xFFFF):
        character = chr(codepoint)
        if not character.isalpha():
            continue
        name = 'native_' + character
        try:
            encoded = name.encode(encoding)
            if encoded.decode(encoding) != name:
                continue
        except UnicodeError:
            continue
        try:
            encoded.decode('utf-8')
        except UnicodeDecodeError:
            return name
    raise unittest.SkipTest('Native codec has no suitable non-UTF-8 fixture name')


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.documents = self.base / 'Redirected Documents'
        self.public_documents = self.base / 'Public Documents'
        self.documents.mkdir()
        self.public_documents.mkdir()
        self.ini = self.public_documents / 'Tencent' / 'QQ' / 'UserDataInfo.ini'
        try:
            self.storage = importlib.import_module('lib.qq_storage')
        except ImportError:
            self.fail('Storage discovery is not implemented')
        self.document_patch = patch.object(self.storage, 'get_documents_path',
                                           return_value=str(self.documents))
        self.public_patch = patch.object(self.storage, 'get_public_documents_path',
                                         return_value=str(self.public_documents))
        self.document_patch.start()
        self.public_patch.start()
        self.addCleanup(self.document_patch.stop)
        self.addCleanup(self.public_patch.stop)

    def mkdir(self, relative):
        directory = self.base / relative
        directory.mkdir(parents=True, exist_ok=True)
        return directory

    def write_ini(self, body, encoding='utf-8-sig'):
        self.ini.parent.mkdir(parents=True, exist_ok=True)
        self.ini.write_bytes(body.encode(encoding))

    def test_redirected_default_and_coexisting_editions(self):
        account = self.documents / 'Tencent Files' / '12345'
        (account / 'nt_qq' / 'nt_data' / 'Pic').mkdir(parents=True)
        (account / 'nt_qq' / 'nt_data' / 'Video').mkdir()
        (account / 'Image' / 'Group2').mkdir(parents=True)
        result = self.storage.discover_sources('12345')
        self.assertEqual([s.edition for s in result.sources], ['ntqq', 'legacy'])
        self.assertEqual([t.category for t in result.sources[0].targets], ['image', 'video'])
        self.assertEqual(result.sources[0].account_root, str(account))
        self.assertTrue(any('empty' in reason.lower() for reason in result.diagnostics))

    def test_extra_root_keeps_default_and_deduplicates_sources_with_provenance(self):
        root = self.mkdir('custom')
        pic = self.mkdir('custom/12345/nt_qq/nt_data/Pic')
        self.mkdir('Redirected Documents/Tencent Files/12345/nt_qq/nt_data/Video')
        self.write_ini('[UserDataSet]\nUserDataSavePathType=2\nUserDataSavePath={}\n'.format(root))
        result = self.storage.discover_sources('12345', roots=[str(root), str(root / '.')])
        self.assertEqual(len(result.sources), 2)
        custom = next(s for s in result.sources if s.targets[0].root == str(pic))
        self.assertGreaterEqual(len(custom.discovered_from), 2)
        self.assertTrue(all(isinstance(t.root, str) for s in result.sources for t in s.targets))

    def test_ini_encodings_and_environment_variables(self):
        root = self.mkdir('custom')
        pic = self.mkdir('custom/12345/nt_qq/nt_data/Pic')
        native_encoding = 'mbcs' if os.name == 'nt' else 'cp1252'
        for encoding in ('utf-8-sig', 'utf-16', native_encoding):
            with self.subTest(encoding=encoding):
                self.write_ini('; café\n[UserDataSet]\nUserDataSavePathType=2\n'
                               'UserDataSavePath=%QQ_STORAGE_TEST%\n', encoding)
                with patch.dict(os.environ, {'QQ_STORAGE_TEST': str(root)}), \
                        patch('locale.getpreferredencoding', return_value='cp1252'):
                    result = self.storage.discover_sources('12345')
                self.assertEqual(result.sources[0].targets[0].root, str(pic))

    def test_invalid_ini_retains_default_and_readable_diagnostics(self):
        self.mkdir('Redirected Documents/Tencent Files/12345/nt_qq/nt_data/Pic')
        for body, keyword in (
            ('[UserDataSet]\nUserDataSavePathType=2\nUserDataSavePath=relative/path', 'relative'),
            ('[UserDataSet]\nUserDataSavePathType=99\nUserDataSavePath=C:\\missing', 'type'),
            ('[broken', 'ini'),
            ('[UserDataSet]\nUserDataSavePathType=2\nUserDataSavePath=', 'path'),
        ):
            with self.subTest(body=body):
                self.write_ini(body)
                result = self.storage.discover_sources('12345')
                self.assertEqual(len(result.sources), 1)
                self.assertTrue(any(keyword in d.lower() for d in result.diagnostics))

    def test_explicit_ini_path_and_type_one_keep_default(self):
        self.mkdir('Redirected Documents/Tencent Files/12345/nt_qq/nt_data/Pic')
        chosen = self.base / 'chosen.ini'
        chosen.write_text('[UserDataSet]\nUserDataSavePathType=1\n', encoding='utf-8')
        result = self.storage.discover_sources('12345', ini_path=str(chosen))
        self.assertEqual(len(result.sources), 1)

    def test_type_one_retains_existing_configured_path_as_a_candidate(self):
        root = self.mkdir('custom')
        self.mkdir('custom/12345/nt_qq/nt_data/Video')
        self.mkdir('Redirected Documents/Tencent Files/12345/nt_qq/nt_data/Pic')
        self.write_ini('[UserDataSet]\nUserDataSavePathType=1\n'
                       'UserDataSavePath={}\n'.format(root))
        result = self.storage.discover_sources('12345')
        self.assertEqual([s.targets[0].category for s in result.sources], ['video', 'image'])

    def test_stale_and_unreadable_ini_paths_keep_default_candidate(self):
        self.mkdir('Redirected Documents/Tencent Files/12345/nt_qq/nt_data/Pic')
        self.ini.parent.mkdir(parents=True)
        for content in (b'\xff\xfe\x00',
                        ('[UserDataSet]\nUserDataSavePathType=2\nUserDataSavePath={}\n'
                         .format(self.base / 'missing')).encode('utf-8')):
            with self.subTest(content=content):
                self.ini.write_bytes(content)
                result = self.storage.discover_sources('12345')
                self.assertEqual(len(result.sources), 1)
                self.assertTrue(result.diagnostics)

    def test_invalid_account_never_enters_path_discovery(self):
        for account in ('', '../12345', '123/45', '１２３４５', '12345 ', 12345, None):
            with self.subTest(account=account):
                result = self.storage.discover_sources(account, roots=[str(self.base)])
                self.assertEqual(result.sources, [])
                self.assertTrue(result.diagnostics)

    def test_manual_root_returns_only_direct_accounts_and_both_editions(self):
        root = self.mkdir('custom')
        self.mkdir('custom/12345/nt_qq/nt_data/Pic')
        self.mkdir('custom/12345/Image/Group2')
        self.mkdir('custom/67890/nt_qq/nt_data/Video')
        self.mkdir('custom/shared/nt_qq/nt_data/Pic')
        self.mkdir('custom/nested/99999/nt_qq/nt_data/Pic')
        result = self.storage.resolve_selection(str(root))
        self.assertEqual([(s.account, s.edition) for s in result.sources],
                         [('12345', 'ntqq'), ('12345', 'legacy'), ('67890', 'ntqq')])

    def test_numeric_container_falls_back_to_direct_account_enumeration(self):
        root = self.mkdir('2026')
        pic = self.mkdir('2026/12345/nt_qq/nt_data/Pic')
        self.mkdir('2026/12345/Image/Group2')
        self.mkdir('2026/67890/nt_qq/nt_data/Video')
        self.mkdir('2026/nested/99999/nt_qq/nt_data/Pic')
        result = self.storage.resolve_selection(str(root))
        self.assertEqual([(s.account, s.edition) for s in result.sources],
                         [('12345', 'ntqq'), ('12345', 'legacy'), ('67890', 'ntqq')])
        self.assertEqual(result.sources[0].targets[0].root, str(pic))

    @unittest.skipUnless(os.name == 'nt', 'Windows native ANSI codec test')
    def test_windows_native_ini_with_nonascii_path_in_utf8_subprocess(self):
        name = _native_fixture_name('mbcs')
        root = self.mkdir(name)
        pic = self.mkdir(name + '/12345/nt_qq/nt_data/Pic')
        self.write_ini('[UserDataSet]\nUserDataSavePathType=2\n'
                       'UserDataSavePath={}\n'.format(root), 'mbcs')
        script = '''
import ctypes
import json
import locale
import sys
from unittest.mock import patch
from lib.qq_storage import discover_sources
with patch('lib.qq_storage.get_documents_path', return_value=sys.argv[1]):
    result = discover_sources('12345', ini_path=sys.argv[2])
print(json.dumps({'utf8_mode': sys.flags.utf8_mode,
                  'preferred_encoding': locale.getpreferredencoding(False),
                  'windows_acp': ctypes.windll.kernel32.GetACP(),
                  'targets': [t.root for s in result.sources for t in s.targets],
                  'diagnostics': result.diagnostics}))
'''
        completed = subprocess.run([sys.executable, '-X', 'utf8', '-c', script,
                                    str(self.documents), str(self.ini)],
                                   capture_output=True, encoding='utf-8')
        self.assertEqual(completed.returncode, 0, completed.stderr)
        result = json.loads(completed.stdout)
        self.assertEqual(result['utf8_mode'], 1)
        self.assertEqual(result['targets'], [str(pic)], result)

    @unittest.skipUnless(os.name == 'nt', 'Windows extended-length aliases')
    def test_extended_drive_aliases_merge_sources_and_keep_all_origins(self):
        root = self.mkdir('custom')
        pic = self.mkdir('custom/12345/nt_qq/nt_data/Pic')
        extended = '\\\\?\\' + str(root)
        for roots in ([str(root), extended], [extended, str(root)]):
            with self.subTest(roots=roots):
                result = self.storage.discover_sources('12345', roots=roots)
                self.assertEqual(len(result.sources), 1)
                source = result.sources[0]
                self.assertEqual(len(source.discovered_from), 2)
                self.assertIn('user-selected root: {}'.format(root), source.discovered_from)
                self.assertIn('user-selected root: {}'.format(extended), source.discovered_from)
                expected_pic = str(pic) if roots[0] == str(root) else '\\\\?\\' + str(pic)
                self.assertEqual(source.targets[0].root, expected_pic)

    @unittest.skipUnless(os.name == 'nt', 'Windows extended-length UNC aliases')
    def test_extended_unc_alias_key_matches_ordinary_unc_without_resolving(self):
        self.assertEqual(self.storage._key('\\\\?\\UNC\\server\\share\\Chats'),
                         self.storage._key('\\\\server\\share\\Chats'))

    def test_manual_parent_selection_finds_only_media_targets(self):
        account = self.mkdir('custom/12345')
        pic = self.mkdir('custom/12345/nt_qq/nt_data/Pic')
        video = self.mkdir('custom/12345/nt_qq/nt_data/Video')
        self.mkdir('custom/12345/nt_qq/nt_data/File')
        self.mkdir('custom/12345/nt_qq/nt_data/Emoji/personal_emoji')
        for selected in (account, account / 'nt_qq', account / 'nt_qq' / 'nt_data'):
            with self.subTest(selected=str(selected)):
                result = self.storage.resolve_selection(str(selected))
                self.assertEqual([t.root for t in result.sources[0].targets], [str(pic), str(video)])

    def test_manual_local_scope_remains_exact_and_tracks_category_root(self):
        category = self.mkdir('custom/12345/nt_qq/nt_data/Video')
        month = self.mkdir('custom/12345/nt_qq/nt_data/Video/2026-12')
        original = self.mkdir('custom/12345/nt_qq/nt_data/Video/2026-12/Ori')
        thumb = self.mkdir('custom/12345/nt_qq/nt_data/Video/2026-12/Thumb')
        self.mkdir('custom/12345/nt_qq/nt_data/Pic')
        for selected in (category, month, original, thumb):
            with self.subTest(selected=str(selected)):
                result = self.storage.resolve_selection(str(selected))
                self.assertEqual(len(result.sources), 1)
                self.assertEqual(len(result.sources[0].targets), 1)
                target = result.sources[0].targets[0]
                self.assertEqual((target.root, target.category_root, target.category, target.layout),
                                 (str(selected), str(category), 'video', 'ntqq'))

    def test_direct_legacy_selection_preserves_legacy_target(self):
        group = self.mkdir('custom/12345/Image/Group2')
        result = self.storage.resolve_selection(str(group))
        target = result.sources[0].targets[0]
        self.assertEqual((target.root, target.category_root, target.category, target.layout),
                         (str(group), str(group), 'legacy_image', 'legacy'))

    def test_unrecognized_protected_and_temporary_paths_are_rejected(self):
        for relative in ('custom/12345/nt_qq/nt_data/File',
                         'custom/12345/nt_qq/nt_db',
                         'custom/12345/nt_qq/nt_data/Emoji/personal_emoji',
                         'custom/12345/nt_qq/nt_data/Pic/2026-12/OriTemp',
                         'custom/12345/nt_qq/nt_data/Pic/2026-12/ThumbTemp',
                         'custom/12345/nt_qq/nt_data/Pic/2026-13',
                         'unrelated/Pic/2026-12/Ori'):
            with self.subTest(relative=relative):
                result = self.storage.resolve_selection(str(self.mkdir(relative)))
                self.assertEqual(result.sources, [])
                self.assertTrue(result.diagnostics)

    def test_missing_selection_reports_failure(self):
        result = self.storage.resolve_selection(str(self.base / 'missing'))
        self.assertEqual(result.sources, [])
        self.assertTrue(result.diagnostics)

    def test_junction_at_category_or_ancestor_is_rejected(self):
        if os.name != 'nt':
            self.skipTest('Windows junction test')
        real = self.mkdir('real')
        parent = self.mkdir('custom/12345/nt_qq/nt_data')
        link = parent / 'Pic'
        created = subprocess.run(['cmd', '/c', 'mklink', '/J', str(link), str(real)],
                                 capture_output=True)
        self.assertEqual(created.returncode, 0, created.stderr)
        self.addCleanup(lambda: os.rmdir(str(link)) if link.exists() else None)
        self.assertEqual(self.storage.resolve_selection(str(link)).sources, [])
        self.assertEqual(self.storage.discover_sources('12345', roots=[str(self.base / 'custom')]).sources, [])
        (real / '2026-12' / 'Ori').mkdir(parents=True)
        self.assertEqual(self.storage.resolve_selection(str(link / '2026-12' / 'Ori')).sources, [])

    def test_permission_error_returns_diagnostic_instead_of_crashing(self):
        root = self.mkdir('custom')
        with patch('os.scandir', side_effect=PermissionError('access denied')):
            result = self.storage.resolve_selection(str(root))
        self.assertEqual(result.sources, [])
        self.assertTrue(any('denied' in d.lower() for d in result.diagnostics))

    def test_protected_selection_cannot_be_reinterpreted_as_an_account_root(self):
        for relative in ('custom/12345/nt_qq/nt_data/File',
                         'custom/12345/nt_qq/nt_data/Pic/2026-12/OriTemp',
                         'custom/12345/nt_qq/nt_data/Pic/2026-12/ThumbTemp'):
            with self.subTest(relative=relative):
                selected = self.mkdir(relative)
                (selected / '99999' / 'nt_qq' / 'nt_data' / 'Pic').mkdir(parents=True)
                self.assertEqual(self.storage.resolve_selection(str(selected)).sources, [])

    def test_invalid_selection_values_produce_diagnostics(self):
        for selected in ('', None, 'bad\x00path'):
            with self.subTest(selected=selected):
                result = self.storage.resolve_selection(selected)
                self.assertEqual(result.sources, [])
                self.assertTrue(result.diagnostics)

    def test_invalid_candidate_root_does_not_break_default_discovery(self):
        self.mkdir('Redirected Documents/Tencent Files/12345/nt_qq/nt_data/Pic')
        result = self.storage.discover_sources('12345', roots=['bad\x00path'])
        self.assertEqual(len(result.sources), 1)
        self.assertTrue(result.diagnostics)


class KnownFolderTests(unittest.TestCase):
    def test_native_fixture_name_roundtrips_in_western_and_chinese_codepages(self):
        choose_name = globals().get('_native_fixture_name')
        self.assertIsNotNone(choose_name, 'Portable native fixture selector is missing')
        for encoding in ('cp1252', 'cp936'):
            with self.subTest(encoding=encoding):
                name = choose_name(encoding)
                self.assertTrue(any(ord(char) > 127 for char in name))
                encoded = name.encode(encoding)
                self.assertEqual(encoded.decode(encoding), name)
                with self.assertRaises(UnicodeDecodeError):
                    encoded.decode('utf-8')

    def test_native_fixture_skips_when_native_codec_is_utf8(self):
        choose_name = globals().get('_native_fixture_name')
        self.assertIsNotNone(choose_name, 'Portable native fixture selector is missing')
        with self.assertRaises(unittest.SkipTest):
            choose_name('utf-8')

    def test_platform_folder_functions_return_absolute_directory_paths(self):
        from lib.qq_storage import get_documents_path, get_public_documents_path
        for directory in (get_documents_path(), get_public_documents_path()):
            self.assertIsInstance(directory, str)
            self.assertTrue(os.path.isabs(directory))
            if os.name == 'nt':
                self.assertTrue(os.path.isdir(directory))
