from pathlib import Path
import subprocess
import sys
import unittest


class MainUITests(unittest.TestCase):
    def test_destroyed_preview_combobox_does_not_break_theme_switch(self):
        script = """
import tkinter as tk
from unittest import mock
from lib.QQCleanerApp import QQCleanerApp
from lib.ThumbnailViewerWindow import ThumbnailViewerWindow

root = tk.Tk()
root.withdraw()
errors = []
root.report_callback_exception = lambda *error: errors.append(error)
try:
    app = QQCleanerApp(root)
    app.set_theme_preference('light')
    with mock.patch.object(ThumbnailViewerWindow, 'load_image_data'):
        viewer = ThumbnailViewerWindow(root, app, [], 2026, 3)
    def descendants(widget):
        for child in widget.winfo_children():
            yield child
            yield from descendants(child)
    comboboxes = [widget for widget in descendants(viewer.top)
                  if widget.winfo_class() == 'TCombobox']
    assert len(comboboxes) == 3, comboboxes
    viewer.top.destroy()
    app.set_theme_preference('dark')
    assert errors == [], errors
finally:
    root.destroy()
"""
        result = subprocess.run([sys.executable, '-c', script], capture_output=True,
                                text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_month_context_menu_preserves_selected_months_and_targets_unselected_row(self):
        script = """
import tkinter as tk
from types import SimpleNamespace
from unittest import mock
from lib.QQCleanerApp import QQCleanerApp

root = tk.Tk()
root.withdraw()
try:
    app = QQCleanerApp(root)
    del app.media_files
    app.file_data = {2026: {3: {'paths': ['march', 'shared'], 'size': 2},
                            2: {'paths': ['february', 'shared'], 'size': 2},
                            1: {'paths': ['january'], 'size': 1}}}
    app.update_treeview()
    year = app.tree.get_children()[0]
    march, february, january = app.tree.get_children(year)
    for language, plural, singular in (
            ('zh', '删除选中的 2 个月份（共 3 个文件）', '删除此月份：2026-01（共 1 个文件）'),
            ('en', 'Delete 2 selected months (3 files)', 'Delete this month: 2026-01 (1 files)')):
        app.lang = language
        app.tree.selection_set(year, march, february)
        with mock.patch.object(app.tree, 'identify_row', return_value=february), \
                mock.patch.object(app.tree_menu, 'tk_popup'):
            app.on_tree_right_click(SimpleNamespace(y=0, x_root=0, y_root=0))
        assert set(app.tree.selection()) == {year, march, february}
        assert app.tree_menu.entrycget(0, 'label') == plural, app.tree_menu.entrycget(0, 'label')
        captured = {}
        class CancelledDialog:
            def __init__(self, *args, **kwargs):
                captured['paths'] = args[4]
                captured.update(kwargs)
                self.top, self.confirmed = object(), False
        with mock.patch('lib.QQCleanerApp.ConfirmationDialog', CancelledDialog), \
                mock.patch.object(root, 'wait_window'):
            app.tree_delete_month()
        assert set(captured['paths']) == {'march', 'february', 'shared'}, captured
        assert len(captured['paths']) == 3, captured
        assert captured['month_count'] == 2, captured
        assert captured['total_file_count'] == 3, captured
        assert captured['message_key'] == 'confirm_delete_months_msg', captured
        with mock.patch.object(app.tree, 'identify_row', return_value=january), \
                mock.patch.object(app.tree_menu, 'tk_popup'):
            app.on_tree_right_click(SimpleNamespace(y=0, x_root=0, y_root=0))
        assert app.tree.selection() == (january,), app.tree.selection()
        assert app.tree_menu.entrycget(0, 'label') == singular
        with mock.patch('lib.QQCleanerApp.ConfirmationDialog', CancelledDialog), \
                mock.patch.object(root, 'wait_window'):
            app.tree_delete_month()
        assert captured['paths'] == ['january'], captured
        assert captured['message_key'] == 'confirm_delete_month_msg', captured
finally:
    root.destroy()
"""
        result = subprocess.run([sys.executable, '-c', script], capture_output=True,
                                text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_theme_menu_persists_applies_and_refreshes_registered_windows(self):
        script = """
import tkinter as tk
from unittest import mock
from lib import ui_theme
from lib.QQCleanerApp import QQCleanerApp

root = tk.Tk()
root.withdraw()
try:
    app = QQCleanerApp(root)
    window = tk.Toplevel(root)
    label = tk.Label(window, text='Open window')
    label.pack()
    app.register_toplevel(window)
    with mock.patch('lib.QQCleanerApp.save_theme_preference') as save:
        app.set_theme_preference('dark')
    save.assert_called_once_with('dark')
    assert ui_theme.COLORS['background'] == '#171717'
    assert root.cget('background') == ui_theme.COLORS['background']
    assert window.cget('background') == ui_theme.COLORS['background']
    assert label.cget('background') == ui_theme.COLORS['background']
    assert app.theme_preference.get() == 'dark'
    app.set_language('en')
    assert app.theme_menu.entrycget(0, 'label') == 'Follow system'
    assert app.theme_menu.entrycget(1, 'label') == 'Light'
    assert app.theme_menu.entrycget(2, 'label') == 'Dark'
    app.set_language('zh')
    assert app.theme_menu.entrycget(0, 'label') == '跟随系统'
    assert app.theme_menu.entrycget(1, 'label') == '浅色'
    assert app.theme_menu.entrycget(2, 'label') == '深色'
    with mock.patch('lib.QQCleanerApp.save_theme_preference', side_effect=OSError('read only')), \
            mock.patch('lib.QQCleanerApp.messagebox.showwarning') as warning:
        app.set_theme_preference('light')
    warning.assert_called_once()
    assert ui_theme.COLORS['background'] == '#f3f5f8'
    assert app.theme_preference.get() == 'light'
finally:
    root.destroy()
"""
        result = subprocess.run(
            [sys.executable, "-c", script], capture_output=True, text=True, timeout=15
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_dark_startup_applies_palette_to_root_menu(self):
        script = """
import tkinter as tk
from unittest import mock
from lib import ui_theme
from lib.QQCleanerApp import QQCleanerApp

root = tk.Tk()
root.withdraw()
try:
    with mock.patch('lib.ui_theme.load_theme_preference', return_value='dark'), \
            mock.patch('lib.QQCleanerApp.load_theme_preference', return_value='dark'):
        app = QQCleanerApp(root)
    assert str(app.menubar.cget('background')) == ui_theme.COLORS['surface']
    assert str(app.menubar.cget('foreground')) == ui_theme.COLORS['text']
    assert str(app.menu_bar.cget('background')) == ui_theme.COLORS['surface']
    assert str(app.language_button.cget('background')) == ui_theme.COLORS['surface']
    assert str(app.theme_button.cget('background')) == ui_theme.COLORS['surface']
    assert str(app.theme_menu.cget('background')) == ui_theme.COLORS['surface']
    assert str(app.language_button.cget('menu')).startswith(app.language_button._w)
    assert str(app.theme_button.cget('menu')).startswith(app.theme_button._w)
finally:
    root.destroy()
"""
        result = subprocess.run(
            [sys.executable, "-c", script], capture_output=True, text=True, timeout=15
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_root_app_link_does_not_retain_app_and_registers_windows(self):
        script = """
import tkinter as tk
import gc
import weakref
from lib.QQCleanerApp import QQCleanerApp

root = tk.Tk()
root.withdraw()
app = QQCleanerApp(root)
app_ref = weakref.ref(app)
window = tk.Toplevel(root)
root.app.register_toplevel(window)
assert window in app._toplevels
root.destroy()
del app
gc.collect()
assert app_ref() is None
"""
        result = subprocess.run(
            [sys.executable, "-c", script], capture_output=True, text=True,
            cwd=Path(__file__).resolve().parents[1], timeout=15
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_menu_commands_do_not_retain_app_after_root_destroy(self):
        script = """
import gc
import tkinter as tk
import weakref
from lib.QQCleanerApp import QQCleanerApp

root = tk.Tk()
root.withdraw()
app = QQCleanerApp(root)
app_ref = weakref.ref(app)
root.destroy()
del app
gc.collect()
assert app_ref() is None
"""
        result = subprocess.run(
            [sys.executable, "-c", script], capture_output=True, text=True,
            cwd=Path(__file__).resolve().parents[1], timeout=15
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_root_destroy_releases_tk_variables_on_main_thread(self):
        script = """
import tkinter as tk
from lib.QQCleanerApp import QQCleanerApp

root = tk.Tk()
root.withdraw()
app = QQCleanerApp(root)
root.destroy()
assert app.theme_preference is None
assert app.root_path is None
assert app.include_images is None
assert app.include_videos is None
"""
        result = subprocess.run(
            [sys.executable, "-c", script], capture_output=True, text=True,
            cwd=Path(__file__).resolve().parents[1], timeout=15
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_long_source_does_not_push_controls_outside_minimum_window(self):
        script = """
import tkinter as tk
from lib.QQCleanerApp import QQCleanerApp
from lib.media_types import DataSource, DiscoveryResult, ScanTarget
root = tk.Tk()
try:
    app = QQCleanerApp(root)
    path = 'C:/' + ('long directory name/' * 20) + '12345'
    source = DataSource('12345', 'ntqq', path, ['manual selection: ' + path],
                        [ScanTarget(path + '/Pic', 'image', 'ntqq', path + '/Pic')])
    app.apply_discovery(DiscoveryResult([source], []))
    root.geometry('960x560')
    for lang in ('zh', 'en'):
        app.set_language(lang)
        root.update()
        for widget in (app.folder_entry, app.source_selector, app.auto_select_button,
                       app.select_folder_button, app.source_details_button,
                       app.scan_button, app.delete_button, app.tree):
            left = widget.winfo_rootx() - root.winfo_rootx()
            assert left >= 0, (lang, str(widget), left)
            assert left + widget.winfo_width() <= root.winfo_width(), (lang, str(widget), left, widget.winfo_width(), root.winfo_width())
        assert sum(app.tree.column(c, 'width') for c in ('#0',) + app.tree['columns']) <= app.tree.winfo_width()
finally:
    root.update_idletasks()
    root.destroy()
"""
        result = subprocess.run([sys.executable, '-c', script],
                                cwd=Path(__file__).resolve().parents[1],
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_results_tree_keeps_extended_selection_mode(self):
        script = """
import tkinter as tk
from lib.QQCleanerApp import QQCleanerApp

root = tk.Tk()
root.withdraw()
try:
    app = QQCleanerApp(root)
    assert str(app.tree.cget('selectmode')) == 'extended'
finally:
    root.destroy()
"""
        result = subprocess.run(
            [sys.executable, '-c', script],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
