import os
import tempfile
import unittest
from unittest.mock import patch

from lib.ThumbnailViewerWindow import delete_paths, DeletionResult, ThumbnailViewerWindow


class ThumbnailDeletionTests(unittest.TestCase):
    def test_viewer_delete_controls_remain_visible_at_minimum_width(self):
        import tkinter as tk
        from lib.i18n import I18N_STRINGS
        root = tk.Tk()
        app = type('App', (), {'_': lambda self, key, *args: I18N_STRINGS['en'][key].format(*args)})()
        try:
            with patch.object(ThumbnailViewerWindow, 'load_image_data'):
                viewer = ThumbnailViewerWindow(root, app, [], 2026, 3)
            viewer.top.geometry('800x600')
            viewer.status_label.config(text='Deleting... (1000/1000)')
            root.update_idletasks()
            root.update()
            self.assertTrue(viewer.delete_button.winfo_ismapped())
            self.assertTrue(viewer.selection_label.winfo_ismapped())
            self.assertTrue(viewer.status_label.winfo_ismapped())
            self.assertTrue(viewer.delete_progress.winfo_ismapped())
            viewer.top.destroy()
        finally:
            root.destroy()

    def test_progress_updates_are_throttled(self):
        from lib.ThumbnailViewerWindow import delete_paths
        with tempfile.TemporaryDirectory() as directory:
            paths = []
            for index in range(1001):
                path = os.path.join(directory, '{}.jpg'.format(index))
                with open(path, 'w') as image:
                    image.write('x')
                paths.append(path)
            updates = []
            delete_paths(paths, lambda current, total: updates.append((current, total)))
            self.assertLessEqual(len(updates), 101)
            self.assertEqual(updates[-1], (1001, 1001))

    def test_empty_month_groups_are_removed_after_delete(self):
        from lib.QQCleanerApp import QQCleanerApp
        with tempfile.TemporaryDirectory() as directory:
            gone = os.path.join(directory, 'gone.jpg')
            keep = os.path.join(directory, 'keep.jpg')
            for path in (gone, keep):
                with open(path, 'w') as image:
                    image.write('x')
            app = _fake_app({2026: {3: {'paths': [gone], 'size': 1},
                                    2: {'paths': [keep], 'size': 1}},
                             2025: {12: {'paths': [gone], 'size': 1}}})
            app.finish_delete(DeletionResult([gone], []))
            self.assertEqual(app.file_data, {2026: {2: {'paths': [keep], 'size': 1}}})

    def test_delete_completion_clears_stale_progress_status(self):
        viewer = _viewer_for_finish([], [])
        viewer._finish_selected_deletion(DeletionResult([], []))
        self.assertEqual(viewer.status_label.last_config['text'], '')

    def test_viewer_removing_last_month_disables_main_delete_button(self):
        viewer = _viewer_for_finish([{'path': 'last.jpg'}], [])
        viewer.app.file_data[2026][3]['paths'] = ['last.jpg']
        viewer.app.file_data[2026][3]['size'] = 1
        viewer._finish_selected_deletion(DeletionResult(['last.jpg'], []))
        self.assertEqual(viewer.app.file_data, {})
        self.assertEqual(viewer.app.delete_button.last_config['state'], 'disabled')

    def test_main_delete_progress_sets_batch_maximum(self):
        app = _fake_app({})
        app.update_delete_progress(2, 9)
        self.assertEqual(app.progress.last_config, {'maximum': 9, 'value': 2})

    def test_confirmation_message_uses_real_english_app_formatter(self):
        from lib.ConfirmationDialog import confirmation_message
        from lib.QQCleanerApp import QQCleanerApp
        app = QQCleanerApp.__new__(QQCleanerApp)
        app.lang = 'en'
        message = confirmation_message(app, 2026, 3, 4, 'confirm_delete_month_msg')
        self.assertIn('2026-03', message)
        self.assertIn('4 files', message)

    def test_viewer_close_is_deferred_until_delete_completion(self):
        viewer = _viewer_for_finish([{'path': 'one.jpg'}], ['one.jpg'])
        calls = []
        viewer.top = _CloseTop(calls)
        viewer._deletion_active = True
        viewer._request_close()
        self.assertEqual(calls, [('withdraw',)])
        viewer._finish_selected_deletion(DeletionResult(['one.jpg'], []))
        self.assertEqual(calls[-1], ('destroy',))

    def test_viewer_deletion_sets_shared_guard_and_blocks_second_window(self):
        first = _viewer_for_finish([{'path': 'one.jpg'}], ['one.jpg'])
        second = _viewer_for_finish([{'path': 'two.jpg'}], ['two.jpg'])
        first.app = second.app = _fake_app({2026: {3: {'paths': ['one.jpg', 'two.jpg'], 'size': 2}}})
        with patch('lib.ThumbnailViewerWindow.threading.Thread') as thread, \
                patch('lib.ThumbnailViewerWindow.messagebox.askyesno', return_value=True):
            first._begin_deletion(['one.jpg'])
            self.assertTrue(first.app._deletion_active)
            first.app.start_delete()
            second.selected_paths = {'two.jpg'}
            second.delete_selected()
            thread.assert_called_once()

    def test_viewer_deletion_guard_is_released_after_success_and_failure(self):
        for result in (DeletionResult(['one.jpg'], []), DeletionResult([], ['one.jpg'])):
            viewer = _viewer_for_finish([{'path': 'one.jpg'}], ['one.jpg'])
            viewer.app._deletion_active = True
            viewer._deletion_active = True
            with patch('lib.ThumbnailViewerWindow.messagebox.showerror'):
                viewer._finish_selected_deletion(result)
            self.assertFalse(viewer.app._deletion_active)

    def test_main_completion_releases_shared_guard_after_success_and_failure(self):
        from lib.QQCleanerApp import QQCleanerApp
        for result in (DeletionResult(['gone.jpg'], []), DeletionResult([], ['kept.jpg'])):
            app = QQCleanerApp.__new__(QQCleanerApp)
            path = result.succeeded[0] if result.succeeded else result.failed[0]
            app.file_data = {2026: {3: {'paths': [path], 'size': 1}}}
            app._ = lambda key, *args: key.format(*args)
            app._deletion_active = True
            app.status_label = _Widget(); app.progress = _Widget()
            app.scan_button = _Widget(); app.delete_button = _Widget()
            app.update_treeview = lambda: None
            app.finish_delete(result)
            self.assertFalse(app._deletion_active)

    def test_main_delete_entry_points_reject_while_viewer_deletion_is_active(self):
        from lib.QQCleanerApp import QQCleanerApp
        app = QQCleanerApp.__new__(QQCleanerApp)
        app._deletion_active = True
        with patch('lib.QQCleanerApp.messagebox.showerror') as error:
            app.start_delete()
        error.assert_not_called()
        app._context_month = (2026, 3)
        with patch('lib.QQCleanerApp.ConfirmationDialog') as dialog:
            app.tree_delete_month()
        dialog.assert_not_called()

    def test_confirmed_month_delete_rechecks_guard_after_dialog(self):
        from lib.QQCleanerApp import QQCleanerApp
        app = _main_app_for_confirmed_delete(month_only=True)
        app.root = _WaitRoot(claim_guard=True, app=app)
        with patch('lib.QQCleanerApp.ConfirmationDialog', _ConfirmedDialog), \
                patch('lib.QQCleanerApp.threading.Thread') as thread:
            app.tree_delete_month()
        thread.assert_not_called()
        self.assertFalse(hasattr(app.delete_button, 'last_config'))

    def test_confirmed_range_delete_rechecks_guard_after_dialog(self):
        from lib.QQCleanerApp import QQCleanerApp
        app = _main_app_for_confirmed_delete(month_only=False)
        app.root = _WaitRoot(claim_guard=True, app=app)
        with patch('lib.QQCleanerApp.ConfirmationDialog', _ConfirmedDialog), \
                patch('lib.QQCleanerApp.threading.Thread') as thread:
            app.start_delete()
        thread.assert_not_called()
        self.assertFalse(hasattr(app.delete_button, 'last_config'))

    def test_deleting_last_page_clamps_to_previous_page(self):
        viewer = _viewer_for_finish([{'path': 'last.jpg'}], [])
        viewer.current_page = 2
        viewer.items_per_page = type('Var', (), {'get': lambda self: '1'})()
        viewer.all_images = [{'path': 'first.jpg'}, {'path': 'last.jpg'}]
        viewer.images_on_page = [{'path': 'last.jpg'}]
        viewer._finish_selected_deletion(DeletionResult(['last.jpg'], []))
        self.assertEqual(viewer.current_page, 1)

    def test_deleting_all_items_shows_valid_empty_page(self):
        viewer = _viewer_for_finish([{'path': 'one.jpg'}], [])
        viewer.current_page = 1
        viewer.items_per_page = type('Var', (), {'get': lambda self: '20'})()
        viewer.all_images = [{'path': 'one.jpg'}]
        viewer.images_on_page = list(viewer.all_images)
        viewer._finish_selected_deletion(DeletionResult(['one.jpg'], []))
        self.assertEqual((viewer.current_page, viewer.total_pages, viewer.images_on_page), (1, 1, []))

    def test_deletion_keeps_vacancy_in_page_group_and_trims_trailing_groups(self):
        viewer = _viewer_for_finish([{'path': p} for p in 'abcde'], [])
        viewer.items_per_page = type('Var', (), {'get': lambda self: '2'})()
        viewer.page_groups = [[{'path': 'a'}, {'path': 'b'}],
                              [{'path': 'c'}, {'path': 'd'}], [{'path': 'e'}]]
        viewer.current_page = 1
        viewer._finish_selected_deletion(DeletionResult(['a'], []))
        self.assertEqual([[x['path'] for x in group] for group in viewer.page_groups],
                         [['b'], ['c', 'd'], ['e']])
        viewer.page_groups = [[{'path': 'b'}], [], [{'path': 'e'}]]
        viewer._finish_selected_deletion(DeletionResult(['e'], []))
        self.assertEqual([[x['path'] for x in group] for group in viewer.page_groups], [['b']])

    def test_filtered_deletion_updates_source_without_backfilling_and_clear_does_not_restore(self):
        viewer = _viewer_for_finish([{'path': p} for p in 'abcde'], [])
        viewer.source_images = [{'path': p, 'category': 'image', 'role': 'original',
                                 'size': 1, 'time': ord(p)} for p in 'abcde']
        viewer.source_images.append({'path': 'hidden', 'category': 'video', 'role': 'original',
                                     'size': 2, 'time': 200})
        viewer.all_images = viewer._filter_items(viewer.source_images, 'image')
        viewer.page_groups = [viewer.all_images[:2], viewer.all_images[2:4], viewer.all_images[4:]]
        viewer.current_page = 1
        viewer.items_per_page = type('Var', (), {'get': lambda self: '2'})()
        viewer.sort_option = type('Var', (), {'get': lambda self: 'sort_time_asc'})()
        viewer.active_category = 'image'
        viewer.active_min_bytes = viewer.active_max_bytes = None
        viewer.selected_paths = {'a', 'b'}

        with patch('lib.ThumbnailViewerWindow.messagebox.showerror'):
            viewer._finish_selected_deletion(DeletionResult(['a'], ['b']))

        self.assertEqual([item['path'] for item in viewer.source_images], list('bcde') + ['hidden'])
        self.assertEqual(viewer.selected_paths, {'b'})
        self.assertEqual([[item['path'] for item in group] for group in viewer.page_groups],
                         [['b'], ['c', 'd'], ['e']])
        viewer.active_category = 'all'
        viewer._refresh_filtered_items()
        self.assertEqual([item['path'] for item in viewer.all_images], list('bcde') + ['hidden'])
        self.assertEqual([[item['path'] for item in group] for group in viewer.page_groups],
                         [['b', 'c'], ['d', 'e'], ['hidden']])

    def test_failed_deletion_stays_in_original_page_and_middle_group_is_retained(self):
        viewer = _viewer_for_finish([{'path': p} for p in 'abcd'], [])
        viewer.items_per_page = type('Var', (), {'get': lambda self: '2'})()
        viewer.page_groups = [[{'path': 'a'}, {'path': 'b'}], [], [{'path': 'd'}]]
        viewer.current_page = 3
        with patch('lib.ThumbnailViewerWindow.messagebox.showerror'):
            viewer._finish_selected_deletion(DeletionResult([], ['d']))
        self.assertEqual([[x['path'] for x in group] for group in viewer.page_groups],
                         [['a', 'b'], [], ['d']])
        self.assertEqual(viewer.images_on_page, [{'path': 'd'}])

    def test_page_group_builder_partitions_by_page_size(self):
        viewer = ThumbnailViewerWindow.__new__(ThumbnailViewerWindow)
        viewer.all_images = [{'path': p} for p in 'abcde']
        viewer.items_per_page = type('Var', (), {'get': lambda self: '2'})()
        viewer._build_page_groups()
        self.assertEqual([[x['path'] for x in group] for group in viewer.page_groups],
                         [['a', 'b'], ['c', 'd'], ['e']])

    def test_page_size_and_sort_changes_repartition_groups(self):
        viewer = ThumbnailViewerWindow.__new__(ThumbnailViewerWindow)
        viewer.all_images = [{'path': 'a', 'time': 1, 'size': 1},
                             {'path': 'b', 'time': 2, 'size': 2},
                             {'path': 'c', 'time': 3, 'size': 3}]
        viewer.items_per_page = type('Var', (), {'get': lambda self: '2'})()
        viewer.current_page = 1
        viewer.selected_paths = set()
        viewer.thumb_frames = {}
        viewer.app = type('App', (), {'_': lambda self, key: key})()
        viewer.sort_option = type('Var', (), {'get': lambda self: 'sort_time_asc'})()
        viewer.update_view = lambda: None
        viewer._update_selection_controls = lambda: None
        viewer.sort_and_update()
        self.assertEqual([[item['path'] for item in group] for group in viewer.page_groups],
                         [['a', 'b'], ['c']])
        viewer.items_per_page = type('Var', (), {'get': lambda self: '1'})()
        viewer._on_page_size_change()
        self.assertEqual([[item['path'] for item in group] for group in viewer.page_groups],
                         [['a'], ['b'], ['c']])

    def test_worker_reports_progress_for_each_path(self):
        with tempfile.TemporaryDirectory() as directory:
            paths = []
            for name in ('one.jpg', 'two.jpg'):
                path = os.path.join(directory, name)
                with open(path, 'w') as image:
                    image.write('image')
                paths.append(path)
            progress = []
            delete_paths(paths, lambda current, total: progress.append((current, total)))
            self.assertEqual(progress, [(1, 2), (2, 2)])

    def test_worker_deletes_existing_file_and_reports_success(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, 'remove.jpg')
            with open(path, 'w') as image:
                image.write('image')
            result = delete_paths([path])
            self.assertFalse(os.path.exists(path))
            self.assertEqual(result.succeeded, [path])
            self.assertEqual(result.failed, [])

    def test_worker_retains_failed_paths_in_result(self):
        with tempfile.TemporaryDirectory() as directory:
            exists = os.path.join(directory, 'remove.jpg')
            missing = os.path.join(directory, 'missing.jpg')
            with open(exists, 'w') as image:
                image.write('image')
            result = delete_paths([exists, missing])
            self.assertEqual(result.succeeded, [exists])
            self.assertEqual(result.failed, [missing])

    def test_failure_feedback_is_localized_and_names_files(self):
        from lib.i18n import I18N_STRINGS
        for language, filename in [('zh', '图片.png'), ('en', 'photo.png')]:
            message = I18N_STRINGS[language]['delete_failed_files'].format(1, 1, filename, '')
            self.assertIn(filename, message)
            self.assertTrue(message)

    def test_month_confirmation_has_accurate_scope_and_count(self):
        from lib.i18n import I18N_STRINGS
        for language in ('zh', 'en'):
            template = I18N_STRINGS[language]['confirm_delete_month_msg']
            message = (template.format(2026, '03', 2) if language == 'zh'
                       else template.format(year=2026, month='03', count=2))
            self.assertIn('2', message)
            self.assertNotIn('earlier', message.lower())
            self.assertNotIn('及之前', message)

    def test_month_confirmation_count_is_explicitly_files_in_both_languages(self):
        from lib.i18n import I18N_STRINGS
        zh = I18N_STRINGS['zh']['confirm_delete_month_msg'].format(2026, '03', 7)
        en = I18N_STRINGS['en']['confirm_delete_month_msg'].format(year=2026, month='03', count=7)
        self.assertIn('7 个文件', zh)
        self.assertIn('7 files', en)
        self.assertNotIn('图片', zh)
        self.assertNotIn('images', en.lower())

    def test_confirmation_modes_have_distinct_scope_and_count(self):
        from lib.i18n import I18N_STRINGS
        zh = I18N_STRINGS['zh']
        en = I18N_STRINGS['en']
        self.assertIn('及之前', zh['confirm_delete_msg'])
        self.assertIn('from and before', en['confirm_delete_msg'])
        self.assertIn('只删除', zh['confirm_delete_month_msg'])
        self.assertIn('only', en['confirm_delete_month_msg'].lower())

    def test_main_model_retains_mixed_failure_and_recomputes_month_size(self):
        with tempfile.TemporaryDirectory() as directory:
            failed_path = os.path.join(directory, 'failed.jpg')
            with open(failed_path, 'wb') as image:
                image.write(b'12345')
            app = _fake_app({2026: {3: {'paths': [failed_path], 'size': 999}}})
            app.finish_delete(DeletionResult([], [failed_path]))
            self.assertEqual(app.file_data[2026][3]['paths'], [failed_path])
            self.assertEqual(app.file_data[2026][3]['size'], 5)

    def test_viewer_progress_is_queued_until_main_thread_poll(self):
        import queue
        viewer = ThumbnailViewerWindow.__new__(ThumbnailViewerWindow)
        scheduled = []
        viewer.top = _After(scheduled)
        viewer.delete_progress = _Widget()
        viewer.status_label = _Widget()
        viewer.app = type('App', (), {'_': lambda self, key, *args: 'Deleting... ({}/{})'.format(*args)})()
        viewer._results = queue.Queue()
        viewer._report_delete_progress(1, 3)
        self.assertEqual(scheduled, [])
        viewer._poll_results()
        self.assertEqual(viewer.delete_progress.last_config, {'maximum': 3, 'value': 1})
        self.assertEqual(viewer.status_label.last_config['text'], 'Deleting... (1/3)')

    def test_viewer_mixed_deletion_recomputes_month_size_and_keeps_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            success = os.path.join(directory, 'success.jpg')
            failure = os.path.join(directory, 'failure.jpg')
            for path, contents in ((success, b'123'), (failure, b'12345')):
                with open(path, 'wb') as image:
                    image.write(contents)
            viewer = ThumbnailViewerWindow.__new__(ThumbnailViewerWindow)
            viewer.year, viewer.month = 2026, 3
            viewer.top = object()
            viewer.app = _fake_app({2026: {3: {'paths': [success, failure], 'size': 8}}})
            viewer.selected_paths = {success, failure}
            viewer.all_images = [{'path': success}, {'path': failure}]
            viewer.images_on_page = list(viewer.all_images)
            viewer.thumb_labels = {}; viewer.thumb_frames = {}; viewer.photo_references = {}
            viewer.populate_thumbnails = lambda data: None
            viewer.update_view = lambda **kwargs: None
            viewer.update_page_controls = lambda: None
            viewer.delete_progress = _Widget()
            with patch('lib.ThumbnailViewerWindow.messagebox.showerror'):
                viewer._finish_selected_deletion(DeletionResult([success], [failure]))
            month_data = viewer.app.file_data[2026][3]
            self.assertEqual(month_data['paths'], [failure])
            self.assertEqual(month_data['size'], 5)
            self.assertEqual(viewer.selected_paths, {failure})

    def test_viewer_deletion_refreshes_main_tree_even_when_month_remains(self):
        viewer = _viewer_for_finish([{'path': 'gone.jpg'}], [])
        viewer.app.file_data = {2026: {3: {'paths': ['gone.jpg', 'keep.jpg'], 'size': 2}}}
        viewer.app.update_treeview_calls = 0
        viewer.app.update_treeview = lambda: setattr(
            viewer.app, 'update_treeview_calls', viewer.app.update_treeview_calls + 1)
        viewer._finish_selected_deletion(DeletionResult(['gone.jpg'], []))
        self.assertEqual(viewer.app.update_treeview_calls, 1)

    def test_month_confirmation_keeps_undecodable_file_card_and_full_count(self):
        from lib.ConfirmationDialog import ConfirmationDialog
        from PIL import Image
        import tkinter as tk
        with tempfile.TemporaryDirectory() as directory:
            image_path = os.path.join(directory, 'valid.png')
            with Image.new('RGB', (2, 2)) as image:
                image.save(image_path)
            text_path = os.path.join(directory, 'notes.txt')
            with open(text_path, 'w') as text:
                text.write('not an image')
            paths = [image_path, text_path]
            root = tk.Tk()
            root.withdraw()
            app = type('App', (), {'lang': 'en', '_': lambda self, key, **kwargs:
                                   'Confirm {count} files'.format(**kwargs) if key == 'confirm_delete_month_msg' else key})()
            try:
                dialog = ConfirmationDialog(root, app, 2026, 3, paths,
                                            message_key='confirm_delete_month_msg',
                                            total_file_count=len(paths))
                self.assertEqual(dialog._confirmation_count, 2)
                import time
                _run_tk_until(root, lambda: dialog._preview_complete, time)
                self.assertEqual(dialog._preview_paths, paths)
                self.assertEqual(len(dialog.scrollable_frame.winfo_children()), 2)
                self.assertIn('2 files', dialog.message_label.cget('text'))
                dialog.top.destroy()
            finally:
                root.destroy()

    def test_viewer_and_main_failure_messages_differ_for_selection_claim(self):
        from lib.i18n import I18N_STRINGS
        self.assertIn('remain selected', I18N_STRINGS['en']['delete_failed_files'].lower())
        for language in ('zh', 'en'):
            main_message = I18N_STRINGS[language]['main_delete_failed_files']
            self.assertNotIn('remain selected', main_message.lower())
            self.assertNotEqual(main_message, I18N_STRINGS[language]['delete_failed_files'])

    def test_viewer_page_refresh_loads_unloaded_remaining_page_thumbnails_in_real_tk(self):
        import time
        import tkinter as tk
        from PIL import Image
        from lib.i18n import I18N_STRINGS
        root = tk.Tk()
        root.withdraw()
        try:
            with tempfile.TemporaryDirectory() as directory:
                paths = []
                for index in range(21):
                    path = os.path.join(directory, '{}.png'.format(index))
                    with Image.new('RGB', (3, 3), (index, 0, 0)) as image:
                        image.save(path)
                    paths.append(path)
                app = _fake_app({2026: {3: {'paths': list(paths), 'size': 0}}})
                app._ = lambda key, *args: I18N_STRINGS['en'][key].format(*args)
                viewer = ThumbnailViewerWindow(root, app, paths, 2026, 3)
                _run_tk_until(root, lambda: len(viewer.photo_references) == 20, time)
                self.assertEqual(len(viewer.thumb_frames), 20)
                viewer.selected_paths = set(paths[:20])
                viewer._deletion_active = True
                app._deletion_active = True
                for path in paths[:20]:
                    os.remove(path)
                viewer._finish_selected_deletion(DeletionResult(paths[:20], []))
                _run_tk_until(root, lambda: set(viewer.thumb_frames) == {paths[20]} and
                              paths[20] in viewer.photo_references, time)
                self.assertEqual(set(viewer.thumb_frames), {paths[20]})
                self.assertIn(paths[20], viewer.photo_references)
                viewer.top.destroy()
        finally:
            root.destroy()
    def test_real_tk_close_during_page_deletion_skips_thumbnail_refresh(self):
        import time
        import tkinter as tk
        from PIL import Image
        from lib.i18n import I18N_STRINGS
        root = tk.Tk()
        root.withdraw()
        errors = []
        root.report_callback_exception = lambda *error: errors.append(error)
        try:
            with tempfile.TemporaryDirectory() as directory:
                paths = []
                for index in range(21):
                    path = os.path.join(directory, '{}.png'.format(index))
                    with Image.new('RGB', (3, 3)) as image:
                        image.save(path)
                    paths.append(path)
                app = _fake_app({2026: {3: {'paths': list(paths), 'size': 0}}})
                app._ = lambda key, *args: I18N_STRINGS['en'][key].format(*args)
                viewer = ThumbnailViewerWindow(root, app, paths, 2026, 3)
                _run_tk_until(root, lambda: len(viewer.photo_references) == 20, time)
                viewer.selected_paths = set(paths[:20])
                viewer._deletion_active = app._deletion_active = True
                viewer._request_close()
                self.assertTrue(viewer.top.winfo_exists())
                self.assertTrue(app._deletion_active)
                result = delete_paths(paths[:20])
                with patch.object(viewer, '_load_thumbnails_thread', wraps=viewer._load_thumbnails_thread) as loader:
                    viewer._finish_selected_deletion(result)
                    root.after(200, root.quit)
                    root.mainloop()
                    self.assertEqual(errors, [])
                    loader.assert_not_called()
                self.assertFalse(viewer.top.winfo_exists())
                self.assertFalse(app._deletion_active)
                self.assertEqual(app.file_data[2026][3]['paths'], [paths[20]])
        finally:
            root.destroy()

    def test_closed_thumbnail_worker_does_not_schedule_tk_callback(self):
        from unittest.mock import Mock
        viewer = ThumbnailViewerWindow.__new__(ThumbnailViewerWindow)
        viewer._closed = True
        viewer.top = Mock()
        viewer.photo_references = {}
        viewer._load_thumbnails_thread([])
        viewer.top.after.assert_not_called()

    def test_real_tk_queued_thumbnail_callback_after_close_is_harmless(self):
        import tkinter as tk
        root = tk.Tk()
        errors = []
        root.report_callback_exception = lambda *error: errors.append(error)
        try:
            with patch.object(ThumbnailViewerWindow, 'load_image_data'):
                viewer = ThumbnailViewerWindow(root, _fake_app({}), [], 2026, 3)
            root.after(0, lambda: viewer.populate_thumbnails([]))
            viewer._request_close()
            root.after(20, root.quit)
            root.mainloop()
            self.assertEqual(errors, [])
        finally:
            root.destroy()

    def test_month_dialog_receives_target_paths_count_and_mode(self):
        from unittest.mock import patch
        from lib.QQCleanerApp import QQCleanerApp
        target, other = 'target.jpg', 'other.jpg'
        app = QQCleanerApp.__new__(QQCleanerApp)
        app.file_data = {2026: {3: {'paths': [target], 'size': 1}, 2: {'paths': [other], 'size': 1}}}
        app._context_month = (2026, 3)
        app._deletion_active = False
        app._ = lambda key, *args: key
        app.root = _WaitRoot()
        app.scan_button = _Widget(); app.delete_button = _Widget(); app.status_label = _Widget()
        captured = {}
        class ConfirmedDialog:
            def __init__(self, *args, **kwargs):
                captured['args'], captured['kwargs'] = args, kwargs
                self.top, self.confirmed = object(), True
        with patch('lib.QQCleanerApp.ConfirmationDialog', ConfirmedDialog), patch('lib.QQCleanerApp.threading.Thread') as thread:
            app.tree_delete_month()
            thread.assert_called_once()
        self.assertEqual(captured['args'][2:], (2026, 3, [target]))
        self.assertEqual(captured['kwargs']['message_key'], 'confirm_delete_month_msg')
        self.assertEqual(captured['kwargs']['total_file_count'], 1)
        self.assertEqual(len(captured['args'][4]), 1)

    def test_cancelled_month_confirmation_preserves_files_and_model(self):
        from unittest.mock import patch
        from lib.QQCleanerApp import QQCleanerApp
        path = 'kept.jpg'
        data = {2026: {3: {'paths': [path], 'size': 10}}}
        app = QQCleanerApp.__new__(QQCleanerApp)
        app.file_data = data
        app._context_month = (2026, 3)
        app._ = lambda key, *args: key
        app.root = _WaitRoot()
        app.scan_button = _Widget(); app.delete_button = _Widget(); app.status_label = _Widget()
        with patch('lib.QQCleanerApp.ConfirmationDialog', _CancelledDialog), patch('lib.QQCleanerApp.threading.Thread') as thread:
            app.tree_delete_month()
            thread.assert_not_called()
        self.assertEqual(data[2026][3], {'paths': [path], 'size': 10})

    def test_confirmation_modes_preserve_range_and_month_count(self):
        from lib.ConfirmationDialog import confirmation_message
        from lib.i18n import I18N_STRINGS
        for lang in ('zh', 'en'):
            def translate(self, key, *args, **kwargs):
                template = I18N_STRINGS[lang][key]
                return template.format(*args) if lang == 'zh' else template.format(*args, **kwargs)
            app = type('App', (), {'lang': lang, '_': translate})()
            range_message = confirmation_message(app, 2026, 3)
            month_message = confirmation_message(app, 2026, 3, 4, 'confirm_delete_month_msg')
            self.assertNotEqual(range_message, month_message)
            self.assertIn('4', month_message)

    def test_multiple_month_confirmation_states_month_and_file_counts_in_both_languages(self):
        from lib.ConfirmationDialog import confirmation_message
        from lib.QQCleanerApp import QQCleanerApp
        app = QQCleanerApp.__new__(QQCleanerApp)
        for language, months, files in (('zh', '2 个月份', '7 个文件'),
                                        ('en', '2 selected months', '7 files')):
            app.lang = language
            message = confirmation_message(app, 2026, 3, 7, 'confirm_delete_months_msg',
                                           month_count=2)
            self.assertIn(months, message)
            self.assertIn(files, message)


