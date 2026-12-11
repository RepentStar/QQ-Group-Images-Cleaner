import os
import threading
import queue
import gc
import weakref
from datetime import datetime
from collections import defaultdict
from pathlib import Path
from tkinter import (filedialog, messagebox, ttk, BooleanVar, StringVar, Menu, Text,
                     Toplevel, Frame, Menubutton, W, E, N, S, TclError)
from lib.ImportCheck import import_PIL
from lib.ConfirmationDialog import ConfirmationDialog
from lib.QQNumberDialog import QQNumberDialog
from lib.ThumbnailViewerWindow import ThumbnailViewerWindow
from lib.i18n import I18N_STRINGS
from lib.ui_theme import (COLORS, configure_root, configure_toplevel, apply_theme,
                          apply_window_chrome, load_theme_preference, save_theme_preference,
                          resolve_theme)
from lib.ToolTip import ToolTip

Image, ImageTk = import_PIL()


def _scan_worker(targets, generation, events):
    """Filesystem work owns only immutable scope values and a plain queue."""
    from lib.media_scan import scan_targets
    from lib.media_types import ScanResult
    if gc.isenabled():
        gc.disable()
    try:
        result = scan_targets(targets, lambda current, total:
                             events.put(('scan_progress', generation, (current, total))))
    except Exception as error:
        result = ScanResult([], {}, [str(error)])
    finally:
        events.put(('scan_done', generation, result))


def _delete_worker(records, events):
    from lib.media_scan import delete_media_files
    from lib.media_types import DeletionResult
    try:
        result = delete_media_files(records, lambda current, total:
                                    events.put(('delete_progress', None, (current, total))))
    except Exception:
        result = DeletionResult([], [record.path for record in records])
    events.put(('delete_done', None, result))


