import unittest
from types import SimpleNamespace
from decimal import Decimal

from lib.ThumbnailViewerWindow import ThumbnailViewerWindow


class ThumbnailSelectionTests(unittest.TestCase):
    def setUp(self):
        self.viewer = ThumbnailViewerWindow.__new__(ThumbnailViewerWindow)
        self.viewer.selected_paths = {'old.jpg'}
        self.viewer.thumb_frames = {
            path: _Frame(x, 0, 10, 10)
            for path, x in [('old.jpg', 0), ('one.jpg', 20), ('two.jpg', 40)]
        }

    def test_filter_items_classifies_all_categories_and_legacy_images(self):
        items = [
            {'path': 'image.jpg', 'category': 'image', 'role': 'original', 'size': 1},
            {'path': 'legacy.jpg', 'category': 'legacy_image', 'size': 1},
            {'path': 'missing.jpg', 'size': 1},
            {'path': 'video.mp4', 'category': 'video', 'role': 'original', 'size': 1},
            {'path': 'thumb.jpg', 'category': 'video', 'role': 'thumbnail', 'size': 1},
        ]

        self.assertEqual([item['path'] for item in self.viewer._filter_items(items, 'all')],
                         ['image.jpg', 'legacy.jpg', 'missing.jpg', 'video.mp4', 'thumb.jpg'])
        self.assertEqual([item['path'] for item in self.viewer._filter_items(items, 'image')],
                         ['image.jpg', 'legacy.jpg', 'missing.jpg'])
        self.assertEqual([item['path'] for item in self.viewer._filter_items(items, 'video')],
                         ['video.mp4'])
        self.assertEqual([item['path'] for item in self.viewer._filter_items(items, 'thumbnail')],
                         ['thumb.jpg'])

    def test_filter_items_applies_open_ended_and_combined_size_ranges(self):
        items = [
            {'path': 'small.jpg', 'category': 'image', 'size': 5},
            {'path': 'medium.jpg', 'category': 'image', 'size': 10},
            {'path': 'large.jpg', 'category': 'image', 'size': 15},
            {'path': 'video.mp4', 'category': 'video', 'size': 10},
        ]

        self.assertEqual([item['path'] for item in self.viewer._filter_items(
            items, 'all', min_bytes=Decimal('10'))], ['medium.jpg', 'large.jpg', 'video.mp4'])
        self.assertEqual([item['path'] for item in self.viewer._filter_items(
            items, 'all', max_bytes=Decimal('10'))], ['small.jpg', 'medium.jpg', 'video.mp4'])
        self.assertEqual([item['path'] for item in self.viewer._filter_items(items, 'all')],
                         ['small.jpg', 'medium.jpg', 'large.jpg', 'video.mp4'])
        self.assertEqual([item['path'] for item in self.viewer._filter_items(
            items, 'image', min_bytes=Decimal('10'), max_bytes=Decimal('10'))], ['medium.jpg'])

    def test_filter_items_includes_exact_minimum_and_maximum(self):
        items = [{'path': 'below', 'size': 9}, {'path': 'min', 'size': 10},
                 {'path': 'max', 'size': 20}, {'path': 'above', 'size': 21}]

        self.assertEqual([item['path'] for item in self.viewer._filter_items(
            items, 'all', min_bytes=Decimal('10'), max_bytes=Decimal('20'))], ['min', 'max'])

    def test_parse_size_range_scales_decimal_mb_without_float_drift(self):
        minimum, maximum = self.viewer._parse_size_range('0.0000001', '0.1')

        self.assertEqual(minimum, Decimal('0.1000000'))
        self.assertEqual(maximum, Decimal('100000.0'))
        self.assertIsInstance(minimum, Decimal)
        self.assertIsInstance(maximum, Decimal)

    def test_filter_items_compares_fractional_byte_threshold_exactly(self):
        items = [{'path': 'zero', 'size': 0}, {'path': 'one', 'size': 1}]
        minimum, _ = self.viewer._parse_size_range('0.0000001', '')
        _, maximum = self.viewer._parse_size_range('', '0.0000003')

        self.assertEqual([item['path'] for item in self.viewer._filter_items(
            items, 'all', min_bytes=minimum)], ['one'])
        self.assertEqual([item['path'] for item in self.viewer._filter_items(
            items, 'all', max_bytes=maximum)], ['zero'])

    def test_parse_size_range_rejects_malformed_negative_and_reversed_bounds(self):
        for lower, upper in [('abc', ''), ('-1', ''), ('', '-0.1'), ('2', '1')]:
            with self.subTest(lower=lower, upper=upper):
                with self.assertRaisesRegex(ValueError, 'size'):
                    self.viewer._parse_size_range(lower, upper)

    def test_parse_size_range_accepts_blank_bounds(self):
        self.assertEqual(self.viewer._parse_size_range('', ''), (None, None))

    def test_plain_click_replaces_selection(self):
        self.viewer._apply_selection('one.jpg', event=SimpleNamespace(state=0))
        self.assertEqual(self.viewer.selected_paths, {'one.jpg'})

    def test_ctrl_click_toggles_membership(self):
        self.viewer._apply_selection('one.jpg', event=SimpleNamespace(state=0x4))
        self.assertEqual(self.viewer.selected_paths, {'old.jpg', 'one.jpg'})
        self.viewer._apply_selection('old.jpg', event=SimpleNamespace(state=0x4))
        self.assertEqual(self.viewer.selected_paths, {'one.jpg'})

    def test_plain_click_sets_anchor_and_shift_selects_in_page_order(self):
        self.viewer.images_on_page = [{'path': p} for p in ('old.jpg', 'one.jpg', 'two.jpg')]
        self.viewer._apply_selection('old.jpg', SimpleNamespace(state=0))
        self.viewer._apply_selection('two.jpg', SimpleNamespace(state=0x1))
        self.assertEqual(self.viewer.selected_paths, {'old.jpg', 'one.jpg', 'two.jpg'})
        self.assertEqual(self.viewer._selection_anchor, 'old.jpg')

    def test_ctrl_shift_adds_range_and_missing_anchor_selects_target(self):
        self.viewer.images_on_page = [{'path': p} for p in ('old.jpg', 'one.jpg', 'two.jpg')]
        self.viewer._selection_anchor = 'one.jpg'
        self.viewer.selected_paths = {'old.jpg'}
        self.viewer._apply_selection('two.jpg', SimpleNamespace(state=0x5))
        self.assertEqual(self.viewer.selected_paths, {'old.jpg', 'one.jpg', 'two.jpg'})
        self.viewer._selection_anchor = 'off-page.jpg'
        self.viewer._apply_selection('one.jpg', SimpleNamespace(state=0x1))
        self.assertEqual(self.viewer.selected_paths, {'one.jpg'})
        self.assertEqual(self.viewer._selection_anchor, 'one.jpg')

    def test_ctrl_click_moves_anchor_and_can_deselect_target(self):
        self.viewer.images_on_page = [{'path': p} for p in ('old.jpg', 'one.jpg', 'two.jpg')]
        self.viewer._apply_selection('one.jpg', SimpleNamespace(state=0x4))
        self.assertEqual(self.viewer._selection_anchor, 'one.jpg')
        self.viewer._apply_selection('one.jpg', SimpleNamespace(state=0x4))
        self.assertNotIn('one.jpg', self.viewer.selected_paths)

    def test_selection_gesture_does_not_rebuild_view_and_identical_box_is_noop(self):
        self.viewer.images_on_page = [{'path': p} for p in ('old.jpg', 'one.jpg', 'two.jpg')]
        self.viewer.update_view = lambda *args, **kwargs: self.fail('selection rebuilt view')
        self.viewer.selection_label = _Control()
        self.viewer.delete_button = _Control()
        self.viewer.app = _SelectionApp()
        self.viewer._apply_selection('one.jpg', SimpleNamespace(state=0))
        calls = []
        self.viewer.thumb_frames['one.jpg'].configure = lambda **kwargs: calls.append(kwargs)
        self.viewer._update_selection_controls = lambda: calls.append('controls')
        self.viewer._highlight_intersecting(19, -1, 31, 11)
        self.assertEqual(calls, [])

    def test_right_click_selected_item_preserves_group(self):
        self.viewer.selected_paths = {'old.jpg', 'one.jpg'}
        self.viewer._select_context_target('one.jpg')
        self.assertEqual(self.viewer.selected_paths, {'old.jpg', 'one.jpg'})

    def test_right_click_unselected_item_collapses_group(self):
        self.viewer._select_context_target('two.jpg')
        self.assertEqual(self.viewer.selected_paths, {'two.jpg'})

    def test_box_selection_replaces_selection(self):
        # Box replacement was already implemented by _highlight_intersecting;
        # exercise it as a complete drag so regressions in event flow are caught.
        self._start_drag()
        self.assertEqual(self.viewer.selected_paths, {'one.jpg'})

    def test_drag_from_thumbnail_label_replaces_selection(self):
        self._start_drag(path='one.jpg', start=(25, 5))
        self.assertEqual(self.viewer.selected_paths, {'one.jpg'})

    def test_drag_from_empty_scrollable_area_replaces_selection(self):
        self._start_drag(start=(15, -5))
        self.assertEqual(self.viewer.selected_paths, {'one.jpg'})

    def _start_drag(self, path=None, start=(15, -5)):
        self.viewer.canvas = _Canvas()
        self.viewer._selection_box = None
        self.viewer._drag_anchor = None
        self.viewer._start_selection(
            SimpleNamespace(x_root=start[0], y_root=start[1], state=0), path)
        self.viewer._update_selection(
            SimpleNamespace(x_root=35, y_root=15))
        self.viewer._end_selection(SimpleNamespace())

    def test_box_replacement_selects_only_intersecting_items(self):
        self.viewer._highlight_intersecting(19, -1, 31, 11)
        self.assertEqual(self.viewer.selected_paths, {'one.jpg'})

    def test_page_change_clears_selection(self):
        self.viewer.current_page = 1
        self.viewer.total_pages = 2
        self.viewer.update_view = lambda: None
        self.viewer._selection_anchor = 'old.jpg'
        self.viewer.change_page(1)
        self.assertEqual(self.viewer.current_page, 2)
        self.assertEqual(self.viewer.selected_paths, set())
        self.assertIsNone(self.viewer._selection_anchor)

    def test_page_size_change_clears_selection(self):
        self.viewer.current_page = 3
        self.viewer.items_per_page = type('Var', (), {'set': lambda self, value: None})()
        self.viewer.selection_label = _Control()
        self.viewer.delete_button = _Control()
        self.viewer.app = _SelectionApp()
        self.viewer.all_images = [{'path': 'one.jpg'}]
        self.viewer._selection_anchor = 'one.jpg'
        self.viewer.update_view = lambda: None
        self.viewer._on_page_size_change()
        self.assertEqual(self.viewer.current_page, 1)
        self.assertEqual(self.viewer.selected_paths, set())
        self.assertEqual(self.viewer.selection_label.text, 'Selected: 0')
        self.assertEqual(self.viewer.delete_button.state, 'disabled')
        self.assertIsNone(self.viewer._selection_anchor)

    def test_selection_click_refreshes_count_and_delete_state(self):
        self.viewer.selection_label = _Control()
        self.viewer.delete_button = _Control()
        self.viewer.app = _SelectionApp()
        self.viewer._apply_selection('one.jpg', SimpleNamespace(state=0))
        self.assertEqual(self.viewer.selection_label.text, 'Selected: 1')
        self.assertEqual(self.viewer.delete_button.state, 'normal')

    def test_selection_controls_stay_disabled_while_deleting(self):
        self.viewer.selection_label = _Control()
        self.viewer.delete_button = _Control()
        self.viewer.app = _SelectionApp()
        self.viewer._deletion_active = True
        self.viewer._apply_selection('one.jpg', SimpleNamespace(state=0))
        self.assertEqual(self.viewer.selection_label.text, 'Selected: 1')
        self.assertEqual(self.viewer.delete_button.state, 'disabled')

    def test_destroy_unbinds_window_selection_handlers(self):
        calls = []
        self.viewer.top = _BindingWidget(calls)
        self.viewer.scrollable_frame = _BindingWidget(calls)
        self.viewer.canvas = _BindingWidget(calls)
        self.viewer._binding_ids = {
            '<Configure>': (self.viewer.top, 'configure'),
            '<Delete>': (self.viewer.top, 'delete'),
            '<Button-1>': (self.viewer.scrollable_frame, 'button'),
            '<B1-Motion>': (self.viewer.top, 'motion'),
            '<ButtonRelease-1>': (self.viewer.top, 'release'),
        }
        self.viewer._wheel_binding_id = 'wheel'
        self.viewer._selection_box = None
        self.viewer._on_destroy(SimpleNamespace(widget=self.viewer.top))
        self.assertIn(('unbind', '<B1-Motion>', 'motion'), calls)
        self.assertIn(('unbind', '<ButtonRelease-1>', 'release'), calls)
        self.assertIn(('unbind', '<MouseWheel>', 'wheel'), calls)
        for sequence in ('<Configure>', '<Delete>', '<B1-Motion>', '<ButtonRelease-1>'):
            self.assertTrue(any(call[0] == 'unbind' and call[1] == sequence for call in calls), sequence)
        self.assertFalse(any(call[0] == 'unbind' and call[1] == '<Button-1>' for call in calls))

    def test_destroy_does_not_touch_destroyed_canvas(self):
        calls = []
        self.viewer.top = _BindingWidget(calls)
        self.viewer.canvas = _DestroyedWidget()
        self.viewer._binding_ids = {}
        self.viewer._wheel_binding_id = None
        self.viewer._selection_box = 1
        self.viewer._on_destroy(SimpleNamespace(widget=self.viewer.top))
        self.assertIsNone(self.viewer._selection_box)

    def test_real_tk_destroy_callback_does_not_unbind_destroyed_scrollable_child(self):
        import tkinter as tk
        errors = []
        root = tk.Tk()
        root.withdraw()
        try:
            viewer = ThumbnailViewerWindow.__new__(ThumbnailViewerWindow)
            viewer.top = tk.Toplevel(root)
            viewer.scrollable_frame = tk.Frame(viewer.top)
            viewer.scrollable_frame.pack()
            viewer.top.update_idletasks()
            viewer._binding_ids = {
                '<Button-1>': (viewer.scrollable_frame,
                               viewer.scrollable_frame.bind('<Button-1>', lambda event: None, add='+')),
            }
            viewer._wheel_binding_id = None
            viewer._drag_anchor = None
            viewer._selection_box = None
            viewer.app = object()
            viewer.top.bind('<Destroy>', lambda event: _capture_callback_error(
                errors, lambda: viewer._on_destroy(event)), add='+')
            viewer.top.destroy()
            self.assertEqual(errors, [])
        finally:
            root.destroy()

    def test_group_context_menu_does_not_offer_ambiguous_single_delete(self):
        viewer = ThumbnailViewerWindow.__new__(ThumbnailViewerWindow)
        viewer.selected_paths = {'one.jpg', 'two.jpg'}
        viewer.app = _SelectionApp()
        viewer.clicked_image_path = None
        viewer.context_menu = _Menu()
        viewer._select_context_target = lambda path: None
        viewer.show_context_menu(SimpleNamespace(x_root=0, y_root=0), 'one.jpg')
        labels = [item[1] for item in viewer.context_menu.items if item[0] == 'command']
        self.assertNotIn('Delete this image', labels)
        self.assertNotIn('Delete', labels)

    def test_wheel_binding_is_window_scoped_not_global(self):
        import inspect
        source = inspect.getsource(ThumbnailViewerWindow.setup_ui)
        self.assertNotIn('bind_all', source)
        self.assertIn("self.top.bind('<MouseWheel>'", source)


