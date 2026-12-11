import gc
import os
import queue
import tempfile
import threading
import time
import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from lib.ConfirmationDialog import ConfirmationDialog
from lib.ThumbnailViewerWindow import DeletionResult, ThumbnailViewerWindow
from lib.i18n import I18N_STRINGS
from lib.media_types import MediaFile


def record(path, category='image', preview=None, month=3):
    return MediaFile(path, os.path.dirname(path), category, 'original', 17,
                     1000000000, (1, 2), 2026, month, '2026-03', preview)


def translate(key, *args, **kwargs):
    return I18N_STRINGS['en'].get(key, key).format(*args, **kwargs)


def pump(root, condition):
    deadline = time.monotonic() + 5
    while not condition() and time.monotonic() < deadline:
        root.update()
        time.sleep(.005)
    if not condition():
        raise AssertionError('UI result was not delivered')


class PreviewTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.update()
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.addCleanup(self.cleanup_tk)

    def cleanup_tk(self):
        if self.root is not None:
            self.root.update_idletasks()
            self.root.destroy()
            self.root = None
        # Dialog factory mocks can retain test/widget cycles. Dispose their
        # destroyed Tcl interpreters here rather than in a later Pillow worker.
        gc.collect()

    def image(self, name):
        path = os.path.join(self.directory.name, name)
        with Image.new('RGB', (8, 8)) as image:
            image.save(path, format='PNG')
        return path

    def app(self, records):
        return SimpleNamespace(lang='en', _=translate,
                               media_files={r.path: r for r in records})

    def layout_viewer(self):
        self.root.deiconify()
        self.root.update()
        paths = [self.image('layout-{}.png'.format(i)) for i in range(20)]
        viewer = ThumbnailViewerWindow(self.root, self.app([record(p) for p in paths]),
                                       paths, 2026, 3)
        pump(self.root, lambda: getattr(viewer, '_preview_complete_generation', -1) ==
             viewer._preview_generation)
        self.root.update()
        return viewer, paths

    def filtered_viewer(self, categories, sizes=None, page_size='20'):
        paths = [self.image('filter-{}.png'.format(index)) for index in range(len(categories))]
        records = [MediaFile(paths[index], self.directory.name, category, role,
                             (sizes or [index + 1 for index in range(len(categories))])[index],
                             index, (1, 2), 2026, 3, '2026-03', None)
                   for index, (category, role) in enumerate(categories)]
        viewer = ThumbnailViewerWindow(self.root, self.app(records), paths, 2026, 3)
        viewer.items_per_page.set(page_size)
        pump(self.root, lambda: getattr(viewer, '_preview_complete_generation', -1) ==
             viewer._preview_generation)
        return viewer, paths

    def choose_category(self, viewer, category):
        index = ('all', 'image', 'video', 'thumbnail').index(category)
        viewer.category_combo.current(index)
        viewer.category_combo.event_generate('<<ComboboxSelected>>')

    def enter_size(self, viewer, entry):
        # Invoke the Tcl-registered Return command without relying on desktop focus.
        binding = entry.bind('<Return>')
        command = binding.split('[', 1)[1].split(' ', 1)[0]
        entry.tk.call(command, *(['0'] * 19))

    def test_category_filter_applies_immediately_and_combines_with_active_size_bounds(self):
        viewer, paths = self.filtered_viewer([
            ('image', 'original'), ('video', 'original'),
            ('image', 'thumbnail'), ('image', 'original')], [10, 20, 30, 40])

        viewer.minimum_size_var.set('0.00002')
        viewer.apply_size_filter()
        self.choose_category(viewer, 'video')
        self.assertEqual([item['path'] for item in viewer.all_images], [paths[1]])
        viewer.minimum_size_var.set('0.00004')  # Draft text is applied only on Apply/Enter.
        self.choose_category(viewer, 'thumbnail')
        self.assertEqual([item['path'] for item in viewer.all_images], [paths[2]])

    def test_size_apply_and_enter_keep_previous_filter_when_input_is_invalid(self):
        viewer, paths = self.filtered_viewer([
            ('image', 'original'), ('video', 'original'), ('image', 'original')],
            [10, 20, 30])

        viewer.minimum_size_var.set('0.00002')
        viewer.apply_button.invoke()
        self.assertEqual([item['path'] for item in viewer.all_images], [paths[2], paths[1]])
        applied = list(viewer.all_images)
        active_minimum = viewer.active_min_bytes

        viewer.maximum_size_var.set('0.00001')
        with patch('lib.ThumbnailViewerWindow.messagebox.showerror') as error:
            self.enter_size(viewer, viewer.maximum_size_entry)
        self.assertEqual(viewer.all_images, applied)
        self.assertEqual(viewer.active_min_bytes, active_minimum)
        error.assert_called_once_with(translate('error_title'), translate('filter_invalid_range'),
                                      parent=viewer.top)
        viewer.maximum_size_var.set('0.00002')
        self.enter_size(viewer, viewer.maximum_size_entry)
        self.assertEqual([item['path'] for item in viewer.all_images], [paths[1]])
        viewer.minimum_size_var.set('')
        self.enter_size(viewer, viewer.minimum_size_entry)
        self.assertEqual([item['path'] for item in viewer.all_images], [paths[1], paths[0]])

    def test_filter_from_later_page_clears_selection_anchor_and_returns_to_page_one(self):
        viewer, paths = self.filtered_viewer([('image', 'original')] * 7, page_size='2')
        viewer.change_page(1)
        selected = viewer.images_on_page[0]['path']
        viewer._apply_selection(selected)
        self.assertEqual(viewer.current_page, 2)
        self.assertEqual(viewer.selected_paths, {selected})

        self.choose_category(viewer, 'video')

        self.assertEqual(viewer.current_page, 1)
        self.assertEqual(viewer.selected_paths, set())
        self.assertIsNone(viewer._selection_anchor)

    def test_filters_keep_sort_and_page_size_and_clearing_restores_source(self):
        viewer, paths = self.filtered_viewer([
            ('image', 'original'), ('video', 'original'),
            ('image', 'original'), ('video', 'original')], [10, 40, 20, 30])
        viewer.items_per_page.set('2')
        viewer.sort_option.set(translate('sort_size_asc'))
        viewer.minimum_size_var.set('0.000025')
        viewer.apply_button.invoke()
        self.choose_category(viewer, 'video')
        self.assertEqual(viewer.items_per_page.get(), '2')
        self.assertEqual([item['path'] for item in viewer.all_images], [paths[3], paths[1]])
        self.assertEqual(len(viewer.page_groups), 1)

        viewer.minimum_size_var.set('')
        viewer.maximum_size_var.set('')
        viewer.apply_size_filter()
        self.choose_category(viewer, 'all')
        self.assertEqual([item['path'] for item in viewer.all_images], [paths[0], paths[2], paths[3], paths[1]])

    def test_empty_filter_has_one_valid_page_and_no_cards(self):
        viewer, _ = self.filtered_viewer([('image', 'original')], [10])
        self.choose_category(viewer, 'video')
        self.assertEqual(viewer.total_pages, 1)
        self.assertEqual(viewer.images_on_page, [])
        self.assertEqual(viewer.thumb_frames, {})
        self.assertEqual(str(viewer.prev_button['state']), 'disabled')
        self.assertEqual(str(viewer.next_button['state']), 'disabled')
        self.assertEqual(viewer.page_label['text'], translate('page_label', 1, 1))

    def test_filtered_delete_requires_applied_filters_and_nonempty_matches(self):
        viewer, paths = self.filtered_viewer([
            ('image', 'original'), ('video', 'original')], [10, 20])
        self.assertEqual(str(viewer.delete_filtered_button['state']), 'disabled')
        viewer.minimum_size_var.set('0.00001')
        viewer.maximum_size_var.set('0.00002')
        self.assertEqual(str(viewer.delete_filtered_button['state']), 'disabled')
        viewer.maximum_size_var.set('invalid')
        with patch('lib.ThumbnailViewerWindow.messagebox.showerror'):
            viewer.apply_size_filter()
        self.assertEqual(str(viewer.delete_filtered_button['state']), 'disabled')

        for minimum, maximum in [('0', ''), ('', '0.00002')]:
            viewer.minimum_size_var.set(minimum)
            viewer.maximum_size_var.set(maximum)
            viewer.apply_size_filter()
            self.assertEqual(str(viewer.delete_filtered_button['state']), 'normal')
        viewer.maximum_size_var.set('invalid')
        with patch('lib.ThumbnailViewerWindow.messagebox.showerror'):
            viewer.apply_size_filter()
        self.assertEqual(str(viewer.delete_filtered_button['state']), 'normal')
        viewer.minimum_size_var.set('')
        viewer.maximum_size_var.set('')
        viewer.apply_size_filter()
        self.assertEqual(str(viewer.delete_filtered_button['state']), 'disabled')
        self.choose_category(viewer, 'video')
        self.assertEqual(str(viewer.delete_filtered_button['state']), 'normal')
        self.choose_category(viewer, 'thumbnail')
        self.assertEqual(str(viewer.delete_filtered_button['state']), 'disabled')
        self.choose_category(viewer, 'all')
        self.assertEqual(str(viewer.delete_filtered_button['state']), 'disabled')

    def test_filtered_delete_availability_survives_sort_and_page_changes(self):
        viewer, paths = self.filtered_viewer([('image', 'original')] * 5, page_size='2')
        self.choose_category(viewer, 'image')
        viewer.change_page(1)
        self.assertEqual(viewer.current_page, 2)
        self.assertEqual(str(viewer.delete_filtered_button['state']), 'normal')
        viewer.sort_option.set(translate('sort_size_asc'))
        viewer.sort_and_update()
        viewer.items_per_page.set('1')
        viewer._on_page_size_change()
        self.assertEqual(str(viewer.delete_filtered_button['state']), 'normal')
        self.choose_category(viewer, 'all')
        self.assertEqual(str(viewer.delete_filtered_button['state']), 'disabled')

    def test_filtered_delete_handler_rechecks_guards_even_when_called_directly(self):
        viewer, paths = self.filtered_viewer([('image', 'original')])
        with patch('lib.ThumbnailViewerWindow.ConfirmationDialog') as dialog, \
                patch('lib.ThumbnailViewerWindow.messagebox.askyesno') as fallback:
            viewer.delete_filtered()  # Default filter must never mean the entire month.
            self.choose_category(viewer, 'video')
            viewer.delete_filtered()  # Active but empty.
            self.choose_category(viewer, 'image')
            for owner, attribute in [(viewer, '_deletion_active'),
                                     (viewer.app, '_deletion_active'),
                                     (viewer.app, '_closing'), (viewer, '_close_requested'),
                                     (viewer, '_closed')]:
                with self.subTest(attribute=attribute, owner=type(owner).__name__):
                    setattr(owner, attribute, True)
                    viewer._update_selection_controls()
                    self.assertEqual(str(viewer.delete_filtered_button['state']), 'disabled')
                    viewer.delete_filtered()
                    setattr(owner, attribute, False)
            dialog.assert_not_called()
            fallback.assert_not_called()
            viewer._request_close()
            viewer.delete_filtered()  # Destroy also clears the app reference.

    def filtered_deletion_viewer(self):
        viewer, paths = self.filtered_viewer([
            ('image', 'original'), ('video', 'original'), ('video', 'original'),
            ('video', 'original'), ('image', 'thumbnail'), ('video', 'original'),
            ('video', 'original')], [30, 10, 20, 30, 30, 40, 50], page_size='1')
        app = viewer.app
        app.file_data = {2026: {3: {'paths': list(paths), 'size': 210}}}
        app.update_treeview = lambda: None
        app.active_changes = []
        app.set_operation_active = app.active_changes.append
        app.resolved, app.executed = [], []
        def resolve(targets):
            app.resolved.append(list(targets))
            return [app.media_files[path] for path in targets]
        app.get_deletion_records = resolve
        def execute(records, progress=None):
            app.executed.append(list(records))
            for item in records:
                os.remove(item.path)
            return DeletionResult([item.path for item in records], [])
        app.execute_deletion = execute
        viewer.minimum_size_var.set('0.00002')
        viewer.maximum_size_var.set('0.00004')
        viewer.apply_size_filter()
        self.choose_category(viewer, 'video')
        return viewer, app, paths

    def test_filtered_delete_confirms_and_executes_all_combined_matches_across_pages(self):
        viewer, app, paths = self.filtered_deletion_viewer()
        expected = [paths[5], paths[3], paths[2]]
        frozen = [app.media_files[path] for path in expected]
        viewer._apply_selection(paths[5])
        observed = []
        def confirm(dialog):
            observed.append((dialog._paths, dialog.deletion_records, dialog._confirmation_count,
                             set(viewer.selected_paths)))
            self.assertEqual(str(viewer.delete_filtered_button['state']), 'normal')
            # Changing live metadata cannot alter the already confirmed record set.
            app.media_files[paths[3]] = record(paths[3])
            dialog.confirm()
        with self.answer_confirmation(confirm):
            viewer.delete_filtered_button.invoke()
        self.assertEqual(str(viewer.delete_filtered_button['state']), 'disabled')
        self.assertNotIn(False, app.active_changes)
        pump(self.root, lambda: not viewer._deletion_active)
        self.assertEqual(observed, [(expected, tuple(frozen), 3, {paths[5]})])
        self.assertEqual(app.resolved, [expected])
        self.assertEqual(app.executed, [frozen])
        self.assertTrue(all(actual is original for actual, original in zip(app.executed[0], frozen)))
        self.assertEqual([os.path.exists(path) for path in paths],
                         [True, True, False, False, True, False, True])
        self.assertEqual(app.file_data[2026][3]['size'], 120)
        self.assertEqual(str(viewer.delete_filtered_button['state']), 'disabled')
        self.assertIs(self.root.grab_current(), viewer.top)
        self.choose_category(viewer, 'all')
        viewer.minimum_size_var.set('')
        viewer.maximum_size_var.set('')
        viewer.apply_size_filter()
        self.assertEqual({item['path'] for item in viewer.all_images},
                         {paths[0], paths[1], paths[4], paths[6]})

    def test_cancelled_filtered_delete_preserves_selection_files_and_guard(self):
        viewer, app, paths = self.filtered_deletion_viewer()
        viewer._apply_selection(paths[5])
        before = list(viewer.all_images)
        with self.answer_confirmation(lambda dialog: dialog.cancel()):
            viewer.delete_filtered()
        self.assertEqual(app.executed, [])
        self.assertEqual(app.active_changes, [True, False])
        self.assertEqual(viewer.all_images, before)
        self.assertEqual(viewer.selected_paths, {paths[5]})
        self.assertTrue(all(os.path.exists(path) for path in paths))
        self.assertIs(self.root.grab_current(), viewer.top)
        self.assertEqual(str(viewer.delete_filtered_button['state']), 'normal')

    def test_filtered_delete_partial_failure_retains_other_pages_for_retry(self):
        viewer, app, paths = self.filtered_deletion_viewer()
        expected = [paths[5], paths[3], paths[2]]
        attempts = []
        def execute(records, progress=None):
            attempts.append([item.path for item in records])
            succeeded = [paths[3]] if len(attempts) == 1 else [paths[5], paths[2]]
            for path in succeeded:
                os.remove(path)
            return DeletionResult(succeeded, [paths[5], paths[2]] if len(attempts) == 1 else [])
        app.execute_deletion = execute
        with self.answer_confirmation(lambda dialog: dialog.confirm()), \
                patch('lib.ThumbnailViewerWindow.messagebox.showerror') as error:
            viewer.delete_filtered()
            pump(self.root, lambda: not viewer._deletion_active)
        self.assertEqual([[item['path'] for item in group] for group in viewer.page_groups],
                         [[paths[5]], [], [paths[2]]])
        self.assertEqual(viewer.selected_paths, {paths[5]})
        self.assertEqual([item['path'] for item in viewer.all_images], [paths[5], paths[2]])
        self.assertEqual(app.file_data[2026][3]['size'], 180)
        self.assertIn(os.path.basename(paths[2]), error.call_args.args[1])
        self.assertEqual(str(viewer.delete_filtered_button['state']), 'normal')
        counts = []
        def retry(dialog):
            counts.append(dialog._confirmation_count)
            dialog.confirm()
        with self.answer_confirmation(retry):
            viewer.delete_filtered()
            pump(self.root, lambda: not viewer._deletion_active)
        self.assertEqual(attempts, [expected, [paths[5], paths[2]]])
        self.assertEqual(counts, [2])
        self.assertEqual(viewer.all_images, [])
        self.assertEqual(str(viewer.delete_filtered_button['state']), 'disabled')

    def test_filtered_delete_empty_current_page_immediately_retries_all_failed_matches(self):
        viewer, app, paths = self.filtered_deletion_viewer()
        attempts, confirmed_paths = [], []
        def execute(records, progress=None):
            attempts.append([item.path for item in records])
            succeeded = [paths[5]] if len(attempts) == 1 else [paths[3], paths[2]]
            for path in succeeded:
                os.remove(path)
            return DeletionResult(succeeded, [paths[3], paths[2]] if len(attempts) == 1 else [])
        app.execute_deletion = execute
        def confirm(dialog):
            confirmed_paths.append(list(dialog._paths))
            dialog.confirm()
        with self.answer_confirmation(confirm), \
                patch('lib.ThumbnailViewerWindow.messagebox.showerror'):
            viewer.delete_filtered_button.invoke()
            pump(self.root, lambda: not viewer._deletion_active)
            self.assertEqual(viewer.current_page, 1)
            self.assertEqual(viewer.images_on_page, [])
            self.assertEqual([item['path'] for item in viewer.all_images], [paths[3], paths[2]])
            self.assertFalse(app._deletion_active)
            self.assertFalse(app.active_changes[-1])
            self.assertEqual(str(viewer.delete_filtered_button['state']), 'normal')
            # No navigation, Tk update, or manual control refresh before retry.
            viewer.delete_filtered_button.invoke()
            pump(self.root, lambda: not viewer._deletion_active)
        expected = [[paths[5], paths[3], paths[2]], [paths[3], paths[2]]]
        self.assertEqual(confirmed_paths, expected)
        self.assertEqual(attempts, expected)
        self.assertEqual(app.resolved, expected)
        self.assertEqual(viewer.all_images, [])
        self.assertEqual(str(viewer.delete_filtered_button['state']), 'disabled')
        self.assertFalse(app._deletion_active)
        self.assertFalse(app.active_changes[-1])

    def test_filtered_confirmation_has_localized_scope_count_summary_and_impact(self):
        from lib.QQCleanerApp import QQCleanerApp
        paths = [self.image('confirm-{}.png'.format(index)) for index in range(3)]
        app = QQCleanerApp.__new__(QQCleanerApp)
        app.media_files = {path: record(path) for path in paths}
        for language, scope, count, permanent in [
                ('zh', '当前筛选', '3 个文件', '永久删除'),
                ('en', 'current filters', '3 files', 'permanently delete')]:
            with self.subTest(language=language):
                app.lang = language
                dialog = ConfirmationDialog(self.root, app, 2026, 3, paths,
                                            message_key='confirm_delete_filtered_msg',
                                            deletion_records=list(app.media_files.values()))
                text = dialog.message_label['text']
                self.assertIn(scope, text)
                self.assertIn(count, text)
                self.assertIn(permanent, text.lower())
                self.assertIn(app.deletion_summary(list(app.media_files.values())), text)
                self.assertIn(I18N_STRINGS[language]['media_delete_impact'], text)
                pump(self.root, lambda: dialog._preview_complete)
                dialog.cancel()

    def test_localized_filtered_delete_toolbar_fits_actual_minimum_geometry(self):
        self.root.deiconify()
        for language in ('zh', 'en'):
            with self.subTest(language=language):
                app = SimpleNamespace(_=lambda key, *args: I18N_STRINGS[language][key].format(*args))
                with patch.object(ThumbnailViewerWindow, 'load_image_data'):
                    viewer = ThumbnailViewerWindow(self.root, app, [], 2026, 3)
                viewer.top.geometry('800x600')
                viewer.selection_label.config(text=app._('selection_count', 100))
                viewer.status_label.config(text=app._('status_deleting', 1000, 1000))
                self.root.update()
                controls = [viewer.delete_filtered_button, viewer.delete_button,
                            viewer.selection_label, viewer.status_label, viewer.delete_progress]
                for control in controls:
                    self.assertTrue(control.winfo_ismapped())
                    self.assertGreaterEqual(control.winfo_x(), 0)
                    self.assertGreaterEqual(control.winfo_width(), control.winfo_reqwidth())
                    self.assertLessEqual(control.winfo_rootx() + control.winfo_width(),
                                         viewer.top.winfo_rootx() + 800)
                self.assertEqual(viewer.delete_filtered_button['text'],
                                 '删除筛选结果' if language == 'zh' else 'Delete filtered results')
                self.assertEqual(viewer.delete_filtered_button['style'], viewer.delete_button['style'])
                viewer._request_close()

    def test_localized_filter_row_fits_minimum_width_beneath_toolbar(self):
        self.root.deiconify()
        self.root.update()
        for language in ('zh', 'en'):
            with self.subTest(language=language):
                app = SimpleNamespace(_=lambda key, *args: I18N_STRINGS[language][key].format(*args))
                with patch.object(ThumbnailViewerWindow, 'load_image_data'):
                    viewer = ThumbnailViewerWindow(self.root, app, [], 2026, 3)
                viewer.top.geometry('800x600')
                self.root.update()
                controls = (viewer.category_combo, viewer.minimum_size_entry,
                            viewer.maximum_size_entry, viewer.apply_button)
                for control in controls:
                    self.assertTrue(control.winfo_ismapped())
                    self.assertLessEqual(control.winfo_rootx() + control.winfo_width(),
                                         viewer.top.winfo_rootx() + viewer.top.winfo_width())
                self.assertGreater(viewer.category_combo.winfo_rooty(), viewer.page_label.winfo_rooty())
                self.assertEqual(viewer.category_combo['values'], tuple(
                    I18N_STRINGS[language][key] for key in
                    ('filter_all', 'filter_images', 'filter_videos', 'filter_thumbnails')))
                viewer._request_close()

    def test_initial_preview_uses_available_canvas_width(self):
        viewer, paths = self.layout_viewer()
        self.assertGreaterEqual(viewer.canvas.winfo_width(), 720)
        self.assertGreaterEqual(viewer.columns, 4)
        self.assertEqual(viewer.scrollable_frame.winfo_width(), viewer.canvas.winfo_width())
        self.assertEqual(int(viewer.thumb_frames[paths[1]].grid_info()['row']), 0)
        self.assertGreater(viewer.thumb_frames[paths[1]].winfo_x(),
                           viewer.thumb_frames[paths[0]].winfo_x())

    def test_resize_reflows_existing_cards_and_preserves_selection(self):
        viewer, paths = self.layout_viewer()
        viewer._apply_selection(paths[0])
        frames = dict(viewer.thumb_frames)
        generation = viewer._preview_generation
        viewer.top.geometry('1100x700')
        self.root.update()
        self.assertEqual(viewer.columns, 5)
        self.assertEqual(viewer.selected_paths, {paths[0]})
        self.assertEqual(viewer.thumb_frames, frames)
        self.assertEqual(viewer._preview_generation, generation)
        self.assertEqual(int(frames[paths[4]].grid_info()['row']), 0)
        self.assertEqual(int(frames[paths[5]].grid_info()['row']), 1)
        viewer.top.geometry('800x600')
        self.root.update()
        self.assertEqual(viewer.columns, 4)
        self.assertEqual(viewer.thumb_frames, frames)
        self.assertEqual(int(frames[paths[4]].grid_info()['row']), 1)

    def test_late_thumbnails_preserve_card_geometry_drag_and_scroll(self):
        viewer, paths = self.layout_viewer()
        frames = dict(viewer.thumb_frames)
        geometry = [(f.winfo_x(), f.winfo_y(), f.winfo_width(), f.winfo_height())
                    for f in frames.values()]
        self.assertTrue(all(width >= 170 and height == 170
                            for x, y, width, height in geometry))
        viewer.canvas.yview_moveto(.3)
        self.root.update()
        scroll = viewer.canvas.yview()
        frame = frames[paths[4]]
        x, y = frame.winfo_rootx(), frame.winfo_rooty()
        viewer._start_selection(SimpleNamespace(x_root=x, y_root=y, state=0), paths[4])
        viewer._update_selection(SimpleNamespace(x_root=x + 200, y_root=y + 100))
        selection = set(viewer.selected_paths)
        box = viewer._selection_box
        self.assertIsNotNone(box)
        decoded = {p: Image.new('RGB', (150, 30), 'red') for p in paths}
        viewer._results.put(('thumbnails', viewer._preview_generation,
                             (viewer.images_on_page, decoded)))
        viewer._poll_results()
        self.root.update()
        self.assertEqual(viewer.thumb_frames, frames)
        self.assertEqual([(f.winfo_x(), f.winfo_y(), f.winfo_width(), f.winfo_height())
                          for f in frames.values()], geometry)
        self.assertEqual(viewer.canvas.yview(), scroll)
        self.assertEqual(viewer.selected_paths, selection)
        self.assertEqual(viewer._selection_box, box)
        for count in (1, 10, 20, 0):
            viewer._replace_selection(paths[:count])
            self.root.update()
            self.assertEqual(viewer.canvas.yview(), scroll)
            self.assertEqual(viewer.thumb_frames, frames)

    def test_video_cover_keeps_original_selection_and_open_identity(self):
        video = os.path.join(self.directory.name, 'clip.mp4')
        cover = self.image('cover.png')
        viewer = ThumbnailViewerWindow(self.root, self.app([record(video, 'video', cover)]),
                                       [video], 2026, 3)
        pump(self.root, lambda: video in viewer.photo_references)
        self.assertEqual(set(viewer.thumb_frames), {video})
        viewer._apply_selection(video)
        self.assertEqual(viewer.selected_paths, {video})
        viewer.clicked_image_path = video
        with patch('lib.ThumbnailViewerWindow.os.startfile', create=True) as start:
            viewer.open_image()
        start.assert_called_once_with(video)

    def test_missing_cover_and_corrupt_image_remain_selectable_with_metadata(self):
        video = os.path.join(self.directory.name, 'missing.mp4')
        corrupt = os.path.join(self.directory.name, 'corrupt.png')
        with open(corrupt, 'wb') as stream:
            stream.write(b'broken')
        viewer = ThumbnailViewerWindow(self.root, self.app([record(video, 'video'), record(corrupt)]),
                                       [video, corrupt], 2026, 3)
        pump(self.root, lambda: getattr(viewer, '_preview_complete_generation', -1) ==
             viewer._preview_generation)
        for path in (video, corrupt):
            self.assertIn(os.path.basename(path), viewer.thumb_labels[path].cget('text'))
            self.assertIn('17', viewer.thumb_labels[path].cget('text'))
            viewer._apply_selection(path)
            self.assertEqual(viewer.selected_paths, {path})

    def test_workers_never_call_tk_and_photoimages_are_created_on_main_thread(self):
        path = self.image('valid.png')
        app = self.app([record(path)])
        main_thread = threading.get_ident()
        from PIL import ImageTk
        photo_factory = ImageTk.PhotoImage
        original_after = tk.Misc.after
        violations = []

        def checked_after(widget, *args, **kwargs):
            if threading.get_ident() != main_thread:
                violations.append('after')
                return None
            return original_after(widget, *args, **kwargs)

        def checked_photo(*args, **kwargs):
            if threading.get_ident() != main_thread:
                violations.append('PhotoImage')
                return None
            return photo_factory(*args, **kwargs)

        with patch.object(tk.Misc, 'after', checked_after), \
                patch('lib.ThumbnailViewerWindow.ImageTk.PhotoImage', checked_photo):
            viewer = ThumbnailViewerWindow(self.root, app, [path], 2026, 3)
            dialog = ConfirmationDialog(self.root, app, 2026, 3, [path])
            pump(self.root, lambda: bool(violations) or
                 (path in viewer.photo_references and bool(dialog.photo_references)))
        self.assertEqual(violations, [])

    def test_confirmation_bounds_decoding_and_includes_image_and_video_samples(self):
        cover = self.image('cover.png')
        paths = [os.path.join(self.directory.name, '{}.png'.format(i)) for i in range(50)]
        video = os.path.join(self.directory.name, 'clip.mp4')
        records = [record(p) for p in paths] + [record(video, 'video', cover)]
        app = self.app(records)
        app.deletion_summary = lambda paths: '51 files, 867 bytes, source account NTQQ'
        opened = []
        real_open = Image.open

        def track_open(path, *args, **kwargs):
            opened.append(path)
            return real_open(path, *args, **kwargs)

        with patch('lib.ConfirmationDialog.Image.open', track_open):
            dialog = ConfirmationDialog(self.root, app, 2026, 3, paths + [video])
            pump(self.root, lambda: getattr(dialog, '_preview_complete', False))
        self.assertLessEqual(len(opened), 20)
        self.assertEqual(len(dialog._preview_paths), 20)
        self.assertIn(video, dialog._preview_paths)
        self.assertIn('867 bytes', dialog.message_label.cget('text'))
        self.assertIn('NTQQ', dialog.message_label.cget('text'))
        self.assertEqual(dialog._confirmation_count, 51)

    def test_stale_and_closed_results_do_not_replace_current_page(self):
        path = self.image('valid.png')
        viewer = ThumbnailViewerWindow(self.root, self.app([record(path)]), [path], 2026, 3)
        pump(self.root, lambda: path in viewer.photo_references)
        viewer._results.put(('thumbnails', viewer._preview_generation - 1,
                             ([{'path': 'stale'}], {'stale': None})))
        pending_poll = viewer._poll_id
        viewer._poll_results()
        self.assertNotIn(pending_poll, self.root.tk.call('after', 'info'))
        self.assertEqual(set(viewer.thumb_frames), {path})
        viewer._request_close()
        viewer._results.put(('metadata', viewer._metadata_generation, [{'path': 'stale'}]))
        viewer._poll_results()
        self.assertEqual([item['path'] for item in viewer.all_images], [path])

    def test_cancelled_confirmation_ignores_late_preview_results(self):
        path = self.image('valid.png')
        dialog = ConfirmationDialog(self.root, self.app([record(path)]), 2026, 3, [path])
        dialog.cancel()
        dialog._results.put((dialog._preview_generation, [(path, None)]))
        dialog._poll_results()
        self.assertFalse(dialog.confirmed)
        self.assertEqual(dialog.photo_references, [])

    def test_encoded_image_without_normal_extension_decodes(self):
        path = self.image('no-extension')
        viewer = ThumbnailViewerWindow(self.root, self.app([record(path)]), [path], 2026, 3)
        pump(self.root, lambda: path in viewer.photo_references)
        self.assertEqual(set(viewer.thumb_frames), {path})

    def test_destroy_releases_tk_objects_and_cancels_poll(self):
        path = self.image('valid.png')
        viewer = ThumbnailViewerWindow(self.root, self.app([record(path)]), [path], 2026, 3)
        pump(self.root, lambda: path in viewer.photo_references)
        poll_id = viewer._poll_id
        viewer._request_close()
        self.assertEqual(viewer.photo_references, {})
        self.assertIsNone(viewer.items_per_page)
        self.assertIsNone(viewer.sort_option)
        self.assertIsNone(viewer.category_var)
        self.assertIsNone(viewer.minimum_size_var)
        self.assertIsNone(viewer.maximum_size_var)
        self.assertNotIn(poll_id, self.root.tk.call('after', 'info'))

    def test_filters_set_before_metadata_arrives_apply_to_complete_source(self):
        image_path, video_path = self.image('early.png'), self.image('early-video.png')
        with patch.object(ThumbnailViewerWindow, 'load_image_data'):
            viewer = ThumbnailViewerWindow(self.root, self.app([]), [], 2026, 3)
        self.choose_category(viewer, 'video')
        viewer._results.put(('metadata', viewer._metadata_generation, [
            {'path': image_path, 'size': 10, 'time': 1, 'category': 'image'},
            {'path': video_path, 'size': 20, 'time': 2, 'category': 'video'}]))
        viewer._poll_results()
        self.assertEqual([item['path'] for item in viewer.all_images], [video_path])
        self.assertEqual(len(viewer.source_images), 2)

    def modal_viewer(self):
        path = os.path.join(self.directory.name, 'clip.mp4')
        item = record(path, 'video')
        app = self.app([item])
        app.file_data = {2026: {3: {'paths': [path], 'size': 17}}}
        app.delete_button = tk.Button(self.root)
        app.scope_button = tk.Button(self.root)
        app.update_treeview = lambda: None
        app._operation_active = False
        app._closing = False
        app.active_changes = []
        def set_active(active):
            app.active_changes.append(active)
            app._operation_active = active
            app.scope_button.config(state='disabled' if active else 'normal')
        app.set_operation_active = set_active
        app.get_deletion_records = lambda paths: [item]
        app.deletion_summary = lambda records: '1 file, 17 bytes'
        app.executed = []
        def execute(records, progress=None):
            app.executed.extend(records)
            return DeletionResult([item.path], [])
        app.execute_deletion = execute
        viewer = ThumbnailViewerWindow(self.root, app, [path], 2026, 3)
        pump(self.root, lambda: bool(viewer.thumb_frames))
        viewer.selected_paths = {path}
        return viewer, app, item

    def answer_confirmation(self, action):
        def create(*args, **kwargs):
            dialog = ConfirmationDialog(*args, **kwargs)
            self.root.after(0, lambda: action(dialog))
            return dialog
        return patch('lib.ThumbnailViewerWindow.ConfirmationDialog', side_effect=create)

    def test_cancelled_nested_confirmation_restores_viewer_grab(self):
        viewer, app, item = self.modal_viewer()
        self.assertIs(self.root.grab_current(), viewer.top)
        with self.answer_confirmation(lambda dialog: dialog.cancel()):
            viewer.delete_selected()
        self.assertTrue(viewer.top.winfo_exists())
        self.assertIs(self.root.grab_current(), viewer.top)
        self.assertEqual(app.active_changes, [True, False])
        self.assertEqual(app.executed, [])

    def test_confirmed_nested_confirmation_keeps_guard_until_completion_and_grab(self):
        viewer, app, item = self.modal_viewer()
        with self.answer_confirmation(lambda dialog: dialog.confirm()):
            viewer.delete_selected()
        self.assertTrue(app._operation_active)
        self.assertNotIn(False, app.active_changes)
        self.assertIs(self.root.grab_current(), viewer.top)
        pump(self.root, lambda: not viewer._deletion_active)
        self.assertTrue(viewer.top.winfo_exists())
        self.assertIs(self.root.grab_current(), viewer.top)
        self.assertIs(app.executed[0], item)
        self.assertFalse(app._operation_active)

    def test_root_closing_during_confirmation_prevents_deletion_and_grab_restore(self):
        viewer, app, item = self.modal_viewer()
        def close_and_confirm(dialog):
            app._closing = True
            dialog.confirm()
        with self.answer_confirmation(close_and_confirm):
            viewer.delete_selected()
        self.assertEqual(app.executed, [])
        self.assertFalse(getattr(viewer, '_deletion_active', False))
        self.assertIsNone(self.root.grab_current())
        self.assertEqual(app.active_changes, [True, False])

    def check_integrated_app_close_during_confirmation(self, confirmed):
        from lib.QQCleanerApp import QQCleanerApp
        app = QQCleanerApp(self.root)
        item = record(os.path.join(self.directory.name, 'clip.mp4'), 'video')
        app.media_files = {item.path: item}
        app.rebuild_file_data()
        viewer = ThumbnailViewerWindow(self.root, app, [item.path], 2026, 3)
        pump(self.root, lambda: bool(viewer.thumb_frames))
        viewer.selected_paths = {item.path}
        close_states = []

        def close_and_answer(dialog):
            app._request_close()
            close_states.append((app._operation_active, bool(self.root.winfo_exists())))
            if confirmed:
                dialog.confirm()
            else:
                dialog.cancel()

        with self.answer_confirmation(close_and_answer), \
                patch('lib.ThumbnailViewerWindow.threading.Thread') as thread:
            viewer.delete_selected()
        # Confirmation's preview thread is harmlessly intercepted too. A
        # deletion thread must never be constructed after this close request.
        targets = [call.kwargs['target'] for call in thread.call_args_list]
        self.assertNotIn(viewer._delete_paths_worker, targets)
        self.assertEqual(close_states, [(True, True)])
        self.assertTrue(app._closing)
        self.assertFalse(app._deletion_active)
        self.assertFalse(app._operation_active)
        self.assertIs(app.media_files[item.path], item)
        self.assertTrue(self.root.winfo_exists())
        self.assertIsNone(self.root.grab_current())
        self.root.update_idletasks()
        self.assertTrue(app._closed)
        self.assertTrue(viewer._closed)
        self.assertFalse(app._deletion_active)
        self.root = None  # The real app close handler already destroyed it.

    def test_integrated_app_close_then_confirm_never_starts_deletion(self):
        self.check_integrated_app_close_during_confirmation(True)

    def test_integrated_app_close_then_cancel_finishes_idle_shutdown(self):
        self.check_integrated_app_close_during_confirmation(False)

    def test_close_during_executor_waits_for_queued_completion(self):
        from tests.test_thumbnail_deletion import _Widget
        path = os.path.join(self.directory.name, 'remove.png')
        with open(path, 'wb') as stream:
            stream.write(b'temporary test file')
        item = record(path)
        app = self.app([item])
        app.file_data = {2026: {3: {'paths': [path], 'size': 17}}}
        app.delete_button = _Widget()
        app.update_treeview = lambda: None
        active = []
        app.set_operation_active = active.append
        entered, release = threading.Event(), threading.Event()
        def execute(records, progress=None):
            entered.set()
            if not release.wait(3):
                raise RuntimeError('test did not release executor')
            os.remove(records[0].path)
            progress(1, 1)
            return DeletionResult([records[0].path], [])
        app.execute_deletion = execute
        viewer = ThumbnailViewerWindow(self.root, app, [path], 2026, 3)
        pump(self.root, lambda: getattr(viewer, '_preview_complete_generation', -1) ==
             viewer._preview_generation)
        viewer._begin_deletion([item])
        self.assertTrue(entered.wait(1))
        viewer._request_close()
        self.assertTrue(viewer.top.winfo_exists())
        release.set()
        pump(self.root, lambda: viewer._closed)
        self.assertFalse(viewer._delete_thread.is_alive())
        self.assertFalse(app._deletion_active)
        self.assertEqual(app.media_files, {})
        self.assertEqual(active, [True, False])


