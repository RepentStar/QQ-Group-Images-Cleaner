"""Shared ttk theme and palette for the application's Tk windows."""

from tkinter import TclError, ttk


COLORS = {
    "background": "#f3f5f8",
    "surface": "#ffffff",
    "border": "#d9dee7",
    "accent": "#2563eb",
    "text": "#202938",
    "muted": "#667085",
    "selection": "#dbeafe",
}

_THEME_NAME = "litera"


def _configure_styles(window):
    """Install named styles using Tk's standard ttk style API."""
    style = ttk.Style(window)
    style.configure("App.TFrame", background=COLORS["background"])
    style.configure(
        "Surface.TFrame",
        background=COLORS["surface"],
        bordercolor=COLORS["border"],
        borderwidth=1,
        relief="solid",
    )

    style.configure(
        "Title.TLabel",
        background=COLORS["background"],
        foreground=COLORS["text"],
        font=("TkDefaultFont", 16, "bold"),
    )
    style.configure(
        "Section.TLabel",
        background=COLORS["background"],
        foreground=COLORS["text"],
        font=("TkDefaultFont", 10, "bold"),
    )
    style.configure(
        "Muted.TLabel",
        background=COLORS["background"],
        foreground=COLORS["muted"],
    )
    style.configure(
        "Surface.TLabel",
        background=COLORS["surface"],
        foreground=COLORS["text"],
    )
    style.configure(
        "Status.TLabel",
        background=COLORS["background"],
        foreground=COLORS["muted"],
        padding=(2, 4),
    )

    button_padding = (12, 7)
    style.configure(
        "Primary.TButton",
        background=COLORS["accent"],
        foreground=COLORS["surface"],
        padding=button_padding,
        borderwidth=0,
    )
    style.map(
        "Primary.TButton",
        background=[("disabled", "#aebbd0"), ("active", "#1d4ed8")],
        foreground=[("disabled", "#f5f7fa")],
    )
    style.configure(
        "Secondary.TButton",
        background=COLORS["surface"],
        foreground=COLORS["text"],
        padding=button_padding,
        borderwidth=1,
        relief="solid",
    )
    style.map(
        "Secondary.TButton",
        background=[("disabled", "#f3f4f6"), ("active", "#eef2f7")],
        foreground=[("disabled", "#98a2b3")],
    )
    style.configure(
        "Danger.TButton",
        background="#b42318",
        foreground=COLORS["surface"],
        padding=button_padding,
        borderwidth=0,
    )
    style.map(
        "Danger.TButton",
        background=[("disabled", "#d9a6a1"), ("active", "#912018")],
        foreground=[("disabled", "#f5f7fa")],
    )

    style.configure(
        "Results.Treeview",
        background=COLORS["surface"],
        fieldbackground=COLORS["surface"],
        foreground=COLORS["text"],
        bordercolor=COLORS["border"],
        rowheight=28,
    )
    style.map(
        "Results.Treeview",
        background=[("selected", COLORS["selection"])],
        foreground=[("selected", COLORS["text"])],
    )
    style.configure(
        "Results.Treeview.Heading",
        background="#edf1f6",
        foreground=COLORS["text"],
        bordercolor=COLORS["border"],
        padding=(8, 7),
        font=("TkDefaultFont", 9, "bold"),
    )
    style.map(
        "Results.Treeview.Heading",
        background=[("active", "#e4eaf2")],
    )
    return style


def configure_root(root):
    """Apply the shared light ttkbootstrap theme to an existing Tk root.

    The function intentionally accepts the ``Tk()`` object created by the
    existing entry point and returns that same object for convenient chaining.
    Repeated calls do not recreate ttkbootstrap's theme instance.
    """
    if not getattr(root, "_qq_cleaner_theme_configured", False):
        import ttkbootstrap

        ttkbootstrap.Style(theme=_THEME_NAME)
        root._qq_cleaner_theme_configured = True

    root.configure(background=COLORS["background"])
    _configure_styles(root)
    return root


def configure_toplevel(window):
    """Set a matching background and ensure shared styles exist for a window.

    This also works when a dialog is created under plain ``tkinter.Tk`` in
    isolation, such as in tests that do not initialize the application root.
    """
    try:
        window.configure(background=COLORS["background"])
    except TclError:
        # Some ttk widgets do not expose a configurable background option.
        pass
    _configure_styles(window)
    return window
