from pathlib import Path
import tempfile
import threading
import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from lib.QQCleanerApp import QQCleanerApp
from lib.media_types import DataSource, DiscoveryResult, MediaFile, ScanResult, ScanTarget


def media(path, category='image', role='original', month=3, size=12):
    return MediaFile(str(path), str(Path(path).parent), category, role, size,
                     123, (1, 2), 2026, month, '2026-03', None)


class NTQQAppTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.app = QQCleanerApp(self.root)
        self.root.update_idletasks()

    def tearDown(self):
        self.root.update_idletasks()
        self.root.destroy()

    def source(self, root, categories=('image', 'video'), account='12345'):
        targets = [ScanTarget(str(Path(root) / ('Pic' if c == 'image' else 'Video')),
                              c, 'ntqq', str(Path(root) / ('Pic' if c == 'image' else 'Video')))
                   for c in categories]
        return DataSource(account, 'ntqq', str(root), ['manual'], targets)

    def legacy_source(self, root, account='12345'):
        target = ScanTarget(str(Path(root) / 'Image' / 'Group2'), 'legacy_image',
                            'legacy', str(Path(root) / 'Image' / 'Group2'))
        return DataSource(account, 'legacy', str(root), ['manual'], [target])

    def test_multiple_sources_auto_selects_first_legacy_and_keeps_all_choices(self):
        first = self.source('C:/first')
        legacy = self.legacy_source('C:/legacy')
        second_legacy = self.legacy_source('D:/legacy')
        with patch('lib.QQCleanerApp.QQNumberDialog', return_value=SimpleNamespace(result='12345')), \
                patch('lib.qq_storage.discover_sources',
                      return_value=DiscoveryResult([first, legacy, second_legacy], [])):
            self.app.auto_select_folder()
        self.assertEqual(self.app.selected_source, legacy)
        self.assertEqual(len(self.app.source_selector['values']), 3)
        self.assertEqual(self.app.source_selector.current(), 1)
        self.assertEqual(self.app.status_label.cget('text'),
                         '发现 3 个数据源，已自动选择旧版 Group2')
        self.app.source_selector.current(0)
        self.app.on_source_changed()
        self.assertEqual(self.app.selected_source, first)
        self.app.media_files = {'old': media('old')}
        self.app.rebuild_file_data()
        self.app.source_selector.current(2)
        self.app.on_source_changed()
        self.assertEqual(self.app.media_files, {})
        self.assertEqual(self.app.file_data, {})

    def test_multiple_ntqq_sources_auto_selects_first_and_reports_edition_in_english(self):
        first, second = self.source('C:/first'), self.source('D:/second')
        self.app.set_language('en')
        with patch('lib.QQCleanerApp.QQNumberDialog', return_value=SimpleNamespace(result='12345')), \
                patch('lib.qq_storage.discover_sources', return_value=DiscoveryResult([first, second], [])):
            self.app.auto_select_folder()
        self.assertEqual(self.app.selected_source, first)
        self.assertEqual(self.app.source_selector.current(), 0)
        self.assertEqual(len(self.app.source_selector['values']), 2)
        self.assertEqual(self.app.status_label.cget('text'),
                         'Found 2 data sources. Automatically selected NTQQ.')

    def test_same_account_sources_can_be_compared_before_selecting(self):
        first = self.source('C:/default/12345')._replace(discovered_from=['default Documents directory'])
        second = self.source('D:/custom/12345')._replace(discovered_from=['INI: C:/Public/UserDataInfo.ini'])
        self.app.apply_discovery(DiscoveryResult([first, second], []))
        self.assertIsNone(self.app.selected_source)
        self.app.source_details_button.invoke()
        details = next(widget for widget in self.root.winfo_children() if isinstance(widget, tk.Toplevel))
        def text_in(widget):
            if isinstance(widget, tk.Text):
                return widget.get('1.0', 'end')
            return ''.join(text_in(child) for child in widget.winfo_children())
        text = text_in(details)
        for source in (first, second):
            self.assertIn(source.account_root, text)
            self.assertIn(source.discovered_from[0], text)
        self.assertIn('NTQQ', text)
        self.assertIn('12345', text)
        self.assertIsNone(self.app.selected_source)
        details.destroy()

    def test_manual_selection_with_multiple_sources_keeps_explicit_choice(self):
        first, legacy = self.source('C:/first'), self.legacy_source('C:/legacy')
        with patch('lib.qq_storage.resolve_selection', return_value=DiscoveryResult([first, legacy], [])):
            self.app.set_folder_path('C:/')
        self.assertIsNone(self.app.selected_source)
        self.assertEqual(self.app.source_selector.current(), -1)
        self.assertEqual(str(self.app.scan_button.cget('state')), 'disabled')
        self.assertEqual(self.app.status_label.cget('text'), self.app._('status_choose_source', 2))

    def test_partial_pic_target_stays_local_and_category_change_invalidates_scan(self):
        target = ScanTarget('C:/account/nt_qq/nt_data/Pic/2026-03/Ori', 'image',
                            'ntqq', 'C:/account/nt_qq/nt_data/Pic')
        source = DataSource('12345', 'ntqq', 'C:/account', ['manual'], [target])
        self.app.apply_discovery(DiscoveryResult([source], []))
        self.assertEqual(self.app.active_targets(), (target,))
        self.assertEqual(str(self.app.video_checkbox.cget('state')), 'disabled')
        self.app.media_files = {'old': media('old')}
        self.app.rebuild_file_data()
        self.app.include_images.set(False)
        self.app.on_categories_changed()
        self.assertEqual(self.app.active_targets(), ())
        self.assertEqual(self.app.media_files, {})
        self.assertEqual(str(self.app.scan_button.cget('state')), 'disabled')

    def test_auto_discovery_accepts_ascii_account_and_rejects_unicode_digits(self):
        source = self.source('C:/account')
        with patch('lib.QQCleanerApp.QQNumberDialog', return_value=SimpleNamespace(result='12345')), \
                patch('lib.qq_storage.discover_sources', return_value=DiscoveryResult([source], [])):
            self.app.auto_select_folder()
        self.assertEqual(self.app.selected_source, source)
        self.assertEqual(self.app.status_label.cget('text'),
                         self.app._('status_folder_selected', ', '.join(target.root for target in source.targets)))
        with patch('lib.QQCleanerApp.QQNumberDialog', return_value=SimpleNamespace(result='１２３')), \
                patch('lib.qq_storage.discover_sources') as discover, \
                patch('lib.QQCleanerApp.messagebox.showerror'):
            self.app.auto_select_folder()
        discover.assert_not_called()

    def test_auto_discovery_reuses_selected_data_root_for_another_account(self):
        source = self.source('C:/custom/12345')
        self.app.apply_discovery(DiscoveryResult([source], []))
        with patch('lib.QQCleanerApp.QQNumberDialog', return_value=SimpleNamespace(result='67890')), \
                patch('lib.qq_storage.discover_sources', return_value=DiscoveryResult([source], [])) as discover:
            self.app.auto_select_folder()
        self.assertEqual(discover.call_args.kwargs['roots'], [str(Path('C:/custom'))])

    def test_real_tk_temp_ntqq_scan_and_confirmed_delete_preserve_other_media(self):
        from PIL import Image
        from lib.ConfirmationDialog import ConfirmationDialog
        with tempfile.TemporaryDirectory() as directory:
            data_root = Path(directory) / '12345' / 'nt_qq' / 'nt_data'
            image_path = data_root / 'Pic' / '2026-03' / 'Ori' / 'image.png'
            other = data_root / 'File' / 'keep.txt'
            image_path.parent.mkdir(parents=True)
            other.parent.mkdir(parents=True)
            other.write_text('keep', encoding='utf-8')
            with Image.new('RGB', (4, 4)) as image:
                image.save(str(image_path))
            self.app.set_folder_path(str(data_root))
            self.app.start_scan()

            def wait_for(predicate):
                timed_out = []
                timer = self.root.after(5000, lambda: (timed_out.append(True), self.root.quit()))
                def check():
                    if predicate():
                        self.root.quit()
                    else:
                        self.root.after(10, check)
                self.root.after(10, check)
                self.root.mainloop()
                self.root.after_cancel(timer)
                self.assertFalse(timed_out)

            wait_for(lambda: not self.app._operation_active)
            self.assertEqual(set(self.app.media_files), {str(image_path)})
            record = self.app.media_files[str(image_path)]
            self.app._context_month = (record.year, record.month)

            class AutoConfirm(ConfirmationDialog):
                def __init__(dialog, *args, **kwargs):
                    super().__init__(*args, **kwargs)
                    dialog.top.after(30, dialog.confirm)

            with patch('lib.QQCleanerApp.ConfirmationDialog', AutoConfirm):
                self.app.tree_delete_month()
            wait_for(lambda: not self.app._operation_active)
            self.assertFalse(image_path.exists())
            self.assertEqual(other.read_text(encoding='utf-8'), 'keep')
            self.assertEqual(self.app.media_files, {})

    def test_scan_button_never_deletes_media_or_reports_deletion(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as directory:
            data_root = Path(directory) / '12345' / 'nt_qq' / 'nt_data'
            image_paths = [data_root / 'Pic' / '2026-03' / 'Ori' / '{}.png'.format(i)
                           for i in range(20)]
            for image_path in image_paths:
                image_path.parent.mkdir(parents=True, exist_ok=True)
                with Image.new('RGB', (4, 4)) as image:
                    image.save(str(image_path))
            errors = []
            self.root.report_callback_exception = lambda *args: errors.append(args)
            with patch('lib.QQCleanerApp.messagebox.showerror') as showerror:
                self.app.set_folder_path(str(data_root))
                self.app.scan_button.invoke()

                timed_out = []
                timer = self.root.after(5000, lambda: (timed_out.append(True), self.root.quit()))
                def check():
                    if not self.app._operation_active:
                        self.root.quit()
                    else:
                        self.root.after(10, check)
                self.root.after(10, check)
                self.root.mainloop()
                self.root.after_cancel(timer)

            self.assertFalse(timed_out)
            self.assertEqual(len(self.app.media_files), 20)
            self.assertTrue(all(path.is_file() for path in image_paths))
            self.assertEqual(errors, [])
            showerror.assert_not_called()
            self.assertNotIn('Deletion complete', self.app.status_label.cget('text'))

    def test_scan_worker_only_posts_queue_events_and_main_thread_applies_errors(self):
        target = self.source('C:/account').targets[0]
        self.app.apply_discovery(DiscoveryResult([self.source('C:/account')], []))
        record = media('C:/account/Pic/photo.jpg')
        result = ScanResult([record], {'unknown': 2}, ['permission denied'])
        with patch('lib.media_scan.scan_targets', return_value=result), \
                patch.object(self.root, 'after', side_effect=AssertionError('worker accessed Tk')):
            worker = threading.Thread(target=self.app.scan_thread, args=((target,), self.app._scan_generation))
            worker.start()
            worker.join(3)
            self.assertFalse(worker.is_alive())
        self.assertEqual(self.app.media_files, {})
        self.app._poll_events()
        self.assertEqual(list(self.app.media_files), [record.path])
        self.assertIn('permission denied', self.app.status_label.cget('text'))
        self.assertIn('2', self.app.status_label.cget('text'))

    def test_stale_scan_result_is_discarded_after_scope_change(self):
        self.app.apply_discovery(DiscoveryResult([self.source('C:/account')], []))
        generation = self.app._scan_generation
        self.app.invalidate_results()
        self.app._events.put(('scan_done', generation, ScanResult([media('old')], {}, [])))
        self.app._poll_events()
        self.assertEqual(self.app.media_files, {})

    def test_month_statistics_count_originals_and_thumbnails_separately(self):
        records = [media('image'), media('video', 'video'),
                   media('thumb', 'video', 'thumbnail')]
        self.app.media_files = {r.path: r for r in records}
        self.app.rebuild_file_data()
        data = self.app.file_data[2026][3]
        self.assertEqual(data['paths'], ['image', 'video', 'thumb'])
        self.assertEqual((data['images'], data['videos'], data['thumbnails'], data['size']), (1, 1, 1, 36))

    def test_confirmation_freezes_records_before_modal_and_worker_receives_same_snapshots(self):
        original = media('image.jpg')
        replacement = original._replace(size=999, mtime_ns=456)
        self.app.media_files = {original.path: original}
        self.app.rebuild_file_data()
        self.app._context_month = (2026, 3)
        captured = []

        class Dialog:
            def __init__(dialog, *args, **kwargs):
                dialog.top, dialog.confirmed = object(), True
                captured.extend(args[4])

        def wait(_):
            self.assertTrue(self.app._operation_active)
            self.app.media_files[original.path] = replacement

        with patch('lib.QQCleanerApp.ConfirmationDialog', Dialog), \
                patch.object(self.root, 'wait_window', side_effect=wait), \
                patch('lib.QQCleanerApp.threading.Thread') as worker:
            self.app.tree_delete_month()
        self.assertEqual(captured, [original.path])
        self.assertEqual(worker.call_args.kwargs['args'][0], [original])

    def test_execute_deletion_does_not_rebuild_confirmed_snapshots(self):
        record = media('image.jpg')
        frozen = [record]
        self.app.media_files = {record.path: record._replace(size=999)}
        with patch('lib.media_scan.delete_media_files') as delete:
            self.app.execute_deletion(frozen)
        self.assertIs(delete.call_args.args[0], frozen)

    def test_record_backed_app_rejects_paths_at_execution_boundary(self):
        self.app.media_files = {'image.jpg': media('image.jpg')}
        with self.assertRaises(ValueError):
            self.app.execute_deletion(['image.jpg'])

    def test_month_and_cutoff_deletion_pass_exact_selected_paths_to_builder(self):
        self.app.file_data = {2026: {4: {'paths': ['april'], 'size': 12},
                                    3: {'paths': ['march'], 'size': 12},
                                    2: {'paths': ['february'], 'size': 12}}}
        selections = []
        self.app.get_deletion_records = lambda paths: selections.append(list(paths)) or []
        self.app._context_month = (2026, 3)
        self.app.tree_delete_month()
        self.app.year_spinbox.delete(0, 'end'); self.app.year_spinbox.insert(0, '2026')
        self.app.month_spinbox.delete(0, 'end'); self.app.month_spinbox.insert(0, '3')
        self.app.start_delete()
        self.assertEqual(selections, [['march'], ['march', 'february']])

    def test_viewer_refresh_rebuilds_category_counts_from_surviving_media_records(self):
        image, video = media('image'), media('video', 'video')
        self.app.media_files = {r.path: r for r in (image, video)}
        self.app.rebuild_file_data()
        self.app.media_files.pop(video.path)
        self.app.update_treeview()
        self.assertEqual(self.app.file_data[2026][3]['videos'], 0)
        self.assertEqual(self.app.file_data[2026][3]['paths'], ['image'])

    def test_close_during_operation_defers_destroy_until_completion_callback_returns(self):
        self.app.set_operation_active(True)
        self.app._request_close()
        self.assertTrue(self.root.winfo_exists())
        with patch.object(self.app, '_destroy_root') as destroy:
            self.app.set_operation_active(False)
            destroy.assert_not_called()
            self.root.update_idletasks()
            destroy.assert_called_once()

    def test_operation_reactivation_cancels_pending_idle_close(self):
        self.app.set_operation_active(True)
        self.app._request_close()
        self.app.set_operation_active(False)
        self.assertIsNotNone(self.app._close_id)
        self.app._deletion_active = True
        self.app.set_operation_active(True)
        with patch.object(self.root, 'destroy') as destroy:
            self.root.update_idletasks()
            destroy.assert_not_called()
        self.assertIsNone(self.app._close_id)
        self.assertFalse(self.app._closed)
        self.assertTrue(self.app._operation_active)

    def test_destroy_callback_rechecks_both_active_guards(self):
        for operation, deletion in ((True, False), (False, True)):
            with self.subTest(operation=operation, deletion=deletion):
                self.app._operation_active = operation
                self.app._deletion_active = deletion
                with patch.object(self.root, 'destroy') as destroy:
                    self.app._destroy_root()
                    destroy.assert_not_called()
                self.assertFalse(self.app._closed)
        self.app._operation_active = self.app._deletion_active = False

    def test_summary_is_localized_and_uses_frozen_sizes(self):
        self.app.apply_discovery(DiscoveryResult([self.source('C:/account')], []))
        records = [media('image', size=1024 * 1024),
                   media('video', 'video', size=2 * 1024 * 1024),
                   media('thumb', 'video', 'thumbnail', size=512 * 1024)]
        for lang, expected in [('zh', '文字消息'), ('en', 'text messages')]:
            self.app.lang = lang
            summary = self.app.deletion_summary(records)
            self.assertIn('12345', summary)
            self.assertIn('3.50 MB', summary)
            self.assertIn(expected, summary)

    def test_viewer_operation_freezes_scope_controls_and_restores_category_availability(self):
        self.app.apply_discovery(DiscoveryResult([self.source('C:/account', ('image',))], []))
        self.app.set_operation_active(True)
        for widget in (self.app.source_selector, self.app.image_checkbox,
                       self.app.video_checkbox, self.app.select_folder_button, self.app.auto_select_button):
            self.assertEqual(str(widget.cget('state')), 'disabled')
        self.app.set_operation_active(False)
        self.assertEqual(str(self.app.image_checkbox.cget('state')), 'normal')
        self.assertEqual(str(self.app.video_checkbox.cget('state')), 'disabled')

    def test_partial_delete_retains_original_failed_snapshot_and_rebuilds_totals(self):
        from lib.media_types import DeletionResult
        first, second = media('gone'), media('keep', 'video', size=20)
        self.app.media_files = {r.path: r for r in (first, second)}
        self.app.rebuild_file_data()
        self.app.finish_delete(DeletionResult(['gone'], ['keep']))
        self.assertIs(self.app.media_files['keep'], second)
        self.assertEqual(self.app.file_data[2026][3]['size'], 20)
        self.assertEqual(self.app.file_data[2026][3]['videos'], 1)


if __name__ == '__main__':
    unittest.main()
