import os
import random
from tkinter import ttk, Frame, Label, Scrollbar, Canvas, Toplevel
from lib.ToolTip import ToolTip
from lib.ImportCheck import import_PIL
from lib.ui_theme import COLORS, configure_toplevel

Image, ImageTk = import_PIL()


def confirmation_message(app, year, month, count=None, message_key='confirm_delete_msg'):
    if message_key == 'confirm_delete_month_msg':
        if app.lang == 'zh':
            return app._(message_key, year, f"{month:02d}", count)
        return app._(message_key, year=year, month=f"{month:02d}", count=count)
    if app.lang == 'zh':
        return app._(message_key, year, month)
    return app._(message_key, year=year, month=month)

class ConfirmationDialog:
    """A custom dialog to confirm deletion with image previews."""
    def __init__(self, parent, app, year, month, image_paths, message_key='confirm_delete_msg',
                 total_file_count=None):
        self.parent = parent
        self.app = app
        self.confirmed = False
        
        self.top = Toplevel(parent)
        configure_toplevel(self.top)
        self.top.title(self.app._('confirm_delete_title'))
        self.top.transient(parent)
        self.top.grab_set()
        self.top.minsize(520, 360)

        # Message
        count = (total_file_count if total_file_count is not None else len(image_paths)) \
            if message_key == 'confirm_delete_month_msg' else None
        msg = confirmation_message(self.app, year, month, count, message_key)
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
        """Load a sample of images and display them."""
        sample_size = 20
        decodable_paths = []
        for path in image_paths:
            try:
                with Image.open(path) as image:
                    image.verify()
                decodable_paths.append(path)
            except Exception:
                continue
        paths_to_show = random.sample(decodable_paths, min(len(decodable_paths), sample_size))
        self._preview_paths = paths_to_show
        
        for i, path in enumerate(paths_to_show):
            try:
                image = Image.open(path)
                image.thumbnail((100, 100)) # Resize in-place
                photo = ImageTk.PhotoImage(image)
                self.photo_references.append(photo)

                row, col = divmod(i, 4)
                item_frame = Frame(self.scrollable_frame, bg=COLORS['surface'])
                item_frame.grid(row=row, column=col, padx=5, pady=5)
                
                img_label = Label(item_frame, image=photo, bg=COLORS['surface'])
                img_label.pack()
                
                # Show filename as a tooltip
                ToolTip(img_label, os.path.basename(path))

            except Exception as e:
                print(f"Could not load thumbnail for {path}: {e}")

    def confirm(self):
        self.confirmed = True
        self.top.destroy()

    def cancel(self):
        self.confirmed = False
        self.top.destroy()
