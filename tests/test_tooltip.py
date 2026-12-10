import tkinter as tk
import unittest
from tkinter import ttk

from lib.ToolTip import ToolTip


class ToolTipTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.widget = ttk.Entry(self.root)
        self.widget.pack()
        self.root.update_idletasks()

    def tearDown(self):
        self.root.destroy()

    def test_empty_tooltip_does_not_create_a_blank_window(self):
        tooltip = ToolTip(self.widget, '')
        tooltip.enter()
        self.root.update_idletasks()
        self.assertIsNone(tooltip.tooltip_window)
        self.assertEqual(len(self.root.winfo_children()), 1)

    def test_nonempty_tooltip_can_be_filled_after_construction(self):
        tooltip = ToolTip(self.widget, '')
        tooltip.text = 'C:/QQ/account'
        tooltip.enter()
        self.root.update_idletasks()
        try:
            self.assertIsNotNone(tooltip.tooltip_window)
            labels = [child for child in tooltip.tooltip_window.winfo_children()
                      if isinstance(child, tk.Label)]
            self.assertEqual(labels[0].cget('text'), 'C:/QQ/account')
        finally:
            tooltip.leave()


if __name__ == '__main__':
    unittest.main()