def _run_tk_until(root, condition, time_module):
    deadline = time_module.time() + 5
    def check():
        if condition() or time_module.time() >= deadline:
            root.quit()
        else:
            root.after(10, check)
    root.after(10, check)
    root.mainloop()
    if not condition():
        raise AssertionError('Tk condition was not met before timeout')


class _After:
    def __init__(self, callbacks): self.callbacks = callbacks
    def after(self, delay, callback): self.callbacks.append(callback)


class _CloseTop:
    def __init__(self, calls): self.calls = calls
    def withdraw(self): self.calls.append(('withdraw',))
    def destroy(self): self.calls.append(('destroy',))


def _fake_app(file_data):
    from lib.QQCleanerApp import QQCleanerApp
    app = QQCleanerApp.__new__(QQCleanerApp)
    app.file_data = file_data
    app._ = lambda key, *args: key.format(*args)
    app.status_label = _Widget()
    app.progress = _Widget()
    app.scan_button = _Widget()
    app.delete_button = _Widget()
    app.update_treeview = lambda: None
    return app


def _viewer_for_finish(data, selected):
    viewer = ThumbnailViewerWindow.__new__(ThumbnailViewerWindow)
    viewer.year, viewer.month = 2026, 3
    viewer.current_page = 1
    viewer.items_per_page = type('Var', (), {'get': lambda self: '20'})()
    viewer._deletion_active = True
    viewer.top = object()
    viewer.app = _fake_app({2026: {3: {'paths': [item['path'] for item in data], 'size': 0}}})
    viewer.selected_paths = set(selected)
    viewer.all_images = list(data)
    viewer.images_on_page = list(data)
    viewer.thumb_labels = {}; viewer.thumb_frames = {}; viewer.photo_references = {}
    viewer.populate_thumbnails = lambda items: None
    viewer.update_view = lambda **kwargs: None
    viewer.update_page_controls = lambda: None
    viewer.delete_progress = _Widget()
    viewer.status_label = _Widget()
    viewer._selection_box = None
    return viewer


class _Widget:
    def config(self, **kwargs): self.last_config = kwargs
    def __setitem__(self, key, value): pass


class _WaitRoot:
    def __init__(self, claim_guard=False, app=None):
        self.claim_guard = claim_guard
        self.app = app
    def wait_window(self, window):
        if self.claim_guard:
            self.app._deletion_active = True


class _CancelledDialog:
    def __init__(self, *args, **kwargs): self.top = object(); self.confirmed = False


class _ConfirmedDialog:
    def __init__(self, *args, **kwargs): self.top = object(); self.confirmed = True


def _main_app_for_confirmed_delete(month_only):
    from lib.QQCleanerApp import QQCleanerApp
    app = QQCleanerApp.__new__(QQCleanerApp)
    app._deletion_active = False
    app.file_data = {2026: {3: {'paths': ['target.jpg'], 'size': 1}}}
    app._context_month = (2026, 3)
    app._ = lambda key, *args, **kwargs: key
    app.root = _WaitRoot()
    app.scan_button = _Widget(); app.delete_button = _Widget(); app.status_label = _Widget()
    app.year_spinbox = type('Spin', (), {'get': lambda self: '2026'})()
    app.month_spinbox = type('Spin', (), {'get': lambda self: '3'})()
    return app
