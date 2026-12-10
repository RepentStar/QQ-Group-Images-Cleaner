from tkinter import ttk, Toplevel

from lib.ui_theme import configure_toplevel


class QQNumberDialog:
    """A themed modal dialog for entering a QQ account number."""

    def __init__(self, parent, title, prompt, ok_text, cancel_text):
        self.result = None
        self.top = Toplevel(parent)
        configure_toplevel(self.top)
        app = getattr(parent.winfo_toplevel(), 'app', None)
        register = getattr(app, 'register_toplevel', None)
        if callable(register):
            register(self.top)
        self.top.title(title)
        self.top.transient(parent)
        self.top.resizable(False, False)
        self.top.protocol('WM_DELETE_WINDOW', self.cancel)

        content = ttk.Frame(self.top, style='App.TFrame', padding=(24, 22, 24, 16))
        content.pack(fill='both', expand=True)

        ttk.Label(content, text=prompt, style='Section.TLabel').pack(anchor='w', pady=(0, 12))
        self.entry = ttk.Entry(content, width=34)
        self.entry.pack(fill='x', ipady=4)

        buttons = ttk.Frame(content, style='App.TFrame')
        buttons.pack(fill='x', pady=(20, 0))
        ttk.Button(buttons, text=cancel_text, style='Secondary.TButton',
                   command=self.cancel).pack(side='right', padx=(8, 0))
        ttk.Button(buttons, text=ok_text, style='Primary.TButton',
                   command=self.confirm).pack(side='right')

        self.top.bind('<Return>', self.confirm)
        self.top.bind('<Escape>', self.cancel)
        self.top.grab_set()
        self._center(parent)
        self.entry.focus_set()
        self.top.wait_window()

    def _center(self, parent):
        self.top.update_idletasks()
        width = self.top.winfo_reqwidth()
        height = self.top.winfo_reqheight()
        x = parent.winfo_rootx() + (parent.winfo_width() - width) // 2
        y = parent.winfo_rooty() + (parent.winfo_height() - height) // 2
        self.top.geometry('{}x{}+{}+{}'.format(width, height, max(0, x), max(0, y)))

    def confirm(self, event=None):
        self.result = self.entry.get()
        self.top.destroy()

    def cancel(self, event=None):
        self.top.destroy()
