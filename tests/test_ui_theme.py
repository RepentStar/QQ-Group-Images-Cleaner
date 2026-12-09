import tkinter as tk
import unittest
from tkinter import ttk

from lib.ui_theme import COLORS, configure_root, configure_toplevel


class UIThemeTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
