import os
import sys
import threading
import ctypes
from pathlib import Path
from ctypes import wintypes
from datetime import datetime
from collections import defaultdict
from tkinter import filedialog, messagebox, ttk, StringVar, Menu, W, E, N, S, simpledialog
from lib.ImportCheck import import_PIL
from lib.ConfirmationDialog import ConfirmationDialog
from lib.ThumbnailViewerWindow import ThumbnailViewerWindow
from lib.i18n import I18N_STRINGS
from lib.ui_theme import configure_root

Image, ImageTk = import_PIL()

class QQCleanerApp:
    def __init__(self, root):
        self.root = configure_root(root)
        self.lang = 'zh'  # Default language is Chinese
        self._deletion_active = False

        # --- Data Storage ---
        self.file_data = defaultdict(lambda: defaultdict(lambda: {'size': 0, 'paths': []}))
        self.root_path = StringVar()

        self.setup_ui()
        self.update_ui_language()

    def _(self, key, *args, **kwargs):
        """Simple text translation helper."""
        return I18N_STRINGS[self.lang].get(key, key).format(*args, **kwargs)

    def set_language(self, lang_code):
        """Set the application language and update UI."""
        self.lang = lang_code
        self.update_ui_language()

    def setup_ui(self):
        """Initialize the GUI application."""
        # --- Menu Bar ---
        menubar = Menu(self.root)
        self.root.config(menu=menubar)
        language_menu = Menu(menubar, tearoff=0)
        menubar.add_cascade(label=self._('language_menu'), menu=language_menu)
        language_menu.add_command(label="中文", command=lambda: self.set_language('zh'))
        language_menu.add_command(label="English", command=lambda: self.set_language('en'))
        
        self.root.minsize(760, 500)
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

        self.folder_label = ttk.Label(top_frame, style='Surface.TLabel')
        self.folder_label.grid(row=0, column=0, sticky='w', padx=(0, 10))
        self.folder_entry = ttk.Entry(top_frame, textvariable=self.root_path, state='readonly')
        self.folder_entry.grid(row=0, column=1, sticky='ew', padx=(0, 10))

        self.auto_select_button = ttk.Button(top_frame, command=self.auto_select_folder, style='Secondary.TButton')
        self.auto_select_button.grid(row=0, column=2, padx=(0, 6))
        self.select_folder_button = ttk.Button(top_frame, command=self.select_folder, style='Secondary.TButton')
        self.select_folder_button.grid(row=0, column=3)

        mid_frame = ttk.Frame(app_frame, style='Surface.TFrame', padding=(8, 8))
        mid_frame.grid(row=2, column=0, sticky='nsew', pady=(0, 12))
        mid_frame.grid_rowconfigure(0, weight=1)
        mid_frame.grid_columnconfigure(0, weight=1)

        self.tree = ttk.Treeview(mid_frame, columns=('month', 'size', 'count'),
                                 show='tree headings', style='Results.Treeview')
        self.tree.column('#0', width=32, minwidth=32, stretch=False, anchor='center')
        self.tree.heading('#0', text='')
        self.tree.column('month', width=210, minwidth=120, anchor='w')
        self.tree.column('size', width=150, minwidth=100, anchor='e')
        self.tree.column('count', width=130, minwidth=90, anchor='e')
        vsb = ttk.Scrollbar(mid_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.grid(row=0, column=0, sticky=N+S+W+E)
        vsb.grid(row=0, column=1, sticky=N+S, padx=(6, 0))
        self.tree.bind("<Double-1>", self.on_tree_double_click)
        self.tree.bind("<Button-3>", self.on_tree_right_click)
        self._context_month = None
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
        self.status_label = ttk.Label(status_frame, text="", anchor='w', style='Status.TLabel')
        self.status_label.pack(fill='x')

    def update_ui_language(self):
        """Update all text elements in the UI to the current language."""
        self.root.title(self._('window_title'))
        self.title_label.config(text=self._('window_title'))
        self.root.nametowidget(self.root.cget('menu')).entryconfig(1, label=self._('language_menu'))
        
        self.folder_label.config(text=self._('folder_label'))
        self.select_folder_button.config(text=self._('select_folder_btn'))
        self.auto_select_button.config(text=self._('auto_select_folder_btn'))
        self.scan_button.config(text=self._('scan_files_btn'))
        self.delete_label.config(text=self._('delete_prompt'))
        self.delete_button.config(text=self._('delete_files_btn'))
        
        self.tree.heading('month', text=self._('tree_month'))
        self.tree.heading('size', text=self._('tree_size'))
        self.tree.heading('count', text=self._('tree_count'))
        self.tree.heading('month', anchor='w')
        self.tree.heading('size', anchor='e')
        self.tree.heading('count', anchor='e')

        if not self.root_path.get():
            self.status_label.config(text=self._('status_select_folder'))
        
        # Redraw treeview with translated strings if data exists
        if self.file_data:
            self.update_treeview()


    def select_folder(self):
        """Open a dialog to select the root folder."""
        path = filedialog.askdirectory(title="Select the QQ Group folder")
        if path:
            self.set_folder_path(path)

    def auto_select_folder(self):
        """Try to automatically find the QQ Group folder."""
        qq_number = simpledialog.askstring(self._('qq_number_title'), self._('prompt_qq_number'), parent=self.root)
        if not qq_number or not qq_number.isdigit():
            return

        documents_path = self.get_documents_path()
        if not documents_path:
              messagebox.showwarning(self._('error_find_qq_folder_title'), "Could not determine the Documents folder path.")
              return

        qq_folder_path = Path(documents_path) / 'Tencent Files' / qq_number / 'Image' / 'Group2'

        if qq_folder_path.is_dir():
            self.set_folder_path(str(qq_folder_path))
        else:
            messagebox.showwarning(self._('error_find_qq_folder_title'), self._('error_find_qq_folder_msg'))

    def get_documents_path(self):
        """Get the user's Documents folder path reliably on Windows."""
        if sys.platform == 'win32':
            # These modules are now imported at the top of the file
            CSIDL_PERSONAL = 5       # My Documents
            SHGFP_TYPE_CURRENT = 0   # Get current, not default value

            buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
            ctypes.windll.shell32.SHGetFolderPathW(None, CSIDL_PERSONAL, None, SHGFP_TYPE_CURRENT, buf)
            return buf.value
        else:
            # Fallback for non-Windows systems
            return str(Path.home() / 'Documents')

    def set_folder_path(self, path):
        """Sets the folder path and updates the UI."""
        self.root_path.set(path)
        self.status_label.config(text=self._('status_folder_selected', path))
        self.scan_button.config(state='normal')
        self.delete_button.config(state='disabled')
        self.file_data.clear()
        self.update_treeview()

    def start_scan(self):
        """Start the file scanning process in a new thread."""
        if not self.root_path.get():
            messagebox.showerror(self._('error_title'), self._('error_no_folder'))
            return
        
        self.scan_button.config(state='disabled')
        self.delete_button.config(state='disabled')
        self.status_label.config(text=self._('status_scanning'))
        
        # Switch to determinate progress bar
        self.progress.stop()
        self.progress.config(mode='determinate', value=0)
        
        threading.Thread(target=self.scan_thread, daemon=True).start()

    def scan_thread(self):
        """Optimized scanning logic using os.scandir."""
        self.file_data.clear()
        path_to_scan = self.root_path.get()
        
        # --- 关键修复 2: 增强错误捕获和报告 ---
        # 使用更广泛的 except Exception as e 来捕获所有可能的错误
        # 并使用 print() 将错误信息输出到控制台，以便调试
        print(f"Starting scan on: {path_to_scan}")

        try:
            # --- Progress Estimation ---
            all_entries = list(os.scandir(path_to_scan))
            total_entries = len(all_entries)
            print(f"Found {total_entries} top-level entries.")
            self.root.after(0, lambda: self.progress.config(maximum=total_entries if total_entries > 0 else 1))
        except Exception as e:
            print(f"!!! FATAL ERROR: Could not list directory '{path_to_scan}'.")
            print(f"!!! REASON: {e}")
            import traceback
            traceback.print_exc() # 打印完整的错误堆栈
            self.root.after(0, self.finish_scan)
            return

        def process_file(entry):
            """Processes a single file entry to avoid code duplication."""
            try:
                stat = entry.stat()
                # 使用 st_mtime 作为统一的时间戳来源，因为它最可靠
                file_time = stat.st_mtime
                file_size = stat.st_size
                
                dt_object = datetime.fromtimestamp(file_time)
                year, month = dt_object.year, dt_object.month
                
                self.file_data[year][month]['size'] += file_size
                self.file_data[year][month]['paths'].append(entry.path)
            except Exception as e:
                # 如果单个文件处理失败，打印警告但继续运行
                print(f"--- WARNING: Could not process file '{entry.path}'. Reason: {e}")
                
        def recursive_scan(path):
            try:
                for entry in os.scandir(path):
                    if entry.is_dir(follow_symlinks=False):
                        recursive_scan(entry.path)
                    elif entry.is_file(follow_symlinks=False):
                        process_file(entry)
            except Exception as e:
                print(f"--- WARNING: Could not scan sub-directory '{path}'. Reason: {e}")

        # --- Main Scan Loop ---
        try:
            for i, entry in enumerate(all_entries):
                try:
                    if entry.is_dir(follow_symlinks=False):
                        recursive_scan(entry.path)
                    elif entry.is_file(follow_symlinks=False):
                        process_file(entry)
                finally:
                    # Update progress after processing each top-level entry
                    self.root.after(0, lambda i=i: self.progress.config(value=i + 1))
        finally:
            print("Scan loop finished.")
            # Final call to ensure GUI is updated after the loop finishes
            self.root.after(0, self.finish_scan)
    
    def finish_scan(self):
        """Update the GUI after the scan is complete."""
        self.progress.stop()
        self.progress['value'] = 0
        self.update_treeview()
        month_count = sum(len(m) for m in self.file_data.values())
        self.status_label.config(text=self._('status_scan_complete', month_count))
        print(f"Scan complete. Found data for {month_count} months.")
        self.scan_button.config(state='normal')
        if self.file_data:
            self.delete_button.config(state='normal')

    def update_treeview(self):
        """Clear and repopulate the treeview with the latest file data."""
        for item in self.tree.get_children():
            self.tree.delete(item)

        sorted_years = sorted(self.file_data.keys(), reverse=True)
        for year in sorted_years:
            year_node = self.tree.insert('', 'end', values=(self._('year_prefix', year), "", ""), open=True)
            sorted_months = sorted(self.file_data[year].keys(), reverse=True)
            for month in sorted_months:
                data = self.file_data[year][month]
                size_mb = round(data['size'] / (1024 * 1024), 2)
                file_count = len(data['paths'])
                # Store year and month in the item's tags for later retrieval
                item_id = self.tree.insert(year_node, 'end', values=(f"  └ {month:02d}", f"{size_mb:,.2f}", f"{file_count:,}"))
                self.tree.item(item_id, tags=(str(year), str(month)))

    def on_tree_double_click(self, event):
        """Handle double-click event on the treeview to open thumbnail viewer."""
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
        """Show context menu for a month node to delete the whole month."""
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
        paths = self.file_data.get(year, {}).get(month, {}).get('paths', [])
        if not paths:
            return
        self._context_month = (year, month)
        self.tree_menu.entryconfig(0, label=self._('context_delete_month', year, f"{month:02d}", len(paths)))
        self.tree_menu.tk_popup(event.x_root, event.y_root)

    def tree_delete_month(self):
        """Delete all images of the right-clicked month."""
        if not self._context_month or getattr(self, '_deletion_active', False):
            return
        year, month = self._context_month
        paths = self.file_data.get(year, {}).get(month, {}).get('paths', [])
        if not paths:
            return
        dialog = ConfirmationDialog(self.root, self, year, month, paths,
                                    message_key='confirm_delete_month_msg', total_file_count=len(paths))
        self.root.wait_window(dialog.top)
        if not dialog.confirmed:
            return
        if self._deletion_active:
            return
        self._deletion_active = True
        self.scan_button.config(state='disabled')
        self.delete_button.config(state='disabled')
        self.status_label.config(text=self._('status_deleting', '0', len(paths)))
        threading.Thread(target=self.delete_thread, args=(paths,), daemon=True).start()

    def start_delete(self):
        """Confirm and start the deletion process."""
        if getattr(self, '_deletion_active', False):
            return
        try:
            target_year = int(self.year_spinbox.get())
            target_month = int(self.month_spinbox.get())
        except ValueError:
            messagebox.showerror(self._('error_title'), self._('error_invalid_date'))
            return

        paths_to_delete = []
        image_extensions = ('.jpg', '.jpeg', '.png', '.gif', '.bmp')
        image_paths_to_preview = []
        
        for year, months in self.file_data.items():
            for month, data in months.items():
                if year < target_year or (year == target_year and month <= target_month):
                    paths_to_delete.extend(data['paths'])
                    # Collect image paths for preview
                    for path in data['paths']:
                        if path.lower().endswith(image_extensions):
                            image_paths_to_preview.append(path)
        
        if not paths_to_delete:
            self.status_label.config(text="No files to delete for the selected period.")
            return

        dialog = ConfirmationDialog(self.root, self, target_year, target_month, image_paths_to_preview,
                                    total_file_count=len(paths_to_delete))
        self.root.wait_window(dialog.top)

        if dialog.confirmed:
            if self._deletion_active:
                return
            self._deletion_active = True
            self.scan_button.config(state='disabled')
            self.delete_button.config(state='disabled')
            self.status_label.config(text=self._('status_deleting', '0', len(paths_to_delete)))
            threading.Thread(target=self.delete_thread, args=(paths_to_delete,), daemon=True).start()
        else:
            self.status_label.config(text=self._('status_deletion_cancelled'))

    def delete_thread(self, paths_to_delete):
        """The actual deletion logic that runs in the background."""
        from lib.ThumbnailViewerWindow import delete_paths
        result = delete_paths(paths_to_delete, lambda current, total: self.root.after(
            0, lambda current=current, total=total: self.update_delete_progress(current, total)))
        self.root.after(0, lambda: self.finish_delete(result))

    def update_delete_progress(self, current, total):
        self.progress.config(maximum=max(total, 1), value=current)
        self.status_label.config(text=self._('status_deleting', current, total))

    def finish_delete(self, result):
        """Update the GUI after deletion is complete."""
        deleted_count, error_count = len(result.succeeded), len(result.failed)
        succeeded = set(result.succeeded)
        for months in self.file_data.values():
            for data in months.values():
                data['paths'][:] = [path for path in data['paths'] if path not in succeeded]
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
        self.scan_button.config(state='normal')
        self.delete_button.config(state='normal' if any(months for months in self.file_data.values()) else 'disabled')
        self._deletion_active = False
