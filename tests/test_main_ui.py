from pathlib import Path
import subprocess
import sys
import unittest


class MainUITests(unittest.TestCase):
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
