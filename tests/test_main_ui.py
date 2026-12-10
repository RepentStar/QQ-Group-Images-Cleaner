from pathlib import Path
import subprocess
import sys
import unittest


class MainUITests(unittest.TestCase):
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