class _Frame:
    def __init__(self, x, y, width, height):
        self.x, self.y, self.width, self.height = x, y, width, height

    def winfo_rootx(self):
        return self.x

    def winfo_rooty(self):
        return self.y

    def winfo_width(self):
        return self.width

    def winfo_height(self):
        return self.height

    def configure(self, **kwargs):
        pass


class _Canvas:
    def canvasx(self, value):
        return value

    def canvasy(self, value):
        return value

    def winfo_rootx(self):
        return 0

    def winfo_rooty(self):
        return 0

    def create_rectangle(self, *args, **kwargs):
        return 1

    def coords(self, *args):
        pass

    def delete(self, *args):
        pass


class _BindingWidget:
    def __init__(self, calls): self.calls = calls
    def unbind(self, sequence, bind_id=None): self.calls.append(('unbind', sequence, bind_id))
    def unbind_all(self, sequence): self.calls.append(('unbind_all', sequence))


class _Control:
    def config(self, **kwargs):
        if 'text' in kwargs: self.text = kwargs['text']
        if 'state' in kwargs: self.state = kwargs['state']


class _SelectionApp:
    def _(self, key, *args):
        if key == 'selection_count': return 'Selected: {}'.format(*args)
        return key


class _DestroyedWidget:
    def delete(self, *args): raise AssertionError('destroyed canvas must not be accessed')


def _capture_callback_error(errors, callback):
    try:
        callback()
    except Exception as error:
        errors.append(error)


class _Menu:
    def __init__(self): self.items = []
    def delete(self, *args): self.items.clear()
    def add_command(self, **kwargs): self.items.append(('command', kwargs['label']))
    def add_separator(self): self.items.append(('separator', ''))
    def tk_popup(self, *args): pass


if __name__ == '__main__':
    unittest.main()
