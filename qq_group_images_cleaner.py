#!/usr/bin/env python
# -*- encoding: utf-8 -*-

from pathlib import Path
from tkinter import PhotoImage, Tk

from lib.QQCleanerApp import QQCleanerApp
from lib.ui_theme import configure_root

if __name__ == "__main__":
    root = configure_root(Tk())
    root.withdraw()
    app = QQCleanerApp(root)
    root.update_idletasks()
    icon_path = Path(__file__).resolve().parent / "assets" / "icon.png"
    root.iconphoto(True, PhotoImage(master=root, file=str(icon_path)))
    root.deiconify()
    root.mainloop()
