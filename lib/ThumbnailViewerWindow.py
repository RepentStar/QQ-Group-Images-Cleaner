import os
import sys
import threading
import queue
import re
from collections import namedtuple
from decimal import Decimal
from tkinter import messagebox, ttk, Frame, Label, Scrollbar, StringVar, Canvas, Menu, Toplevel, TclError
from lib.ToolTip import ToolTip
from lib.ConfirmationDialog import (ConfirmationDialog, preview_data, decode_thumbnail,
                                    file_card_text)
from lib.ImportCheck import import_PIL
from lib.ui_theme import COLORS, configure_toplevel

Image, ImageTk = import_PIL()

DeletionResult = namedtuple('DeletionResult', 'succeeded failed')


def delete_paths(paths, progress_callback=None):
    """Remove paths without touching Tk or application state."""
    succeeded, failed = [], []
    total = len(paths)
    interval = max(1, (total + 99) // 100)
    for index, path in enumerate(paths, 1):
        try:
            os.remove(path)
            succeeded.append(path)
        except OSError:
            failed.append(path)
        if progress_callback and (index % interval == 0 or index == total):
            progress_callback(index, total)
    return DeletionResult(succeeded, failed)

class ThumbnailViewerWindow:
    @staticmethod
    def _parse_size_range(minimum_mb, maximum_mb):
        """Parse optional decimal MB bounds into exact Decimal byte thresholds."""
        decimal_pattern = re.compile(r'(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)\Z')

        def parse_bound(value):
            if value is None or not str(value).strip():
                return None
            text = str(value).strip()
            if not decimal_pattern.fullmatch(text):
                raise ValueError('Invalid size range')
            megabytes = Decimal(text)
            sign, digits, exponent = megabytes.as_tuple()
            return Decimal((sign, digits, exponent + 6))

        minimum_bytes = parse_bound(minimum_mb)
        maximum_bytes = parse_bound(maximum_mb)
        if (minimum_bytes is not None and maximum_bytes is not None
                and minimum_bytes > maximum_bytes):
            raise ValueError('Invalid size range: minimum exceeds maximum')
        return minimum_bytes, maximum_bytes

    @staticmethod
    def _filter_items(items, category='all', min_bytes=None, max_bytes=None):
        """Filter a complete metadata list by media category and inclusive byte bounds."""
        if category not in ('all', 'image', 'video', 'thumbnail'):
            raise ValueError('Unknown category: {}'.format(category))

        filtered = []
        for item in items:
            item_category = ('thumbnail' if item.get('role') == 'thumbnail' else
                             'image' if item.get('category') in (None, 'legacy_image') else
                             item.get('category'))
            if category != 'all' and item_category != category:
                continue
            size = item.get('size', 0)
            if min_bytes is not None and size < min_bytes:
                continue
            if max_bytes is not None and size > max_bytes:
                continue
            filtered.append(item)
        return filtered

    def __init__(self, parent, app, image_paths, year, month):
        self.parent = parent
        self.app = app
        self.year = year
        self.month = month
        
        self.top = Toplevel(parent)
        configure_toplevel(self.top)
        register = getattr(app, 'register_toplevel', None)
        if callable(register):
            register(self.top)
        self.top.title(self.app._('thumb_viewer_title', self.year, self.month))
        self.top.minsize(800, 600)
        self.top.transient(parent)
        self.top.grab_set()

        self.all_images = [] # Filtered metadata in the current sort order.
        self.source_images = [] # Complete month metadata, excluding successful deletions.
        self.photo_references = {} # path -> PhotoImage
        self.thumb_labels = {} # path -> Label widget
        self.thumb_frames = {} # path -> Frame widget
        self.selected_paths = set() # path -> selected on current page
        self._selection_anchor = None
        self.page_groups = []
        self._drag_anchor = None
        self._selection_box = None
        self._binding_ids = {}
        self._wheel_binding_id = None
        self._closed = False
        self._results = queue.Queue()
        self._metadata_generation = 0
        self._preview_generation = 0
        self._poll_id = None
        
        self.current_page = 1
        self.items_per_page = StringVar(master=self.top, value='20')
        self.sort_option = StringVar(master=self.top)
        self.category_var = StringVar(master=self.top)
        self.minimum_size_var = StringVar(master=self.top)
        self.maximum_size_var = StringVar(master=self.top)
        self.active_category = 'all'
        self.active_min_bytes = None
        self.active_max_bytes = None
        self.columns = 4
        self.last_width = 0
        
        self.setup_ui()
        self.load_image_data(image_paths)

    def setup_ui(self):
        # --- Top Control Frame ---
        control_frame = ttk.Frame(self.top, style='App.TFrame', padding=(12, 8))
        control_frame.pack(fill='x')

        Label(control_frame, text=self.app._('items_per_page'), bg=COLORS['background'],
              fg=COLORS['muted']).pack(side='left', padx=(0, 5))
        per_page_combo = ttk.Combobox(control_frame, textvariable=self.items_per_page, state='readonly', width=4)
        per_page_combo['values'] = ['5', '10', '20', '50', '100']
        per_page_combo.bind('<<ComboboxSelected>>', self._on_page_size_change)
        per_page_combo.pack(side='left')

        Label(control_frame, text=self.app._('sort_by'), bg=COLORS['background'],
              fg=COLORS['muted']).pack(side='left', padx=(12, 5))
        sort_menu = ttk.Combobox(control_frame, textvariable=self.sort_option, state='readonly', width=17)
        sort_menu['values'] = [
            self.app._('sort_time_desc'), self.app._('sort_time_asc'),
            self.app._('sort_size_desc'), self.app._('sort_size_asc')
        ]
        sort_menu.set(self.app._('sort_time_desc'))
        sort_menu.pack(side='left')
        sort_menu.bind('<<ComboboxSelected>>', self.sort_and_update)

        filter_frame = ttk.Frame(self.top, style='App.TFrame', padding=(12, 4))
        filter_frame.pack(fill='x')
        Label(filter_frame, text=self.app._('filter_category'), bg=COLORS['background'],
              fg=COLORS['muted']).pack(side='left', padx=(0, 5))
        self._category_labels = {
            'all': self.app._('filter_all'),
            'image': self.app._('filter_images'),
            'video': self.app._('filter_videos'),
            'thumbnail': self.app._('filter_thumbnails'),
        }
        self._category_by_label = {label: key for key, label in self._category_labels.items()}
        self.category_var.set(self._category_labels['all'])
        self.category_combo = ttk.Combobox(
            filter_frame, textvariable=self.category_var, state='readonly', width=12,
            values=list(self._category_labels.values()))
        self.category_combo.pack(side='left')
        self.category_combo.bind('<<ComboboxSelected>>', self._on_category_change)
        Label(filter_frame, text=self.app._('filter_min_size'), bg=COLORS['background'],
              fg=COLORS['muted']).pack(side='left', padx=(12, 4))
        self.minimum_size_entry = ttk.Entry(filter_frame, textvariable=self.minimum_size_var, width=8)
        self.minimum_size_entry.pack(side='left')
        Label(filter_frame, text=self.app._('filter_max_size'), bg=COLORS['background'],
              fg=COLORS['muted']).pack(side='left', padx=(8, 4))
        self.maximum_size_entry = ttk.Entry(filter_frame, textvariable=self.maximum_size_var, width=8)
        self.maximum_size_entry.pack(side='left')
        Label(filter_frame, text=self.app._('filter_mb'), bg=COLORS['background'],
              fg=COLORS['muted']).pack(side='left', padx=(4, 8))
        self.apply_button = ttk.Button(filter_frame, text=self.app._('filter_apply'),
                                       style='Secondary.TButton', command=self.apply_size_filter)
        self.apply_button.pack(side='left')
        self.minimum_size_entry.bind('<Return>', self.apply_size_filter)
        self.maximum_size_entry.bind('<Return>', self.apply_size_filter)

        self.page_label = Label(control_frame, text="", bg=COLORS['background'], fg=COLORS['muted'])
        self.page_label.pack(side='right', padx=(8, 10))
        self.next_button = ttk.Button(control_frame, text=self.app._('next_page'), style='Secondary.TButton',
                                      command=lambda: self.change_page(1))
        self.next_button.pack(side='right')
        self.prev_button = ttk.Button(control_frame, text=self.app._('prev_page'), style='Secondary.TButton',
                                      command=lambda: self.change_page(-1))
        self.prev_button.pack(side='right', padx=5)
        self.selection_frame = ttk.Frame(self.top, style='Surface.TFrame', padding=(12, 6))
        self.selection_frame.pack(fill='x')
        self.delete_progress = ttk.Progressbar(self.selection_frame, orient='horizontal', mode='determinate', length=90)
        self.delete_progress.pack(side='right', padx=(6, 0))
        self.status_label = Label(self.selection_frame, text='', anchor='e', bg=COLORS['surface'],
                                  fg=COLORS['muted'])
        self.status_label.pack(side='right', padx=6)
        self.selection_label = Label(self.selection_frame, text=self.app._('selection_count', 0),
                                     bg=COLORS['surface'], fg=COLORS['text'])
        self.selection_label.pack(side='right', padx=6)
        self.delete_button = ttk.Button(self.selection_frame, text=self.app._('delete_selected_button'),
                                         style='Danger.TButton',
                                         command=self.delete_selected, state='disabled')
        self.delete_button.pack(side='right', padx=4)
        self.delete_filtered_button = ttk.Button(
            self.selection_frame, text=self.app._('delete_filtered_button'),
            style='Danger.TButton', command=self.delete_filtered, state='disabled')
        self.delete_filtered_button.pack(side='right', padx=4)

        # --- Main Content (Canvas for thumbnails) ---
        main_frame = ttk.Frame(self.top, style='Surface.TFrame', padding=1)
        main_frame.pack(fill='both', expand=True, padx=12, pady=(4, 12))
        main_frame.configure(relief='solid', borderwidth=1)
        self.canvas = Canvas(main_frame, bg=COLORS['surface'], highlightthickness=0, bd=0)
        scrollbar = Scrollbar(main_frame, orient="vertical", command=self.canvas.yview)
        self.scrollable_frame = Frame(self.canvas, bg=COLORS['surface'])

        self.scrollable_frame.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self._canvas_window_id = self.canvas.create_window(
            (0, 0), window=self.scrollable_frame, anchor="nw")
        self.canvas.configure(yscrollcommand=scrollbar.set)

        self.canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        # --- Mouse Wheel Scrolling ---
        self._wheel_binding_id = self.top.bind('<MouseWheel>', self._on_mousewheel, add='+')

        # --- Resize Handling ---
        self._binding_ids['<Configure>'] = (self.canvas, self.canvas.bind('<Configure>', self.on_resize, add='+'))

        # --- Context Menu ---
        self.context_menu = Menu(self.top, tearoff=0)
        self.top._qq_cleaner_menus = (self.context_menu,)
        # Menu entries are rebuilt on each popup to reflect selection state.
        self.clicked_image_path = None

        # --- Keyboard Delete ---
        self._binding_ids['<Delete>'] = (self.top, self.top.bind("<Delete>", lambda e: self.delete_selected(), add='+'))
        # --- Box Selection ---
        self._binding_ids['<Button-1>'] = (self.scrollable_frame, self.scrollable_frame.bind("<Button-1>", self._start_selection, add='+'))
        self._binding_ids['<B1-Motion>'] = (self.top, self.top.bind("<B1-Motion>", self._update_selection, add='+'))
        self._binding_ids['<ButtonRelease-1>'] = (self.top, self.top.bind("<ButtonRelease-1>", self._end_selection, add='+'))
        self.top.bind('<Destroy>', self._on_destroy, add='+')
        self.top.protocol('WM_DELETE_WINDOW', self._request_close)

    def _on_mousewheel(self, event):
        """Handle mouse wheel scrolling on the canvas."""
        if sys.platform == "win32":
            self.canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
        elif sys.platform == "darwin":
            self.canvas.yview_scroll(int(-1 * event.delta), "units")
        else: # Linux
            if event.num == 4:
                self.canvas.yview_scroll(-1, "units")
            elif event.num == 5:
                self.canvas.yview_scroll(1, "units")

    def on_resize(self, event):
        """Reflow existing thumbnail cards when the canvas changes size."""
        if event.widget is not self.canvas:
            return
        new_width = event.width
        if new_width != self.last_width:
            self.last_width = new_width
            self.canvas.itemconfigure(self._canvas_window_id, width=new_width)
            new_columns = max(1, (new_width - 20) // 180)
            if new_columns != self.columns:
                self.columns = new_columns
                self._reflow_thumbnails()

    def _reflow_thumbnails(self):
        """Move existing cards into the current column count without resetting UI state."""
        if getattr(self, '_closed', False) or getattr(self, '_close_requested', False):
            return
        for index, item in enumerate(getattr(self, 'images_on_page', [])):
            frame = getattr(self, 'thumb_frames', {}).get(item['path'])
            if frame is not None:
                row, col = divmod(index, self.columns)
                frame.grid_configure(row=row, column=col)
        for col_index in range(self.columns):
            self.scrollable_frame.grid_columnconfigure(col_index, weight=1)
        for col_index in range(self.columns, getattr(self, '_configured_columns', 0)):
            self.scrollable_frame.grid_columnconfigure(col_index, weight=0)
        self._configured_columns = self.columns

    def load_image_data(self, image_paths):
        """Snapshot records on the UI thread and load metadata in the worker."""
        self._metadata_generation += 1
        self._schedule_poll()
        records = dict(getattr(self.app, 'media_files', {}))
        threading.Thread(target=self._load_image_data_thread,
                         args=(list(image_paths), records, self._metadata_generation, self._results),
                         daemon=True).start()

    @staticmethod
    def _load_image_data_thread(image_paths, records, generation, results):
        data = preview_data(image_paths, records or {})
        results.put(('metadata', generation, data))

    def _schedule_poll(self):
        if not getattr(self, '_closed', False) and getattr(self, '_poll_id', None) is None:
            self._poll_id = self.top.after(25, self._poll_results)

    def _poll_results(self):
        if getattr(self, '_poll_id', None) is not None:
            self.top.after_cancel(self._poll_id)
        self._poll_id = None
        if getattr(self, '_closed', False):
            return
        try:
            for _ in range(100):
                kind, generation, result = self._results.get_nowait()
                if kind == 'deletion':
                    self._finish_selected_deletion(result)
                elif kind == 'progress':
                    self._update_delete_progress(*result)
                elif not getattr(self, '_close_requested', False):
                    if kind == 'metadata' and generation == self._metadata_generation:
                        self.source_images = list(result)
                        self._refresh_filtered_items()
                    elif kind == 'thumbnails' and generation == self._preview_generation:
                        image_data, decoded = result
                        for path, image in decoded.items():
                            if image is not None:
                                self.photo_references[path] = ImageTk.PhotoImage(image, master=self.top)
                        self.populate_thumbnails(image_data)
                        self._preview_complete_generation = generation
                if getattr(self, '_closed', False):
                    return
        except queue.Empty:
            pass
        self._schedule_poll()

    def sort_and_update(self, event=None):
        """Sorts the master list of images and updates the view."""
        sort_key = self.sort_option.get()
        
        reverse = True
        if sort_key in [self.app._('sort_time_asc'), self.app._('sort_size_asc')]:
            reverse = False

        key_func = 'time'
        if sort_key in [self.app._('sort_size_asc'), self.app._('sort_size_desc')]:
            key_func = 'size'
            
        self.all_images.sort(key=lambda x: x[key_func], reverse=reverse)
        self.current_page = 1
        self._selection_anchor = None
        self._clear_all_selection()
        self._build_page_groups()
        self.update_view()
        self._update_selection_controls()

    def _on_category_change(self, event=None):
        category = self._category_by_label.get(self.category_var.get(), 'all')
        self.active_category = category
        self._refresh_filtered_items()

    def apply_size_filter(self, event=None):
        try:
            minimum, maximum = self._parse_size_range(
                self.minimum_size_var.get(), self.maximum_size_var.get())
        except ValueError:
            messagebox.showerror(self.app._('error_title'), self.app._('filter_invalid_range'),
                                 parent=self.top)
            return 'break'
        self.active_min_bytes, self.active_max_bytes = minimum, maximum
        self._refresh_filtered_items()
        return 'break'

    def _refresh_filtered_items(self):
        self.all_images = self._filter_items(
            self.source_images, self.active_category,
            self.active_min_bytes, self.active_max_bytes)
        self.sort_and_update()

    def _build_page_groups(self):
        try:
            per_page = int(self.items_per_page.get())
        except (AttributeError, ValueError):
            per_page = 20
        per_page = max(1, per_page)
        images = getattr(self, 'all_images', [])
        self.page_groups = [images[index:index + per_page]
                            for index in range(0, len(images), per_page)]

    def _trim_trailing_empty_pages(self):
        while self.page_groups and not self.page_groups[-1]:
            self.page_groups.pop()

    def update_view(self, force_reload=True, preserve_selection=False):
        """Clears and repopulates the thumbnail view for the current page."""
        if getattr(self, '_closed', False) or getattr(self, '_close_requested', False):
            return
        self._preview_generation += 1
        if not preserve_selection:
            self._clear_all_selection()
        self._clear_selection_box()
        for widget in self.scrollable_frame.winfo_children():
            widget.destroy()
        
        self.thumb_labels.clear()
        self.thumb_frames.clear()
        if force_reload:
            self.photo_references.clear()

        try:
            per_page = int(self.items_per_page.get())
        except ValueError:
            per_page = 20
        
        if not hasattr(self, 'page_groups') or (self.all_images and not self.page_groups):
            self._build_page_groups()
        self.total_pages = max(1, len(self.page_groups))
        self.current_page = max(1, min(getattr(self, 'current_page', 1), self.total_pages))
        self.images_on_page = (self.page_groups[self.current_page - 1]
                               if self.page_groups else [])

        self.update_page_controls()
        
        if self.images_on_page:
            self.populate_thumbnails(self.images_on_page)
            self._schedule_poll()
            threading.Thread(target=self._load_thumbnails_thread,
                             args=(list(self.images_on_page), self._preview_generation, self._results),
                             daemon=True).start()

    @staticmethod
    def _load_thumbnails_thread(image_data, generation=None, results=None):
        """Decode Pillow images only; the UI poll creates PhotoImage objects."""
        if results is None:
            return
        decoded = {}
        for data in image_data:
            decoded[data['path']] = decode_thumbnail(data, (150, 150))
        results.put(('thumbnails', generation, (image_data, decoded)))

    def populate_thumbnails(self, image_data):
        """Place loaded thumbnails onto the canvas in a fixed grid."""
        if getattr(self, '_closed', False) or getattr(self, '_close_requested', False):
            return
        visible_paths = {item['path'] for item in image_data}
        self.selected_paths.intersection_update(visible_paths)

        for path in set(self.thumb_frames) - visible_paths:
            self.thumb_frames.pop(path).destroy()
            self.thumb_labels.pop(path, None)
        for path in set(self.thumb_labels) - visible_paths:
            self.thumb_labels.pop(path, None)

        for i, data in enumerate(image_data):
            path = data['path']
            photo = self.photo_references.get(path)
            row, col = divmod(i, self.columns)
            frame = self.thumb_frames.get(path)
            label = self.thumb_labels.get(path)
            if frame is None or label is None:
                frame = Frame(self.scrollable_frame, width=170, height=170, bg=COLORS['surface'],
                              highlightthickness=2, highlightbackground=COLORS['border'])
                frame.pack_propagate(False)
                frame.grid(row=row, column=col, padx=5, pady=5, sticky='nsew')
                label = Label(frame, wraplength=155, bg=COLORS['surface'], fg=COLORS['text'])
                label.pack(expand=True)
                self.thumb_frames[path] = frame
                self.thumb_labels[path] = label
                label.bind("<Button-3>", lambda e, p=path: self.show_context_menu(e, p))
                label.bind("<Button-1>", lambda e, p=path: self._start_selection(e, p))
                frame.bind("<Button-3>", lambda e, p=path: self.show_context_menu(e, p))
                frame.bind("<Button-1>", lambda e, p=path: self._start_selection(e, p))
                ToolTip(label, path)
            else:
                frame.grid_configure(row=row, column=col)
            label.configure(image=photo, text='' if photo else file_card_text(self.app, data))
            frame.configure(highlightbackground=COLORS['border'], highlightcolor=COLORS['border'])
            if path in self.selected_paths:
                self._apply_selection_style(path)

        for col_index in range(self.columns):
            self.scrollable_frame.grid_columnconfigure(col_index, weight=1)
        for col_index in range(self.columns, getattr(self, '_configured_columns', 0)):
            self.scrollable_frame.grid_columnconfigure(col_index, weight=0)
        self._configured_columns = self.columns
        self._update_selection_controls()

    def update_page_controls(self):
        """Update the state of pagination buttons and label."""
        self.page_label.config(text=self.app._('page_label', self.current_page, self.total_pages))
        self.prev_button.config(state='normal' if self.current_page > 1 else 'disabled')
        self.next_button.config(state='normal' if self.current_page < self.total_pages else 'disabled')

    def change_page(self, delta):
        """Navigate to the previous or next page."""
        new_page = self.current_page + delta
        if 1 <= new_page <= self.total_pages:
            self.current_page = new_page
            self._selection_anchor = None
            self._clear_all_selection()
            self._update_selection_controls()
            self.update_view()

    def _on_page_size_change(self, event=None):
        self.current_page = 1
        self._selection_anchor = None
        self._clear_all_selection()
        self._update_selection_controls()
        self._build_page_groups()
        self.update_view()

    def _update_selection_controls(self):
        count = len(self.selected_paths)
        if hasattr(self, 'selection_label'):
            if getattr(self, 'app', None) is not None:
                self.selection_label.config(text=self.app._('selection_count', count))
        if hasattr(self, 'delete_button'):
            self.delete_button.config(state='normal' if count and not getattr(self, '_deletion_active', False) else 'disabled')
        if hasattr(self, 'delete_filtered_button'):
            active = (self._has_active_filter() and bool(getattr(self, 'all_images', [])) and
                      not getattr(self, '_deletion_active', False) and
                      not getattr(self.app, '_deletion_active', False) and
                      not getattr(self.app, '_closing', False) and
                      not getattr(self, '_close_requested', False) and
                      not getattr(self, '_closed', False))
            self.delete_filtered_button.config(state='normal' if active else 'disabled')

    def _has_active_filter(self):
        return (getattr(self, 'active_category', 'all') != 'all' or
                getattr(self, 'active_min_bytes', None) is not None or
                getattr(self, 'active_max_bytes', None) is not None)

    def _on_destroy(self, event):
        if getattr(event, 'widget', None) is not self.top:
            return
        self._closed = True
        self._metadata_generation = getattr(self, '_metadata_generation', 0) + 1
        self._preview_generation = getattr(self, '_preview_generation', 0) + 1
        poll_id = getattr(self, '_poll_id', None)
        if poll_id is not None:
            self.top.after_cancel(poll_id)
            self._poll_id = None
        for sequence, binding in getattr(self, '_binding_ids', {}).items():
            widget, binding_id = binding
            if binding_id and widget not in (getattr(self, 'scrollable_frame', None),
                                             getattr(self, 'canvas', None)):
                widget.unbind(sequence, binding_id)
        wheel_id = getattr(self, '_wheel_binding_id', None)
        if wheel_id:
            self.top.unbind('<MouseWheel>', wheel_id)
        self._binding_ids = {}
        self._wheel_binding_id = None
        self._drag_anchor = None
        self._selection_box = None
        self._selection_anchor = None
        self.page_groups = []
        # Finalize Tk-owned objects here, not during a later worker GC cycle.
        if hasattr(self, 'photo_references'):
            self.photo_references.clear()
        self.items_per_page = None
        self.sort_option = None
        self.category_var = None
        self.minimum_size_var = None
        self.maximum_size_var = None
        self.app = None

    def _request_close(self):
        if getattr(self, '_deletion_active', False):
            self._close_requested = True
            self.top.withdraw()
            return
        self._closed = True
        self.top.destroy()

    def show_context_menu(self, event, path):
        self.clicked_image_path = path
        self._select_context_target(path)
        self.context_menu.delete(0, 'end')
        if self.selected_paths:
            self.context_menu.add_command(
                label=self.app._('context_delete_selected', len(self.selected_paths)),
                command=self.delete_selected)
            self.context_menu.add_separator()
        else:
            self.context_menu.add_command(label=self.app._('context_delete_image'), command=self.delete_image)
        self.context_menu.add_command(label=self.app._('context_open'), command=self.open_image)
        self.context_menu.add_command(label=self.app._('context_open_dir'), command=self.open_image_directory)
        self.context_menu.tk_popup(event.x_root, event.y_root)

    def _start_selection(self, event, path=None):
        """Begin a box selection (drag) or single-image click selection."""
        self._drag_anchor = (event.x_root, event.y_root)
        if path is not None:
            self._apply_selection(path, event)

    def _select_context_target(self, path):
        """Keep a selected group for context actions, or select the target alone."""
        if path not in self.selected_paths:
            self._replace_selection({path})

    def _update_selection(self, event):
        """Track the drag rectangle, highlight currently boxed images."""
        if not self._drag_anchor:
            return
        x2, y2 = event.x_root, event.y_root
        if abs(x2 - self._drag_anchor[0]) < 3 and abs(y2 - self._drag_anchor[1]) < 3:
            return
        x1, y1 = self._drag_anchor
        left, top = min(x1, x2), min(y1, y2)
        right, bottom = max(x1, x2), max(y1, y2)
        self._draw_selection_box(left, top, right, bottom)
        self._highlight_intersecting(left, top, right, bottom)

    def _end_selection(self, event):
        """Finalize box selection; remove the temporary rectangle."""
        self._drag_anchor = None
        self._clear_selection_box()

    def _draw_selection_box(self, left, top, right, bottom):
        """Draw (or move) the rubber-band rectangle on the canvas."""
        c = self.canvas
        x1, y1 = c.canvasx(left - c.winfo_rootx()), c.canvasy(top - c.winfo_rooty())
        x2, y2 = c.canvasx(right - c.winfo_rootx()), c.canvasy(bottom - c.winfo_rooty())
        if self._selection_box is None:
            self._selection_box = c.create_rectangle(x1, y1, x2, y2, outline='#3b82f6', width=1)
        c.coords(self._selection_box, x1, y1, x2, y2)

    def _clear_selection_box(self):
        if self._selection_box is not None:
            self.canvas.delete(self._selection_box)
            self._selection_box = None

    def _highlight_intersecting(self, left, top, right, bottom):
        """Select images whose frames intersect the selection rectangle."""
        selection = set()
        for path, frame in self.thumb_frames.items():
            fx1 = frame.winfo_rootx()
            fy1 = frame.winfo_rooty()
            fx2 = fx1 + frame.winfo_width()
            fy2 = fy1 + frame.winfo_height()
            if not (fx2 < left or fx1 > right or fy2 < top or fy1 > bottom):
                selection.add(path)
        self._replace_selection(selection)

    def _replace_selection(self, paths):
        paths = set(paths)
        if paths == self.selected_paths:
            return
        for path in self.selected_paths - paths:
            self._clear_selection_style(path)
        for path in paths - self.selected_paths:
            self._apply_selection_style(path)
        self.selected_paths = set(paths)
        self._update_selection_controls()

    def _apply_selection(self, path, event=None):
        """Apply click selection gestures using this page's display order."""
        state = getattr(event, 'state', 0) if event is not None else 0
        ctrl, shift = bool(state & 0x4), bool(state & 0x1)
        if not ctrl and not shift:
            self._replace_selection({path})
            self._selection_anchor = path
            return
        if ctrl and not shift:
            if path in self.selected_paths:
                self._replace_selection(self.selected_paths - {path})
            else:
                self._replace_selection(self.selected_paths | {path})
            self._selection_anchor = path
            return
        ordered = [item['path'] for item in getattr(self, 'images_on_page', [])]
        if path not in ordered:
            return
        anchor = getattr(self, '_selection_anchor', None)
        if anchor not in ordered:
            self._replace_selection({path})
            self._selection_anchor = path
            return
        first, last = sorted((ordered.index(anchor), ordered.index(path)))
        selection = set(ordered[first:last + 1])
        if ctrl:
            selection |= self.selected_paths
        self._replace_selection(selection)

    def _apply_selection_style(self, path):
        frame = self.thumb_frames.get(path)
        if frame:
            frame.configure(highlightbackground=COLORS['accent'], highlightcolor=COLORS['accent'])

    def _clear_selection_style(self, path):
        frame = self.thumb_frames.get(path)
        if frame:
            frame.configure(highlightbackground=COLORS['border'], highlightcolor=COLORS['border'])

    def _clear_all_selection(self):
        if not self.selected_paths:
            return
        for path in list(self.selected_paths):
            self._clear_selection_style(path)
        self.selected_paths.clear()
        self._update_selection_controls()

    def delete_selected(self):
        """Fix the exact records before confirmation, including related files."""
        paths = sorted(self.selected_paths)
        if (not paths or getattr(self, '_deletion_active', False) or
                getattr(self.app, '_deletion_active', False) or
                getattr(self.app, '_closing', False)):
            return
        self._confirm_and_delete_paths(paths, 'confirm_delete_selected_msg')

    def delete_filtered(self):
        """Confirm and delete all records in the current filtered result."""
        if (not self._has_active_filter() or not getattr(self, 'all_images', []) or
                getattr(self, '_deletion_active', False) or
                getattr(self.app, '_deletion_active', False) or
                getattr(self.app, '_closing', False) or
                getattr(self, '_close_requested', False) or
                getattr(self, '_closed', False)):
            return
        paths = [item['path'] for item in self.all_images]
        self._confirm_and_delete_paths(paths, 'confirm_delete_filtered_msg')

    def _confirm_and_delete_paths(self, paths, message_key):
        """Resolve immutable deletion records and run the shared confirmation flow."""
        get_records = getattr(self.app, 'get_deletion_records', None)
        if hasattr(self.app, 'media_files') and callable(get_records):
            records = list(get_records(paths))
            if not records:
                return
            paths = [record.path for record in records]
            set_active = getattr(self.app, 'set_operation_active', None)
            if callable(set_active):
                set_active(True)
            started = False
            try:
                dialog = ConfirmationDialog(self.top, self.app, self.year, self.month, paths,
                                            message_key=message_key,
                                            total_file_count=len(records), deletion_records=records)
                self.top.wait_window(dialog.top)
                if (dialog.confirmed and not getattr(self, '_closed', False) and
                        not getattr(self, '_close_requested', False) and
                        not getattr(self.app, '_closing', False)):
                    started = self._begin_deletion(records)
            finally:
                # A nested dialog replaces our grab; destroying it does not
                # restore the preview's modal protection of the current scope.
                if (not getattr(self, '_closed', False) and
                        not getattr(self, '_close_requested', False) and
                        not getattr(self.app, '_closing', False) and
                        hasattr(self.top, 'winfo_exists') and self.top.winfo_exists()):
                    self.top.grab_set()
                # Successful confirmation transfers the existing scope guard
                # directly to deletion. Never release it between these steps.
                if not started and callable(set_active):
                    set_active(False)
        else:
            if messagebox.askyesno(self.app._('confirm_delete_title'),
                                   self.app._(message_key, len(paths)), parent=self.top):
                self._begin_deletion(paths)

    def _begin_deletion(self, records):
        if (getattr(self.app, '_deletion_active', False) or
                getattr(self.app, '_closing', False) or
                getattr(self, '_closed', False) or getattr(self, '_close_requested', False)):
            return False
        self.app._deletion_active = True
        self._deletion_active = True
        set_active = getattr(self.app, 'set_operation_active', None) if hasattr(self.app, 'media_files') else None
        if callable(set_active):
            set_active(True)
        self._update_selection_controls()
        # Real windows already poll. Older fake apps may omit Tk scheduling.
        if hasattr(self, '_poll_id'):
            self._schedule_poll()
        if not hasattr(self, '_results'):
            self._results = queue.Queue()
        executor = getattr(self.app, 'execute_deletion', None)
        self._delete_thread = threading.Thread(
            target=self._delete_paths_worker, args=(list(records), self._results, executor), daemon=True)
        self._delete_thread.start()
        return True

    @staticmethod
    def _delete_paths_worker(records, results, executor=None):
        def progress(current, total):
            results.put(('progress', None, (current, total)))
        try:
            if callable(executor):
                result = executor(records, progress=progress)
            else:
                result = delete_paths(records, progress)
        except Exception:
            result = DeletionResult([], [getattr(record, 'path', record) for record in records])
        # A bound app adapter may own Tk objects. Release it before the main
        # thread sees completion and permits the window/application to close.
        executor = None
        results.put(('deletion', None, result))

    def _report_delete_progress(self, current, total):
        self._results.put(('progress', None, (current, total)))

    def _update_delete_progress(self, current, total):
        self.delete_progress.config(maximum=max(total, 1), value=current)
        self.status_label.config(text=self.app._('status_deleting', current, total))

    def _finish_selected_deletion(self, result):
        worker = getattr(self, '_delete_thread', None)
        if worker is not None:
            # Completion is the worker's final action. Join before releasing
            # the main-thread app reference so Thread._args cannot outlive it.
            worker.join()
        succeeded = set(result.succeeded)
        media_files = getattr(self.app, 'media_files', None)
        if media_files is not None:
            for path in succeeded:
                media_files.pop(path, None)
        file_data = getattr(self.app, 'file_data', {})
        for year, months in list(file_data.items()):
            for month, entry in list(months.items()):
                entry['paths'][:] = [path for path in entry['paths'] if path not in succeeded]
                total_size = 0
                for path in entry['paths']:
                    if media_files is not None and path in media_files:
                        total_size += media_files[path].size
                    else:
                        try:
                            total_size += os.path.getsize(path)
                        except OSError:
                            pass
                entry['size'] = total_size
                if not entry['paths']:
                    months.pop(month)
            if not months:
                file_data.pop(year)
        failed = set(result.failed)
        self.selected_paths.intersection_update(failed)
        if hasattr(self, 'source_images'):
            self.source_images = [img for img in self.source_images if img['path'] not in succeeded]
        if not hasattr(self, 'page_groups') or not self.page_groups:
            self._build_page_groups()
        self.page_groups = [[img for img in group if img['path'] not in succeeded]
                            for group in self.page_groups]
        self._trim_trailing_empty_pages()
        self.all_images = [img for group in self.page_groups for img in group]
        for path in result.succeeded:
            self.thumb_labels.pop(path, None)
            self.thumb_frames.pop(path, None)
            self.photo_references.pop(path, None)
        if failed:
            filenames = ', '.join(os.path.basename(path) for path in result.failed[:5])
            extra = len(result.failed) - min(5, len(result.failed))
            suffix = self.app._('additional_failed_count', extra) if extra else ''
            self.app_status = self.app._('delete_failed_files', len(result.succeeded), len(result.failed), filenames, suffix)
            messagebox.showerror(self.app._('error_title'), self.app_status, parent=self.top)
        try:
            per_page = int(self.items_per_page.get())
        except (AttributeError, ValueError):
            per_page = 20
        self.total_pages = max(1, len(self.page_groups))
        self.current_page = max(1, min(getattr(self, 'current_page', 1), self.total_pages))
        self.images_on_page = (self.page_groups[self.current_page - 1]
                               if self.page_groups else [])
        self.selected_paths = failed.intersection(img['path'] for img in self.images_on_page)
        if not getattr(self, '_close_requested', False):
            self.update_view(preserve_selection=True)
        self.update_page_controls()
        self.delete_progress['value'] = 0
        if hasattr(self, 'status_label'):
            self.status_label.config(text='')
        self._deletion_active = False
        if not file_data and hasattr(self.app, 'delete_button'):
            self.app.delete_button.config(state='disabled')
        if succeeded:
            self.app.update_treeview()
        set_active = getattr(self.app, 'set_operation_active', None) if media_files is not None else None
        if callable(set_active):
            set_active(False)
        if getattr(self, '_close_requested', False):
            self._close_requested = False
            self.app._deletion_active = False
            self._closed = True
            self.top.destroy()
        else:
            self.app._deletion_active = False
            self._update_selection_controls()

    def delete_image(self):
        path = self.clicked_image_path
        if (not path or getattr(self, '_deletion_active', False) or
                getattr(self.app, '_deletion_active', False)):
            return
        self.selected_paths = {path}
        self.delete_selected()

    def open_image(self):
        if self.clicked_image_path:
            try:
                os.startfile(self.clicked_image_path)
            except AttributeError:
                import subprocess
                opener = "open" if sys.platform == "darwin" else "xdg-open"
                subprocess.call([opener, self.clicked_image_path])

    def open_image_directory(self):
        if self.clicked_image_path:
            try:
                os.startfile(os.path.dirname(self.clicked_image_path))
            except AttributeError:
                import subprocess
                opener = "open" if sys.platform == "darwin" else "xdg-open"
                subprocess.call([opener, os.path.dirname(self.clicked_image_path)])
