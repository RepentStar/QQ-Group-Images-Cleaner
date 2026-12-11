import os
import queue
import threading
from tkinter import ttk, Frame, Label, Scrollbar, Canvas, Toplevel
from lib.ToolTip import ToolTip
from lib.ImportCheck import import_PIL
from lib.ui_theme import COLORS, configure_toplevel

Image, ImageTk = import_PIL()


def media_text(app, key, fallback, *args):
    """Keep older app adapters usable before their translations are updated."""
    try:
        text = app._(key, *args)
        if text != key:
            return text
    except (KeyError, IndexError, TypeError):
        pass
    return fallback.format(*args)


def preview_data(paths, records):
    """Read only filesystem metadata; safe to call from a worker."""
    items = []
    for path in paths:
        record = records.get(path)
        if record is not None:
            items.append({'path': path, 'size': record.size,
                          'time': record.mtime_ns / 1000000000,
                          'category': record.category, 'role': record.role,
                          'preview_path': (record.preview_path if record.category == 'video'
                                           and record.role == 'original' else path)})
        else:
            try:
                stat = os.stat(path)
            except OSError:
                continue
            items.append({'path': path, 'size': stat.st_size, 'time': stat.st_mtime,
                          'category': 'legacy_image', 'role': 'original', 'preview_path': path})
    return items


def decode_thumbnail(data, size):
    """Return a detached Pillow image, never a Tk image or an open file."""
    path = data.get('preview_path', data['path'])
    if not path:
        return None
    try:
        with open(path, 'rb') as stream:
            with Image.open(stream) as source:
                source.thumbnail(size)
                return source.convert('RGB').copy()
    except Exception:
        return None


def file_card_text(app, data):
    if data.get('role') == 'thumbnail':
        kind = media_text(app, 'media_thumbnail', 'Thumbnail')
    elif data.get('category') == 'video':
        kind = media_text(app, 'media_video', 'Video')
    else:
        kind = media_text(app, 'media_image', 'Image')
    return media_text(app, 'media_file_card', '{0}\n{1}\n{2} bytes',
                      kind, os.path.basename(data['path']), data.get('size', 0))


def confirmation_message(app, year, month, count=None, message_key='confirm_delete_msg',
                        month_count=None):
    if message_key == 'confirm_delete_selected_msg':
        return app._(message_key, count)
    if message_key == 'confirm_delete_filtered_msg':
        return app._(message_key, count)
    if message_key == 'confirm_delete_months_msg':
        return app._(message_key, month_count, count)
    if message_key == 'confirm_delete_month_msg':
        if app.lang == 'zh':
            return app._(message_key, year, f"{month:02d}", count)
        return app._(message_key, year=year, month=f"{month:02d}", count=count)
    if getattr(app, 'lang', 'en') == 'zh':
        return app._(message_key, year, month)
    return app._(message_key, year=year, month=month)

