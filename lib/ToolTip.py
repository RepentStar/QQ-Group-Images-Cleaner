from tkinter import Label, Toplevel
from lib.ui_theme import COLORS

class ToolTip:
    """Create a tooltip for a given widget."""
    def __init__(self, widget, text):
        self.widget = widget
        self.text = text
        self.tooltip_window = None
        widget.bind("<Enter>", self.enter)
        widget.bind("<Leave>", self.leave)

    def enter(self, event=None):
        if not self.text or self.tooltip_window:
            return
        x, y, _, _ = self.widget.bbox("insert")
        x += self.widget.winfo_rootx() + 25
        y += self.widget.winfo_rooty() + 20
        
        self.tooltip_window = Toplevel(self.widget)
        app = getattr(self.widget.winfo_toplevel(), 'app', None)
        register = getattr(app, 'register_toplevel', None)
        if callable(register):
            register(self.tooltip_window)
        self.tooltip_window.configure(background=COLORS['surface'])
        self.tooltip_window.wm_overrideredirect(True)
        self.tooltip_window.wm_geometry(f"+{x}+{y}")
        
        label = Label(self.tooltip_window, text=self.text, justify='left',
                      background=COLORS['surface'], foreground=COLORS['text'],
                      relief='solid', borderwidth=1,
                      font=("tahoma", "8", "normal"))
        label.pack(ipadx=1)

    def leave(self, event=None):
        if self.tooltip_window:
            self.tooltip_window.destroy()
        self.tooltip_window = None
