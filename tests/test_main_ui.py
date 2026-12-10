from pathlib import Path
import subprocess
import sys
import unittest


class MainUITests(unittest.TestCase):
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
