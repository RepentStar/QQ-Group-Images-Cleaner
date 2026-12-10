import json
import os
import sys
import subprocess
import tempfile
import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest import mock
from tkinter import ttk

from lib import ui_theme
from lib.ui_theme import COLORS, configure_root, configure_toplevel


class UIThemeTests(unittest.TestCase):
    def test_combobox_destroy_handler_unsubscribes_theme_callback(self):
        script = """
import tkinter as tk
from tkinter import ttk
from lib import ui_theme
from ttkbootstrap.publisher import Publisher

root = tk.Tk()
root.withdraw()
try:
    ui_theme.configure_root(root)
    combo = ttk.Combobox(root)
    combo_path = str(combo)
    combo.configure(values=('one', 'two'))
    assert combo_path in Publisher._Publisher__subscribers
    combo.destroy()
    root.update_idletasks()
    assert combo_path not in Publisher._Publisher__subscribers
finally:
    root.destroy()
"""
        result = subprocess.run([sys.executable, '-c', script], capture_output=True,
                                text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_windows_chrome_uses_dark_dwm_attribute(self):
        calls = []

        class DwmApi:
            def DwmSetWindowAttribute(self, hwnd, attribute, value, size):
                calls.append((hwnd, attribute, value.value, size))
                return 0

        fake_ctypes = SimpleNamespace(
            c_int=lambda value: SimpleNamespace(value=value),
            byref=lambda value: value,
            sizeof=lambda value: 4,
            windll=SimpleNamespace(dwmapi=DwmApi()),
        )
        window = SimpleNamespace(winfo_id=lambda: 1234)
        with mock.patch.object(ui_theme.sys, 'platform', 'win32'), \
                mock.patch.object(ui_theme, '_ACTIVE_THEME', 'dark'), \
                mock.patch.dict('sys.modules', {'ctypes': fake_ctypes}):
            ui_theme.apply_window_chrome(window)
        self.assertEqual(calls, [(1234, 20, 1, 4)])

    def test_root_and_toplevel_use_shared_theme(self):
        root = tk.Tk()
        root.withdraw()
        try:
            self.assertIs(configure_root(root), root)

            style = ttk.Style(root)
            self.assertEqual(
                style.lookup("App.TFrame", "background"),
                COLORS["background"],
            )
            self.assertEqual(
                style.lookup("Surface.TFrame", "background"),
                COLORS["surface"],
            )
            self.assertEqual(
                style.lookup("Primary.TButton", "background"),
                COLORS["accent"],
            )

            window = tk.Toplevel(root)
            self.assertIs(configure_toplevel(window), window)
            self.assertEqual(window.cget("background"), COLORS["background"])
            self.assertEqual(
                style.lookup("Results.Treeview", "fieldbackground"),
                COLORS["surface"],
            )
        finally:
            root.destroy()

    def test_system_theme_maps_windows_registry_values(self):
        for value, expected in ((0, "dark"), (1, "light")):
            with self.subTest(value=value):
                registry = mock.MagicMock()
                registry.QueryValueEx.return_value = (value, 4)
                with mock.patch.object(ui_theme.sys, "platform", "win32"), mock.patch.dict(
                    "sys.modules", {"winreg": registry}
                ):
                    self.assertEqual(ui_theme.get_system_theme(), expected)

    def test_system_theme_falls_back_to_light_off_windows_or_on_registry_error(self):
        with mock.patch.object(ui_theme.sys, "platform", "linux"):
            self.assertEqual(ui_theme.get_system_theme(), "light")

        registry = mock.MagicMock()
        registry.OpenKey.side_effect = OSError("registry unavailable")
        with mock.patch.object(ui_theme.sys, "platform", "win32"), mock.patch.dict(
            "sys.modules", {"winreg": registry}
        ):
            self.assertEqual(ui_theme.get_system_theme(), "light")

    def test_preference_loader_defaults_to_auto_for_missing_or_invalid_json(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "settings.json")
            with mock.patch.object(ui_theme, "_settings_path", return_value=path):
                self.assertEqual(ui_theme.load_theme_preference(), "auto")
                with open(path, "w") as settings:
                    settings.write("{")
                self.assertEqual(ui_theme.load_theme_preference(), "auto")
                with open(path, "w") as settings:
                    json.dump({"theme": "sepia"}, settings)
                self.assertEqual(ui_theme.load_theme_preference(), "auto")

    def test_preference_is_persisted_and_invalid_values_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "settings.json")
            with mock.patch.object(ui_theme, "_settings_path", return_value=path):
                ui_theme.save_theme_preference("dark")
                self.assertEqual(ui_theme.load_theme_preference(), "dark")
                with open(path) as settings:
                    self.assertEqual(json.load(settings), {"theme": "dark"})
                with self.assertRaises(ValueError):
                    ui_theme.save_theme_preference("sepia")

    def test_preferences_are_saved_under_appdata_and_failed_replace_preserves_file(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch.dict(
            os.environ, {"APPDATA": directory}
        ):
            path = os.path.join(directory, "QQ-Group-Images-Cleaner", "settings.json")
            for preference in ("auto", "light", "dark"):
                ui_theme.save_theme_preference(preference)
                self.assertEqual(ui_theme.load_theme_preference(), preference)
            with mock.patch.object(ui_theme.os, "replace", side_effect=OSError("locked")):
                with self.assertRaises(OSError):
                    ui_theme.save_theme_preference("light")
            with open(path) as settings:
                self.assertEqual(json.load(settings), {"theme": "dark"})
            self.assertEqual(os.listdir(os.path.dirname(path)), ["settings.json"])

    def test_startup_and_live_theme_switch_update_standard_controls(self):
        script = """
import tkinter as tk
from tkinter import ttk
from unittest import mock
from lib import ui_theme

root = tk.Tk()
root.withdraw()
try:
    with mock.patch.object(ui_theme, 'load_theme_preference', return_value='auto'), \
            mock.patch.object(ui_theme, 'get_system_theme', return_value='dark'):
        ui_theme.configure_root(root)
    entry = ttk.Entry(root)
    combo = ttk.Combobox(root, state='readonly')
    checkbox = ttk.Checkbutton(root)
    style = ttk.Style(root)
    assert root.cget('background') == ui_theme.COLORS['background']
    assert style.lookup(entry.cget('style') or 'TEntry', 'fieldbackground') == ui_theme.COLORS['surface']
    assert style.lookup(combo.cget('style') or 'TCombobox', 'fieldbackground', ('readonly',)) == ui_theme.COLORS['selection']
    import ttkbootstrap
    assert ttkbootstrap.Style().colors.primary == ui_theme.COLORS['accent']
    ui_theme.apply_theme(root, 'light')
    with mock.patch.object(ui_theme, 'load_theme_preference', side_effect=AssertionError('reloaded preference')):
        assert ui_theme.configure_root(root) is root
    assert root.cget('background') == '#f3f5f8'
    ui_theme.apply_theme(root, 'dark')
    assert style.lookup(entry.cget('style') or 'TEntry', 'fieldbackground') == ui_theme.COLORS['surface']
finally:
    root.destroy()
"""
        result = subprocess.run(
            [sys.executable, "-c", script], capture_output=True, text=True, timeout=15
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_resolve_theme_uses_manual_preference_before_system_theme(self):
        self.assertEqual(ui_theme.resolve_theme("auto", "dark"), "dark")
        self.assertEqual(ui_theme.resolve_theme("auto", "light"), "light")
        self.assertEqual(ui_theme.resolve_theme("dark", "light"), "dark")
        self.assertEqual(ui_theme.resolve_theme("light", "dark"), "light")
        self.assertEqual(ui_theme.resolve_theme("invalid", "dark"), "light")

    def test_dark_palette_updates_shared_style_lookups(self):
        script = """
import tkinter as tk
from tkinter import ttk
from lib.ui_theme import COLORS, apply_theme

root = tk.Tk()
root.withdraw()
try:
    apply_theme(root, 'dark')
    style = ttk.Style(root)
    assert COLORS['background'] == '#171717'
    assert style.lookup('App.TFrame', 'background') == COLORS['background']
    assert style.lookup('Surface.TFrame', 'background') == COLORS['surface']
    assert style.lookup('Primary.TButton', 'background') == COLORS['accent']
    assert style.lookup('Results.Treeview', 'fieldbackground') == COLORS['surface']
    assert style.lookup('Results.Treeview', 'background', ('selected',)) == COLORS['selection']
finally:
    root.destroy()
"""
        result = subprocess.run(
            [sys.executable, "-c", script], capture_output=True, text=True, timeout=15
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
