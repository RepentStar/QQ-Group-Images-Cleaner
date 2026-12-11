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
        self.assertNotIn(poll_id, self.root.tk.call('after', 'info'))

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
