"""Shared ttk theme and palette for the application's Tk windows."""

import json
import os
import sys
import tempfile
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

_LIGHT_COLORS = dict(COLORS)
_DARK_COLORS = {
    "background": "#171717",
    "surface": "#242424",
    "border": "#414141",
    "accent": "#d6ad55",
    "text": "#f2eee5",
    "muted": "#b0aaa0",
    "selection": "#6b5428",
}
_ACTIVE_THEME = "light"

_THEME_NAME = "litera"
_DARK_THEME_NAME = "qq-cleaner-dark"


def _configure_styles(window):
    """Install named styles using Tk's standard ttk style API."""
    style = ttk.Style(window)
    dark = _ACTIVE_THEME == "dark"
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
        background=[("disabled", "#665c46" if dark else "#aebbd0"),
                    ("active", "#e5c477" if dark else "#1d4ed8")],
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
        background=[("disabled", COLORS["background"] if dark else "#f3f4f6"),
                    ("active", COLORS["border"] if dark else "#eef2f7")],
        foreground=[("disabled", "#98a2b3")],
    )
    style.configure(
        "Danger.TButton",
        background="#b42318",
        foreground="#ffffff",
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
        background=COLORS["background"] if dark else "#edf1f6",
        foreground=COLORS["text"],
        bordercolor=COLORS["border"],
        padding=(8, 7),
        font=("TkDefaultFont", 9, "bold"),
    )
    style.map(
        "Results.Treeview.Heading",
        background=[("active", COLORS["border"] if dark else "#e4eaf2")],
    )
    return style


def configure_root(root):
    """Apply the persisted shared theme to an existing Tk root.

    The function intentionally accepts the ``Tk()`` object created by the
    existing entry point and returns that same object for convenient chaining.
    Repeated calls do not recreate ttkbootstrap's theme instance.
    """
    if not getattr(root, "_qq_cleaner_theme_configured", False):
        apply_theme(root, resolve_theme(load_theme_preference()))
    else:
        apply_theme(root, _ACTIVE_THEME)
    return root


def _install_combobox_theme_cleanup(root):
    """Remove ttkbootstrap's global theme callback when a Combobox is destroyed."""
    if getattr(root, "_qq_cleaner_combobox_cleanup", False):
        return

    from ttkbootstrap.publisher import Publisher

    def unsubscribe(event):
        Publisher.unsubscribe(str(event.widget))

    root.bind_class("TCombobox", "<Destroy>", unsubscribe, add="+")
    root._qq_cleaner_combobox_cleanup = True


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
    apply_window_chrome(window)
    return window


def apply_window_chrome(window) -> None:
    """Match the native Windows title bar to the active application theme."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        value = ctypes.c_int(1 if _ACTIVE_THEME == "dark" else 0)
        dwmapi = ctypes.windll.dwmapi
        for attribute in (20, 19):
            result = dwmapi.DwmSetWindowAttribute(
                window.winfo_id(), attribute, ctypes.byref(value), ctypes.sizeof(value)
            )
            if result == 0:
                break
    except (AttributeError, OSError, TclError):
        # Older Windows versions and non-native test windows may lack DWM support.
        pass


def get_system_theme() -> str:
    """Return the Windows application theme, falling back to light."""
    if sys.platform != "win32":
        return "light"
    try:
        import winreg

        key_path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            value, _value_type = winreg.QueryValueEx(key, "AppsUseLightTheme")
        return "light" if value == 1 else "dark" if value == 0 else "light"
    except (ImportError, OSError, AttributeError):
        return "light"


def _settings_path():
    appdata = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(appdata, "QQ-Group-Images-Cleaner", "settings.json")


def load_theme_preference() -> str:
    """Load the saved theme choice, defaulting to automatic system mode."""
    try:
        with open(_settings_path(), "r", encoding="utf-8") as settings:
            preference = json.load(settings).get("theme")
        return preference if preference in ("auto", "light", "dark") else "auto"
    except (IOError, ValueError, TypeError, AttributeError):
        return "auto"


def save_theme_preference(preference: str) -> None:
    """Persist a validated theme choice using an atomic file replacement."""
    if preference not in ("auto", "light", "dark"):
        raise ValueError("theme preference must be auto, light, or dark")
    path = _settings_path()
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=directory, delete=False) as settings:
            temporary_path = settings.name
            json.dump({"theme": preference}, settings)
        os.replace(temporary_path, path)
    finally:
        if temporary_path and os.path.exists(temporary_path):
            os.remove(temporary_path)


def resolve_theme(preference: str, system_theme: str = None) -> str:
    """Resolve automatic mode from the system; invalid values use light."""
    if preference == "auto":
        preference = get_system_theme() if system_theme is None else system_theme
    return "dark" if preference == "dark" else "light"


def apply_theme(root, theme: str) -> None:
    """Apply the selected palette to a root window and shared ttk styles."""
    global _ACTIVE_THEME
    _install_combobox_theme_cleanup(root)
    _ACTIVE_THEME = "dark" if theme == "dark" else "light"
    COLORS.clear()
    COLORS.update(_DARK_COLORS if _ACTIVE_THEME == "dark" else _LIGHT_COLORS)

    import ttkbootstrap
    from ttkbootstrap.style import ThemeDefinition

    style = ttkbootstrap.Style()
    if _DARK_THEME_NAME not in style.theme_names():
        style.register_theme(ThemeDefinition(_DARK_THEME_NAME, {
            "primary": _DARK_COLORS["accent"],
            "secondary": _DARK_COLORS["muted"],
            "success": "#6da77b",
            "info": "#86a7bf",
            "warning": _DARK_COLORS["accent"],
            "danger": "#b42318",
            "light": _DARK_COLORS["text"],
            "dark": _DARK_COLORS["background"],
            "bg": _DARK_COLORS["background"],
            "fg": _DARK_COLORS["text"],
            "selectbg": _DARK_COLORS["selection"],
            "selectfg": _DARK_COLORS["text"],
            "border": _DARK_COLORS["border"],
            "inputfg": _DARK_COLORS["text"],
            "inputbg": _DARK_COLORS["surface"],
            "active": _DARK_COLORS["border"],
        }, themetype="dark"))
    theme_name = _DARK_THEME_NAME if _ACTIVE_THEME == "dark" else _THEME_NAME
    if style.theme_use() != theme_name:
        style.theme_use(theme_name)
    root.configure(background=COLORS["background"])
    _configure_styles(root)
    apply_window_chrome(root)
    root._qq_cleaner_theme_configured = True