class ConfirmationDialog:
    """A custom dialog to confirm deletion with image previews."""
    def __init__(self, parent, app, year, month, image_paths, message_key='confirm_delete_msg',
                 total_file_count=None, deletion_records=None, month_count=None):
        self.parent = parent
        self.app = app
        self.confirmed = False
        self._closed = False
        self._results = queue.Queue()
        self._preview_generation = 0
        self._poll_id = None
        # The caller owns list generation. Never expand a deletion list here.
        self.deletion_records = tuple(deletion_records) if deletion_records is not None else tuple(
            getattr(app, 'media_files', {}).get(path) for path in image_paths
            if path in getattr(app, 'media_files', {}))
        self._records = {record.path: record for record in self.deletion_records}
        self._paths = list(image_paths)
        
        self.top = Toplevel(parent)
        configure_toplevel(self.top)
        register = getattr(app, 'register_toplevel', None)
        if callable(register):
            register(self.top)
        self.top.title(self.app._('confirm_delete_title'))
        self.top.transient(parent)
        self.top.grab_set()
        self.top.minsize(520, 360)
        self.top.protocol('WM_DELETE_WINDOW', self.cancel)
        self.top.bind('<Destroy>', self._on_destroy, add='+')

        # Message
        count = total_file_count if total_file_count is not None else len(image_paths)
        msg = confirmation_message(self.app, year, month, count, message_key,
                                   month_count=month_count)
        summary = getattr(app, 'deletion_summary', None)
        if callable(summary) and hasattr(app, 'media_files'):
            msg += '\n\n' + str(summary(list(self.deletion_records)))
        elif self.deletion_records:
            sources = '\n'.join(sorted({record.target_root for record in self.deletion_records}))
            msg += '\n\n' + media_text(app, 'media_delete_details', '{0} files | {1:.2f} MB\n{2}',
                                       count, sum(r.size for r in self.deletion_records) / (1024 * 1024), sources)
        if self.deletion_records:
            msg += '\n\n' + media_text(
                app, 'media_delete_impact',
                'Local images and videos will be removed. Text messages remain. '
                'QQ may be unable to download this media again. Failed files are retained.')
        self.message_label = Label(self.top, text=msg, justify='left', anchor='w', wraplength=700,
                                   padx=12, pady=12, bg=COLORS['background'], fg=COLORS['text'])
        self.message_label.pack(fill='x')
        self._confirmation_count = count

        # Thumbnails Frame
        thumb_frame = Frame(self.top, bd=1, relief='solid', bg=COLORS['border'])
        thumb_frame.pack(padx=12, pady=(0, 8), fill='both', expand=True)
        self.canvas = Canvas(thumb_frame, width=480, height=250, bg=COLORS['surface'],
                             highlightthickness=0, bd=0)
        
        scrollbar = Scrollbar(thumb_frame, orient="vertical", command=self.canvas.yview)
        self.scrollable_frame = Frame(self.canvas, bg=COLORS['surface'])

        self.scrollable_frame.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.create_window((0, 0), window=self.scrollable_frame, anchor="nw")
        self.canvas.configure(yscrollcommand=scrollbar.set)

        self.canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        
        self.photo_references = [] # IMPORTANT: Keep reference to avoid garbage collection
        self.load_thumbnails(image_paths, total_file_count=count)

        # Buttons
        button_frame = ttk.Frame(self.top, style='App.TFrame', padding=(12, 8, 12, 12))
        button_frame.pack(fill='x')
        ttk.Button(button_frame, text=self.app._('cancel_btn'), style='Secondary.TButton',
                   command=self.cancel).pack(side='right', padx=(8, 0))
        ttk.Button(button_frame, text=self.app._('confirm_btn'), style='Danger.TButton',
                   command=self.confirm).pack(side='right')

    def load_thumbnails(self, image_paths, total_file_count=None):
        """Choose at most 20 candidates before doing any filesystem decoding."""
        self._preview_generation += 1
        self._preview_complete = False
        paths = list(dict.fromkeys(image_paths))
        samples = []
        for category in ('image', 'legacy_image', 'video'):
            match = next((p for p in paths if p in self._records and
                          self._records[p].category == category), None)
            if match is not None:
                samples.append(match)
        for path in paths:
            if len(samples) >= 20:
                break
            if path not in samples:
                samples.append(path)
        self._preview_paths = samples
        self._schedule_poll()
        threading.Thread(target=self._load_thumbnails_worker,
                         args=(samples, dict(self._records), self._preview_generation, self._results),
                         daemon=True).start()

    @staticmethod
    def _load_thumbnails_worker(paths, records, generation, results):
        items = preview_data(paths, records)
        decoded = [(item, decode_thumbnail(item, (100, 100))) for item in items]
        results.put((generation, decoded))

    def _schedule_poll(self):
        if not self._closed and self._poll_id is None:
            self._poll_id = self.top.after(25, self._poll_results)

    def _poll_results(self):
        if self._poll_id is not None:
            self.top.after_cancel(self._poll_id)
        self._poll_id = None
        if self._closed:
            return
        try:
            for _ in range(100):
                generation, decoded = self._results.get_nowait()
                if generation != self._preview_generation:
                    continue
                for widget in self.scrollable_frame.winfo_children():
                    widget.destroy()
                self.photo_references.clear()
                for i, (data, image) in enumerate(decoded):
                    photo = ImageTk.PhotoImage(image, master=self.top) if image is not None else None
                    if photo is not None:
                        self.photo_references.append(photo)
                    frame = Frame(self.scrollable_frame, bg=COLORS['surface'], width=110, height=120)
                    frame.grid(row=i // 4, column=i % 4, padx=5, pady=5)
                    label = Label(frame, image=photo, text='' if photo else file_card_text(self.app, data),
                                  wraplength=105, bg=COLORS['surface'], fg=COLORS['text'])
                    label.pack()
                    ToolTip(label, data['path'])
                self._preview_complete = True
        except queue.Empty:
            pass
        if not self._preview_complete:
            self._schedule_poll()

    def _on_destroy(self, event):
        if event.widget is self.top:
            self._closed = True
            self._preview_generation += 1
            self.photo_references.clear()
            if self._poll_id is not None:
                self.top.after_cancel(self._poll_id)
                self._poll_id = None

    def confirm(self):
        self.confirmed = True
        self._closed = True
        self.top.destroy()

    def cancel(self):
        self.confirmed = False
        self._closed = True
        self.top.destroy()