class DeletionAdapterTests(unittest.TestCase):
    def test_completion_updates_records_and_all_month_totals_on_main_thread(self):
        from tests.test_thumbnail_deletion import _viewer_for_finish
        viewer = _viewer_for_finish([{'path': 'video.mp4'}, {'path': 'failed.png'}], ['video.mp4'])
        failed = record('failed.png')
        viewer.app.media_files = {'video.mp4': record('video.mp4', 'video'),
                                  'cover.png': record('cover.png'), 'failed.png': failed}
        viewer.app.file_data = {2026: {3: {'paths': ['video.mp4', 'failed.png'], 'size': 34},
                                      2: {'paths': ['cover.png'], 'size': 17}}}
        active = []
        viewer.app.set_operation_active = active.append
        with patch('lib.ThumbnailViewerWindow.messagebox.showerror'):
            viewer._finish_selected_deletion(DeletionResult(['video.mp4', 'cover.png'], ['failed.png']))
        self.assertEqual(viewer.app.media_files, {'failed.png': failed})
        self.assertEqual(viewer.app.file_data, {2026: {3: {'paths': ['failed.png'], 'size': 17}}})
        self.assertEqual(viewer.selected_paths, {'failed.png'})
        self.assertEqual(active, [False])

    def test_confirmation_freezes_expanded_records_and_worker_uses_app_executor(self):
        viewer = ThumbnailViewerWindow.__new__(ThumbnailViewerWindow)
        original, cover = record('clip.mp4', 'video'), record('cover.png')
        calls = []
        records = [original, cover]
        app = SimpleNamespace(_=translate, lang='en', _deletion_active=False,
                              media_files={r.path: r for r in records},
                              get_deletion_records=lambda paths: calls.append(('records', tuple(paths))) or records,
                              deletion_summary=lambda paths: '2 files, 34 bytes',
                              set_operation_active=lambda active: calls.append(('active', active)),
                              execute_deletion=lambda records, progress=None:
                              calls.append(('execute', tuple(records))) or
                              DeletionResult([r.path for r in records], []))
        viewer.app, viewer.year, viewer.month = app, 2026, 3
        viewer.selected_paths = {'clip.mp4'}
        viewer._results = queue.Queue()
        viewer._update_selection_controls = lambda: None
        viewer.top = SimpleNamespace(wait_window=lambda window: calls.append(('confirmed',)))

        class Dialog:
            def __init__(self, parent, app, year, month, paths, **kwargs):
                calls.append(('dialog', tuple(paths), tuple(kwargs['deletion_records'])))
                self.top, self.confirmed = object(), True

        with patch('lib.ThumbnailViewerWindow.ConfirmationDialog', Dialog, create=True), \
                patch('lib.ThumbnailViewerWindow.threading.Thread') as thread:
            viewer.delete_selected()
        self.assertEqual(calls[0], ('records', ('clip.mp4',)))
        self.assertIn(('dialog', ('clip.mp4', 'cover.png'), (original, cover)), calls)
        self.assertLess(calls.index(('active', True)),
                        calls.index(('dialog', ('clip.mp4', 'cover.png'), (original, cover))))
        worker_args = thread.call_args.kwargs['args']
        records[:] = [record('unexpected.png')]
        viewer._delete_paths_worker(*worker_args)
        self.assertIn(('execute', (original, cover)), calls)
        self.assertEqual(viewer._results.get_nowait()[0], 'deletion')

    def test_executor_exception_becomes_failed_paths_without_worker_tk_calls(self):
        viewer = ThumbnailViewerWindow.__new__(ThumbnailViewerWindow)
        viewer._results = queue.Queue()
        def fail(paths, progress=None):
            raise OSError('unavailable')
        viewer.app = SimpleNamespace(execute_deletion=fail)
        viewer.top = SimpleNamespace(after=lambda *args: self.fail('worker called Tk'))
        viewer._delete_paths_worker(['clip.mp4'], viewer._results, fail)
        kind, generation, result = viewer._results.get_nowait()
        self.assertEqual(kind, 'deletion')
        self.assertEqual(result.failed, ['clip.mp4'])


if __name__ == '__main__':
    unittest.main()