class QQCleanerApp:
    def __init__(self, root):
        self.root = configure_root(root)
        self.root.app = weakref.proxy(self)
        self.lang = 'zh'  # Default language is Chinese
        self._deletion_active = False
        self._operation_active = False
        self._scan_active = False
        self._closing = False
        self._closed = False
        self._close_id = None
        self._scan_generation = 0
        self._events = queue.Queue()
        self.sources = []
        self.selected_source = None
        self.discovery_diagnostics = []
        self.scan_errors = []
        self.media_files = {}
        self.theme_preference = StringVar(master=self.root, value=load_theme_preference())
        self._toplevels = set()

        # --- Data Storage ---
        self.file_data = defaultdict(lambda: defaultdict(lambda: {'size': 0, 'paths': []}))
        self.root_path = StringVar(master=self.root)
        self.include_images = BooleanVar(master=self.root, value=True)
        self.include_videos = BooleanVar(master=self.root, value=True)

        self.setup_ui()
        self.update_ui_language()
        self.set_operation_active(False)
        self._refresh_window_colors(self.root)
        self.root.protocol('WM_DELETE_WINDOW', self._request_close)
        self.root.bind('<Destroy>', self._on_root_destroy, add='+')
        self._poll_id = self.root.after(40, self._poll_events)

    def _(self, key, *args, **kwargs):
        """Simple text translation helper."""
        return I18N_STRINGS[self.lang].get(key, key).format(*args, **kwargs)

    def set_language(self, lang_code):
        """Set the application language and update UI."""
        self.lang = lang_code
        self.update_ui_language()

    def register_toplevel(self, window):
        if not hasattr(self, '_toplevels'):
            self._toplevels = set()
        self._toplevels.add(window)
        window.bind('<Destroy>', lambda event, w=window: self._unregister_toplevel(w)
                    if event.widget is w else None, add='+')

    def _unregister_toplevel(self, window):
        getattr(self, '_toplevels', set()).discard(window)

    def _refresh_window_colors(self, window):
        palette = COLORS
        apply_window_chrome(window)
        import tkinter
        def visit(widget):
            try:
                if isinstance(widget, Menu):
                    widget.configure(background=palette['surface'], foreground=palette['text'],
                                     activebackground=palette['selection'], activeforeground=palette['text'])
                    for index in range(widget.index('end') + 1 if widget.index('end') is not None else 0):
                        try:
                            submenu = widget.nametowidget(widget.entrycget(index, 'menu'))
                        except (TclError, KeyError):
                            continue
                        visit(submenu)
                elif isinstance(widget, tkinter.Widget):
                    options = widget.keys()
                    values = {}
                    for option, color in (('background', palette['background']),
                                          ('bg', palette['background']),
                                          ('foreground', palette['text']), ('fg', palette['text']),
                                          ('highlightbackground', palette['border']),
                                          ('insertbackground', palette['text'])):
                        if option in options:
                            values[option] = color
                    if widget in (getattr(self, 'menu_bar', None),
                                  getattr(self, 'language_button', None),
                                  getattr(self, 'theme_button', None)):
                        if 'background' in options:
                            values['background'] = palette['surface']
                        if 'bg' in options:
                            values['bg'] = palette['surface']
                    if isinstance(widget, (Text,)):
                        values.update(background=palette['surface'], foreground=palette['text'])
                    if values:
                        widget.configure(**values)
            except (TclError, RuntimeError):
                return
            try:
                children = widget.winfo_children()
            except TclError:
                return
            for child in children:
                visit(child)
        visit(window)
        try:
            menu_name = window.cget('menu')
        except TclError:
            menu_name = ''
        if menu_name:
            try:
                visit(window.nametowidget(menu_name))
            except (TclError, KeyError):
                pass
        menus = [getattr(self, 'menubar', None), getattr(self, 'language_menu', None),
                 getattr(self, 'theme_menu', None), getattr(self, 'tree_menu', None)]
        menus.extend(getattr(window, '_qq_cleaner_menus', ()))
        for menu in menus:
            if menu is not None:
                visit(menu)

    def set_theme_preference(self, preference: str) -> None:
        save_failed = False
        try:
            save_theme_preference(preference)
        except OSError:
            save_failed = True
        self.theme_preference.set(preference)
        apply_theme(self.root, resolve_theme(preference))
        self._refresh_window_colors(self.root)
        for window in tuple(getattr(self, '_toplevels', ())):
            try:
                if window.winfo_exists():
                    self._refresh_window_colors(window)
            except TclError:
                self._unregister_toplevel(window)
        if save_failed:
            messagebox.showwarning(self._('theme_menu'), self._('theme_save_warning'), parent=self.root)

    def setup_ui(self):
        """Initialize the GUI application."""
        # --- Menu Bar ---
        menubar = Menu(self.root)
        app_ref = weakref.proxy(self)
        self.menubar = menubar

        self.menu_bar = Frame(self.root, background=COLORS['surface'], height=36,
                              bd=0, highlightthickness=0)
        self.menu_bar.pack(fill='x')
        self.menu_bar.pack_propagate(False)
        menu_button_options = {
            'background': COLORS['surface'],
            'foreground': COLORS['text'],
            'activebackground': COLORS['selection'],
            'activeforeground': COLORS['text'],
            'relief': 'flat',
            'borderwidth': 0,
            'highlightthickness': 0,
            'padx': 10,
            'pady': 5,
            'font': ('TkDefaultFont', 10),
        }
        self.language_button = Menubutton(self.menu_bar, text=self._('language_menu'),
                                          **menu_button_options)
        self.language_button.pack(side='left', fill='y')
        self.language_menu = Menu(self.language_button, tearoff=0)
        self.language_menu.add_command(label="中文", command=lambda app=app_ref: app.set_language('zh'))
        self.language_menu.add_command(label="English", command=lambda app=app_ref: app.set_language('en'))
        self.language_button.config(menu=self.language_menu)
        self.theme_button = Menubutton(self.menu_bar, text=self._('theme_menu'), **menu_button_options)
        self.theme_button.pack(side='left', fill='y')
        self.theme_menu = Menu(self.theme_button, tearoff=0)
        for index, preference in enumerate(('auto', 'light', 'dark')):
            self.theme_menu.add_radiobutton(label=self._('theme_' + preference),
                                             variable=self.theme_preference, value=preference,
                                             command=lambda p=preference, app=app_ref: app.set_theme_preference(p))
        self.theme_button.config(menu=self.theme_menu)
        
        self.root.minsize(960, 560)
        self.root.configure(padx=0, pady=0)

        app_frame = ttk.Frame(self.root, style='App.TFrame', padding=(20, 16, 20, 12))
        app_frame.pack(fill='both', expand=True)
        app_frame.grid_columnconfigure(0, weight=1)
        app_frame.grid_rowconfigure(2, weight=1)

        header = ttk.Frame(app_frame, style='App.TFrame')
        header.grid(row=0, column=0, sticky='ew', pady=(0, 14))
        self.title_label = ttk.Label(header, text=self._('window_title'), style='Title.TLabel')
        self.title_label.pack(anchor='w')

        top_frame = ttk.Frame(app_frame, style='Surface.TFrame', padding=(14, 12))
        top_frame.grid(row=1, column=0, sticky='ew', pady=(0, 12))
        top_frame.grid_columnconfigure(1, weight=1)
        top_frame.grid_columnconfigure(0, weight=0)
        top_frame.grid_columnconfigure(2, weight=0)
        top_frame.grid_columnconfigure(3, weight=0)

        self.folder_label = ttk.Label(top_frame, style='Surface.TLabel')
        self.folder_label.grid(row=0, column=0, sticky='w', padx=(0, 10))
        self.folder_entry = ttk.Entry(top_frame, textvariable=self.root_path, state='readonly', width=1)
        self.folder_entry.grid(row=0, column=1, sticky='ew', padx=(0, 10))

        self.auto_select_button = ttk.Button(top_frame, command=self.auto_select_folder, style='Secondary.TButton')
        self.auto_select_button.grid(row=0, column=2, padx=(0, 6))
        self.select_folder_button = ttk.Button(top_frame, command=self.select_folder, style='Secondary.TButton')
        self.select_folder_button.grid(row=0, column=3)

        self.source_label = ttk.Label(top_frame, style='Surface.TLabel')
        self.source_label.grid(row=1, column=0, sticky='w', pady=(10, 0))
        self.source_selector = ttk.Combobox(top_frame, state='readonly', width=1)
        self.source_selector.grid(row=1, column=1, columnspan=2, sticky='ew', padx=(0, 6), pady=(10, 0))
        self.source_selector.bind('<<ComboboxSelected>>', self.on_source_changed)
        self.source_details_button = ttk.Button(top_frame, command=self.show_source_details,
                                                style='Secondary.TButton')
        self.source_details_button.grid(row=1, column=3, sticky='e', pady=(10, 0))
        self.source_tooltip = ToolTip(self.source_selector, '')
        self.path_tooltip = ToolTip(self.folder_entry, '')
        self.scope_label = ttk.Label(top_frame, style='Surface.TLabel')
        self.scope_label.grid(row=2, column=0, sticky='w', pady=(8, 0))
        scope = ttk.Frame(top_frame, style='Surface.TFrame')
        scope.grid(row=2, column=1, columnspan=3, sticky='w', pady=(8, 0))
        self.image_checkbox = ttk.Checkbutton(scope, variable=self.include_images,
                                             command=self.on_categories_changed)
        self.image_checkbox.pack(side='left', padx=(0, 12))
        self.video_checkbox = ttk.Checkbutton(scope, variable=self.include_videos,
                                             command=self.on_categories_changed)
        self.video_checkbox.pack(side='left')
        self.scope_note = ttk.Label(top_frame, style='Surface.TLabel', wraplength=620)
        self.scope_note.grid(row=3, column=1, columnspan=3, sticky='w', pady=(6, 0))

        mid_frame = ttk.Frame(app_frame, style='Surface.TFrame', padding=(8, 8))
        mid_frame.grid(row=2, column=0, sticky='nsew', pady=(0, 12))
        mid_frame.grid_rowconfigure(0, weight=1)
        mid_frame.grid_columnconfigure(0, weight=1)

        self.tree = ttk.Treeview(mid_frame, columns=('month', 'images', 'videos', 'thumbnails', 'size', 'count'),
                                 show='tree headings', style='Results.Treeview')
        self.tree.column('#0', width=32, minwidth=32, stretch=False, anchor='center')
        self.tree.heading('#0', text='')
        self.tree.column('month', width=190, minwidth=160, anchor='w')
        for column in ('images', 'videos', 'thumbnails', 'count'):
            self.tree.column(column, width=110, minwidth=95, anchor='e')
        self.tree.column('size', width=130, minwidth=110, anchor='e')
        vsb = ttk.Scrollbar(mid_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.grid(row=0, column=0, sticky=N+S+W+E)
        vsb.grid(row=0, column=1, sticky=N+S, padx=(6, 0))
        self.tree.bind("<Double-1>", self.on_tree_double_click)
        self.tree.bind("<Button-3>", self.on_tree_right_click)
        self._context_month = None
        self._context_months = []
        self.tree_menu = Menu(self.root, tearoff=0)
        self.tree_menu.add_command(label="", command=self.tree_delete_month)
        bottom_frame = ttk.Frame(app_frame, style='App.TFrame')
        bottom_frame.grid(row=3, column=0, sticky='ew', pady=(0, 10))

        self.scan_button = ttk.Button(bottom_frame, command=self.start_scan, state='disabled',
                                      style='Primary.TButton')
        self.scan_button.pack(side='left')

        actions_frame = ttk.Frame(bottom_frame, style='App.TFrame')
        actions_frame.pack(side='right')
        self.delete_label = ttk.Label(actions_frame, style='Muted.TLabel')
        self.delete_label.pack(side='left', padx=(0, 8))
        self.year_spinbox = ttk.Spinbox(actions_frame, from_=2000, to=datetime.now().year, width=6)
        self.year_spinbox.pack(side='left')
        self.month_spinbox = ttk.Spinbox(actions_frame, from_=1, to=12, width=4)
        self.month_spinbox.pack(side='left', padx=(6, 8))
        self.year_spinbox.delete(0, 'end'); self.year_spinbox.insert(0, str(datetime.now().year))
        self.month_spinbox.delete(0, 'end'); self.month_spinbox.insert(0, str(datetime.now().month))
        
        self.delete_button = ttk.Button(actions_frame, command=self.start_delete, state='disabled',
                                        style='Danger.TButton')
        self.delete_button.pack(side='left')

        status_frame = ttk.Frame(app_frame, style='App.TFrame', padding=(2, 2))
        status_frame.grid(row=4, column=0, sticky='ew')
        status_frame.grid_columnconfigure(0, weight=1)
        self.progress = ttk.Progressbar(status_frame, orient='horizontal', mode='determinate')
        self.progress.pack(side='right', padx=(12, 0))
        self.status_label = ttk.Label(status_frame, text="", anchor='w', style='Status.TLabel', width=1)
        self.status_label.pack(fill='x')

    def update_ui_language(self):
        """Update all text elements in the UI to the current language."""
        self.root.title(self._('window_title'))
        self.title_label.config(text=self._('window_title'))
        self.language_button.config(text=self._('language_menu'))
        self.theme_button.config(text=self._('theme_menu'))
        for index, preference in enumerate(('auto', 'light', 'dark')):
            self.theme_menu.entryconfig(index, label=self._('theme_' + preference))
        
        self.folder_label.config(text=self._('folder_label'))
        self.select_folder_button.config(text=self._('select_folder_btn'))
        self.auto_select_button.config(text=self._('auto_select_folder_btn'))
        self.source_label.config(text=self._('source_label'))
        self.source_details_button.config(text=self._('source_details_btn'))
        self.scope_label.config(text=self._('scope_label'))
        self.image_checkbox.config(text=self._('media_images'))
        self.video_checkbox.config(text=self._('media_videos'))
        self.scope_note.config(text=self._('scope_note'))
        selected_index = self.sources.index(self.selected_source) if self.selected_source in self.sources else -1
        self.source_selector.config(values=self.source_choices())
        if selected_index >= 0:
            self.source_selector.current(selected_index)
        self.scan_button.config(text=self._('scan_files_btn'))
        self.delete_label.config(text=self._('delete_prompt'))
        self.delete_button.config(text=self._('delete_files_btn'))
        
        self.tree.heading('month', text=self._('tree_month'))
        self.tree.heading('size', text=self._('tree_size'))
        self.tree.heading('count', text=self._('tree_count'))
        for column in ('images', 'videos', 'thumbnails'):
            self.tree.heading(column, text=self._('tree_' + column), anchor='e')
        self.tree.heading('month', anchor='w')
        self.tree.heading('size', anchor='e')
        self.tree.heading('count', anchor='e')

        if not self.root_path.get():
            self.status_label.config(text=self._('status_select_folder'))
        
        # Redraw treeview with translated strings if data exists
        if self.file_data:
            self.update_treeview()


    def select_folder(self):
        """Resolve a manually selected QQ storage scope."""
        if self._operation_active:
            return
        path = filedialog.askdirectory(title=self._('select_folder_title'))
        if path:
            self.set_folder_path(path)

    def auto_select_folder(self):
        """Discover NTQQ and legacy sources for an ASCII account number."""
        if self._operation_active:
            return
        qq_number = QQNumberDialog(self.root, self._('qq_number_title'),
                                   self._('prompt_qq_number'), self._('ok_btn'),
                                   self._('cancel_btn')).result
        if qq_number is None:
            return
        if not qq_number or any(char not in '0123456789' for char in qq_number):
            messagebox.showerror(self._('error_title'), self._('error_invalid_account'))
            return
        from lib.qq_storage import discover_sources
        roots = ([str(Path(self.selected_source.account_root).parent)]
                 if self.selected_source else None)
        self.apply_discovery(discover_sources(qq_number, roots=roots), auto_select=True)

    def get_documents_path(self):
        from lib.qq_storage import get_documents_path
        return get_documents_path()

    def set_folder_path(self, path):
        if self._operation_active:
            return
        from lib.qq_storage import resolve_selection
        self.apply_discovery(resolve_selection(path))

    def source_description(self, source):
        edition = 'NTQQ' if source.edition == 'ntqq' else self._('legacy_source')
        origin = source.discovered_from
        if not isinstance(origin, str):
            origin = ', '.join(str(item) for item in origin)
        scopes = ', '.join(target.root for target in source.targets)
        return '{} | {} | {} | {} | {}'.format(edition, source.account, source.account_root, origin, scopes)

    def source_choices(self):
        return ['{} | {} ({})'.format('NTQQ' if source.edition == 'ntqq' else self._('legacy_source'),
                                      source.account, index + 1)
                for index, source in enumerate(self.sources)]

    def show_source_details(self):
        """Compare every complete candidate before choosing a scan source."""
        if self._operation_active or not self.sources:
            return
        top = Toplevel(self.root)
        configure_toplevel(top)
        self.register_toplevel(top)
        top.title(self._('source_details_title'))
        top.transient(self.root)
        top.geometry('760x420')
        top.minsize(480, 300)
        frame = ttk.Frame(top, style='App.TFrame', padding=12)
        frame.pack(fill='both', expand=True)
        text = Text(frame, width=1, height=1, wrap='word', background=COLORS['surface'],
                    foreground=COLORS['text'], padx=10, pady=10)
        scrollbar = ttk.Scrollbar(frame, orient='vertical', command=text.yview)
        text.config(yscrollcommand=scrollbar.set)
        scrollbar.pack(side='right', fill='y')
        text.pack(fill='both', expand=True)
        for choice, source in zip(self.source_choices(), self.sources):
            text.insert('end', self._('source_details_item', choice,
                                     source.account_root,
                                     ', '.join(source.discovered_from) if not isinstance(source.discovered_from, str)
                                     else source.discovered_from,
                                     '\n'.join(target.root for target in source.targets)) + '\n\n')
        text.config(state='disabled')
        return top

    def apply_discovery(self, result, auto_select=False):
        if self._operation_active:
            return
        self.sources = list(result.sources)
        self.discovery_diagnostics = list(result.diagnostics)
        self.selected_source = None
        self.source_tooltip.text = ''
        self.path_tooltip.text = ''
        self.root_path.set('')
        self.source_selector.set('')
        self.source_selector.config(values=self.source_choices())
        self.invalidate_results()
        if len(self.sources) == 1:
            self.source_selector.current(0)
            self.on_source_changed()
        elif self.sources and auto_select:
            selected_index = next((index for index, source in enumerate(self.sources)
                                   if source.edition == 'legacy'), 0)
            self.source_selector.current(selected_index)
            self.on_source_changed()
            edition = (self._('legacy_source') if self.selected_source.edition == 'legacy'
                       else 'NTQQ')
            self.status_label.config(text=self._('status_auto_selected', len(self.sources), edition))
        elif self.sources:
            self.status_label.config(text=self._('status_choose_source', len(self.sources)))
        else:
            diagnostics = '\n'.join(str(item) for item in self.discovery_diagnostics)
            messagebox.showwarning(self._('error_find_qq_folder_title'),
                                   self._('error_find_qq_folder_msg') + '\n' + diagnostics)
        self.set_operation_active(False)

    def on_source_changed(self, event=None):
        if self._operation_active:
            return
        index = self.source_selector.current()
        self.selected_source = self.sources[index] if 0 <= index < len(self.sources) else None
        self.root_path.set(self.selected_source.account_root if self.selected_source else '')
        self.invalidate_results()
        self.set_operation_active(False)
        if self.selected_source:
            self.source_tooltip.text = self.source_description(self.selected_source)
            self.path_tooltip.text = self.selected_source.account_root
            scopes = ', '.join(target.root for target in self.selected_source.targets)
            self.status_label.config(text=self._('status_folder_selected', scopes))

    def active_targets(self):
        if not self.selected_source:
            return ()
        return tuple(target for target in self.selected_source.targets
                     if (target.category == 'video' and self.include_videos.get())
                     or (target.category in ('image', 'legacy_image') and self.include_images.get()))

    def on_categories_changed(self):
        if self._operation_active:
            return
        self.invalidate_results()
        self.set_operation_active(False)
        self.status_label.config(text=self._('status_scope_changed'))

    def invalidate_results(self):
        self._scan_generation += 1
        self.media_files.clear()
        self.file_data.clear()
        self._context_month = None
        self.delete_button.config(state='disabled')
        self.update_treeview()

    def set_operation_active(self, active):
        """Freeze every scope input, including operations initiated by a viewer."""
        if active and getattr(self, '_close_id', None):
            self.root.after_cancel(self._close_id)
            self._close_id = None
        self._operation_active = active
        for name in ('auto_select_button', 'select_folder_button', 'year_spinbox', 'month_spinbox'):
            widget = getattr(self, name, None)
            if widget is not None:
                widget.config(state='disabled' if active else 'normal')
        source = getattr(self, 'selected_source', None)
        if hasattr(self, 'source_selector'):
            self.source_selector.config(state='disabled' if active else 'readonly')
        if hasattr(self, 'source_details_button'):
            self.source_details_button.config(state='normal' if self.sources and not active else 'disabled')
        categories = {target.category for target in source.targets} if source else set()
        for name, available in (('image_checkbox', bool(categories & {'image', 'legacy_image'})),
                                ('video_checkbox', 'video' in categories)):
            widget = getattr(self, name, None)
            if widget is not None:
                widget.config(state='normal' if available and not active else 'disabled')
        can_scan = bool(self.active_targets()) if hasattr(self, 'selected_source') else True
        self.scan_button.config(state='normal' if can_scan and not active else 'disabled')
        self.delete_button.config(state='normal' if self.file_data and not active else 'disabled')
        if not active and getattr(self, '_closing', False):
            # Viewer completion still has Tk work after releasing the scope guard.
            if self._close_id is None:
                self._close_id = self.root.after_idle(self._destroy_root)

    def _request_close(self):
        self._closing = True
        if self._operation_active or self._deletion_active:
            self.root.withdraw()
        else:
            self._destroy_root()

    def _destroy_root(self):
        self._close_id = None
        if self._operation_active or self._deletion_active:
            return
        self._closed = True
        if getattr(self, '_poll_id', None):
            self.root.after_cancel(self._poll_id)
        self._release_tk_variables()
        self.root.destroy()

    def _release_tk_variables(self):
        for name in ('theme_preference', 'root_path', 'include_images', 'include_videos'):
            variable = getattr(self, name, None)
            if variable is None:
                continue
            try:
                variable._tk.globalunsetvar(variable._name)
            except (AttributeError, TclError):
                pass
            setattr(self, name, None)

    def _restore_scan_gc(self):
        if getattr(self, '_scan_gc_was_enabled', False):
            gc.enable()
            gc.collect()
        self._scan_gc_was_enabled = False

    def _on_root_destroy(self, event):
        if event.widget is self.root:
            self._closed = True
            if getattr(self, '_poll_id', None):
                self.root.after_cancel(self._poll_id)
                self._poll_id = None
            if getattr(self, '_close_id', None):
                self.root.after_cancel(self._close_id)
                self._close_id = None
            self._restore_scan_gc()
            self._release_tk_variables()

    def start_scan(self):
        if self._operation_active or self._deletion_active:
            return
        targets = self.active_targets()
        if not targets:
            messagebox.showerror(self._('error_title'), self._('error_no_folder'))
            return
        self.invalidate_results()
        self._scan_active = True
        self._scan_gc_was_enabled = gc.isenabled()
        self.set_operation_active(True)
        self.status_label.config(text=self._('status_scanning'))
        self.progress.config(mode='determinate', value=0)
        threading.Thread(target=_scan_worker, args=(targets, self._scan_generation, self._events), daemon=True).start()

    def scan_thread(self, targets, generation):
        self._scan_gc_was_enabled = gc.isenabled()
        _scan_worker(targets, generation, self._events)

    def _poll_events(self):
        if self._closed:
            return
        if self._poll_id is not None:
            self.root.after_cancel(self._poll_id)
            self._poll_id = None
        try:
            while True:
                kind, generation, payload = self._events.get_nowait()
                if kind.startswith('scan') and generation != self._scan_generation:
                    if kind == 'scan_done':
                        self._restore_scan_gc()
                    continue
                if kind == 'scan_progress':
                    current, total = payload
                    self.progress.config(maximum=max(total, 1), value=current)
                elif kind == 'scan_done':
                    self.finish_scan(payload)
                elif kind == 'delete_progress':
                    self.update_delete_progress(*payload)
                elif kind == 'delete_done':
                    self.finish_delete(payload)
                if self._closed:
                    return
        except queue.Empty:
            pass
        self._poll_id = self.root.after(40, self._poll_events)

    def rebuild_file_data(self):
        self.file_data = defaultdict(lambda: defaultdict(lambda: {
            'paths': [], 'size': 0, 'images': 0, 'videos': 0, 'thumbnails': 0}))
        for record in self.media_files.values():
            data = self.file_data[record.year][record.month]
            data['paths'].append(record.path)
            data['size'] += record.size
            column = ('thumbnails' if record.role == 'thumbnail' else
                      'videos' if record.category == 'video' else 'images')
            data[column] += 1

    def finish_scan(self, result):
        self._restore_scan_gc()
        self.media_files = {record.path: record for record in result.files}
        self.scan_errors = list(result.errors)
        self.rebuild_file_data()
        self.progress['value'] = 0
        self.update_treeview()
        month_count = sum(len(months) for months in self.file_data.values())
        skipped = sum(result.skipped_counts.values())
        status = self._('status_scan_details', month_count, len(self.media_files), skipped, len(result.errors))
        if result.errors:
            status += ' ' + '; '.join(str(error) for error in result.errors[:3])
        self.status_label.config(text=status)
        self._scan_active = False
        self.set_operation_active(False)

    def update_treeview(self):
        """Clear and repopulate the treeview with the latest file data."""
        self._context_month = None
        self._context_months = []
        if hasattr(self, 'media_files'):
            self.rebuild_file_data()
        for item in self.tree.get_children():
            self.tree.delete(item)

        sorted_years = sorted(self.file_data.keys(), reverse=True)
        for year in sorted_years:
            year_node = self.tree.insert('', 'end', values=(self._('year_prefix', year), '', '', '', '', ''), open=True)
            sorted_months = sorted(self.file_data[year].keys(), reverse=True)
            for month in sorted_months:
                data = self.file_data[year][month]
                size_mb = round(data['size'] / (1024 * 1024), 2)
                file_count = len(data['paths'])
                # Store year and month in the item's tags for later retrieval
                item_id = self.tree.insert(year_node, 'end', values=(f"  └ {month:02d}", data.get('images', file_count), data.get('videos', 0), data.get('thumbnails', 0), f"{size_mb:,.2f}", f"{file_count:,}"))
                self.tree.item(item_id, tags=(str(year), str(month)))

    def on_tree_double_click(self, event):
        """Handle double-click event on the treeview to open thumbnail viewer."""
        if self._operation_active:
            return
        item_id = self.tree.focus()
        if not item_id: return
        
        item = self.tree.item(item_id)
        tags = item.get('tags')

        if tags and len(tags) == 2:
            try:
                year, month = int(tags[0]), int(tags[1])
                paths = self.file_data.get(year, {}).get(month, {}).get('paths', [])
                if paths:
                    ThumbnailViewerWindow(self.root, self, paths, year, month)
            except (ValueError, IndexError):
                print(f"Could not parse year/month from tags: {tags}")

    def on_tree_right_click(self, event):
        """Show a month deletion action scoped to the clicked tree selection."""
        if self._operation_active:
            return
        item_id = self.tree.identify_row(event.y)
        if not item_id:
            return
        item = self.tree.item(item_id)
        tags = item.get('tags')
        if not tags or len(tags) != 2:
            return
        try:
            year, month = int(tags[0]), int(tags[1])
        except (ValueError, IndexError):
            return
        if not self.file_data.get(year, {}).get(month, {}).get('paths'):
            return

        selection = list(self.tree.selection())
        if item_id not in selection:
            selection = [item_id]
            self.tree.selection_set(item_id)

        months = []
        for selected_id in selection:
            selected_tags = self.tree.item(selected_id).get('tags')
            if not selected_tags or len(selected_tags) != 2:
                continue
            try:
                selected_year, selected_month = int(selected_tags[0]), int(selected_tags[1])
            except (ValueError, IndexError):
                continue
            if self.file_data.get(selected_year, {}).get(selected_month, {}).get('paths'):
                pair = (selected_year, selected_month)
                if pair not in months:
                    months.append(pair)

        if not months:
            return
        self._context_months = months
        self._context_month = months[0] if len(months) == 1 else None
        paths = list(dict.fromkeys(
            path for selected_year, selected_month in months
            for path in self.file_data[selected_year][selected_month]['paths']))
        if len(months) == 1:
            selected_year, selected_month = months[0]
            label = self._('context_delete_month', selected_year,
                           f"{selected_month:02d}", len(paths))
        else:
            label = self._('context_delete_selected_months', len(months), len(paths))
        self.tree_menu.entryconfig(0, label=label)
        self.tree_menu.tk_popup(event.x_root, event.y_root)

    def get_deletion_records(self, paths):
        from lib.media_scan import build_deletion_records
        return build_deletion_records(self.media_files.values(), paths)

    def execute_deletion(self, records, progress=None):
        from lib.media_scan import delete_media_files
        if records and isinstance(records[0], str):
            if hasattr(self, 'media_files'):
                raise ValueError('Record-backed deletion requires confirmation-time MediaFile snapshots')
            else:
                from lib.ThumbnailViewerWindow import delete_paths
                return delete_paths(records, progress)
        return delete_media_files(records, progress)

    def deletion_summary(self, paths):
        records = list(paths)
        if records and isinstance(records[0], str):
            records = self.get_deletion_records(records)
        source = getattr(self, 'selected_source', None)
        description = self.source_description(source) if source else self._('legacy_source')
        images = sum(r.role != 'thumbnail' and r.category != 'video' for r in records)
        videos = sum(r.role != 'thumbnail' and r.category == 'video' for r in records)
        thumbs = sum(r.role == 'thumbnail' for r in records)
        return self._('deletion_summary', description, images, videos, thumbs,
                      len(records), sum(r.size for r in records) / (1024 * 1024))

    def tree_delete_month(self):
        if getattr(self, '_deletion_active', False) or getattr(self, '_operation_active', False):
            return
        months = list(getattr(self, '_context_months', ()) or ())
        if not months and self._context_month:
            months = [self._context_month]
        months = [pair for pair in months
                  if self.file_data.get(pair[0], {}).get(pair[1], {}).get('paths')]
        paths = list(dict.fromkeys(
            path for year, month in months
            for path in self.file_data[year][month]['paths']))
        if not months or not paths:
            return
        year, month = months[0]
        if len(months) == 1:
            self._confirm_deletion(year, month, paths, 'confirm_delete_month_msg')
        else:
            self._confirm_deletion(year, month, paths, 'confirm_delete_months_msg',
                                   month_count=len(months))

    def start_delete(self):
        if getattr(self, '_deletion_active', False) or getattr(self, '_operation_active', False):
            return
        try:
            year, month = int(self.year_spinbox.get()), int(self.month_spinbox.get())
            if year < 1 or not 1 <= month <= 12:
                raise ValueError()
        except ValueError:
            messagebox.showerror(self._('error_title'), self._('error_invalid_date'))
            return
        paths = [path for y, months in self.file_data.items() for m, data in months.items()
                 if (y, m) <= (year, month) for path in data['paths']]
        self._confirm_deletion(year, month, paths, 'confirm_delete_msg')

    def _confirm_deletion(self, year, month, paths, message_key, month_count=None):
        if not paths:
            self.status_label.config(text=self._('status_no_files'))
            return
        records = self.get_deletion_records(paths) if hasattr(self, 'media_files') else list(paths)
        if not records:
            return
        confirmed_paths = [r.path if hasattr(r, 'path') else r for r in records]
        # Freeze scope and snapshots before entering the nested modal event loop.
        modern = hasattr(self, 'media_files')
        if modern:
            self.set_operation_active(True)
        try:
            kwargs = {'message_key': message_key, 'total_file_count': len(records)}
            if month_count is not None:
                kwargs['month_count'] = month_count
            if modern:
                kwargs['deletion_records'] = records
            dialog = ConfirmationDialog(self.root, self, year, month, confirmed_paths, **kwargs)
            self.root.wait_window(dialog.top)
        except Exception:
            if modern:
                self.set_operation_active(False)
            raise
        if not dialog.confirmed or getattr(self, '_closing', False):
            self.status_label.config(text=self._('status_deletion_cancelled'))
            if modern:
                self.set_operation_active(False)
            return
        if getattr(self, '_deletion_active', False):
            return
        self._deletion_active = True
        self.set_operation_active(True)
        self.status_label.config(text=self._('status_deleting', 0, len(records)))
        if modern:
            threading.Thread(target=_delete_worker, args=(records, self._events), daemon=True).start()
        else:
            threading.Thread(target=self.delete_thread, args=(records,), daemon=True).start()

    def delete_thread(self, records):
        from lib.media_types import DeletionResult
        try:
            result = self.execute_deletion(records, lambda current, total:
                self._events.put(('delete_progress', None, (current, total))))
        except Exception:
            result = DeletionResult([], [r.path if hasattr(r, 'path') else r for r in records])
        self._events.put(('delete_done', None, result))

    def update_delete_progress(self, current, total):
        self.progress.config(maximum=max(total, 1), value=current)
        self.status_label.config(text=self._('status_deleting', current, total))

    def finish_delete(self, result):
        """Update the GUI after deletion is complete."""
        deleted_count, error_count = len(result.succeeded), len(result.failed)
        succeeded = set(result.succeeded)
        if hasattr(self, 'media_files'):
            for path in succeeded:
                self.media_files.pop(path, None)
            self.rebuild_file_data()
        for months in self.file_data.values():
            for data in months.values():
                data['paths'][:] = [path for path in data['paths'] if path not in succeeded]
                if hasattr(self, 'media_files'):
                    continue
                size = 0
                for path in data['paths']:
                    try:
                        size += os.path.getsize(path)
                    except OSError:
                        pass
                data['size'] = size
        for year in list(self.file_data.keys()):
            months = self.file_data[year]
            for month in list(months.keys()):
                if not months[month]['paths']:
                    del months[month]
            if not months:
                del self.file_data[year]
        self.status_label.config(text=self._('status_delete_complete', deleted_count, error_count))
        if result.failed:
            names = ', '.join(os.path.basename(path) for path in result.failed[:5])
            extra = len(result.failed) - min(5, len(result.failed))
            suffix = self._('additional_failed_count', extra) if extra else ''
            self.status_label.config(text=self._('main_delete_failed_files', deleted_count, error_count, names, suffix))
        self.progress['value'] = 0
        self.update_treeview()
        self._deletion_active = False
        self.set_operation_active(False)
