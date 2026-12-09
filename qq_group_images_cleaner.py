#!/usr/bin/env python
# -*- encoding: utf-8 -*-

from tkinter import Tk
from lib.QQCleanerApp import QQCleanerApp 
from lib.ui_theme import configure_root

if __name__ == "__main__":
    root = configure_root(Tk())
    app = QQCleanerApp(root)
    root.mainloop()
