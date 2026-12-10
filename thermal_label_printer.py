"""Thermal label printer GUI for 12 V / 24 V cell sheets.

Run:  python thermal_label_printer.py
Needs Pillow (preview) and pywin32 (printing, Windows only).
"""
import re
from decimal import Decimal
import sys
import tkinter as tk
from tkinter import messagebox, ttk

from PIL import Image, ImageDraw, ImageFont, ImageTk

try:
    import win32con
    import win32gui
    import win32print
    import win32ui
    from PIL import ImageWin
    HAS_WIN32 = True
except ImportError:
    HAS_WIN32 = False

# ---------------------------------------------------------------- settings
PAGE_SIZES = {  # name: (width, height) in inches. Add your own here.
    "4x4": (4, 4),
    "4x6": (4, 6),
    "4x8": (4, 8),
    "6x4": (6, 4),
    "6x8": (6, 8),
}
# For each mode: (left column, right column)
MODES = {
    "12 V": (["C1", "C2"], ["C3", "C4"]),
    "24 V": (["C1", "C2", "C3", "C4"], ["C5", "C6", "C7", "C8"]),
}
DEFAULT_DPI = 203      # common thermal printer resolution (used for preview)
MARGIN_IN = 0.3        # default blank border around each set (inches)

BOLD_FONTS = ["arialbd.ttf", "DejaVuSans-Bold.ttf", "Arial Bold.ttf"]
REGULAR_FONTS = ["arial.ttf", "DejaVuSans.ttf", "Arial.ttf"]


# ---------------------------------------------------------------- rendering
def load_font(names, size_px):
    for name in names:
        try:
            return ImageFont.truetype(name, size_px)
        except OSError:
            continue
    raise RuntimeError("No usable TrueType font found: " + ", ".join(names))


def wrap_text(text, font, first_width, other_width):
    """Word wrap. The first line may be narrower because a label precedes it."""
    lines = []
    for paragraph in text.split("\n"):
        current = ""
        for word in paragraph.split():
            limit = other_width if lines else first_width
            trial = f"{current} {word}".strip()
            if font.getlength(trial) <= limit:
                current = trial
                continue
            if current:
                lines.append(current)
                current = ""
                limit = other_width
            # Break a single word that is wider than the line
            while font.getlength(word) > limit and len(word) > 1:
                cut = len(word) - 1
                while cut > 1 and font.getlength(word[:cut]) > limit:
                    cut -= 1
                lines.append(word[:cut])
                word = word[cut:]
                limit = other_width
            current = word
        lines.append(current)
    return lines or [""]


def max_min(cells):
    """Return (max text, min text) of the differences between neighbours.

    The differences are C2-C1, C3-C2, C4-C3 and so on, in cell order.
    A difference is skipped if either cell is blank or has no number.
    The first number in each box is used, so "3.32" and "3.32 V" both work.
    """
    def number(text):
        match = re.search(r"-?(?:\d+(?:\.\d*)?|\.\d+)", text.replace(",", "."))
        return Decimal(match.group()) if match else None

    names = sorted(cells, key=lambda n: int(n[1:]))
    nums = [number(cells[n]) for n in names]
    diffs = [b - a for a, b in zip(nums, nums[1:])
             if a is not None and b is not None]
    if not diffs:
        return "", ""
    return format(max(diffs), "f"), format(min(diffs), "f")


def draw_set(data, width, height, dpi, label_pt, text_pt, margin_in):
    """Draw one set into its own image. Returns (image, fits)."""
    image = Image.new("L", (width, height), 255)
    draw = ImageDraw.Draw(image)

    label_px = max(1, round(label_pt * dpi / 72))
    text_px = max(1, round(text_pt * dpi / 72))
    bold = load_font(BOLD_FONTS, label_px)
    regular = load_font(REGULAR_FONTS, text_px)

    margin = round(margin_in * dpi)
    gap = round(0.12 * dpi)
    ascent = max(bold.getmetrics()[0], regular.getmetrics()[0])
    descent = max(bold.getmetrics()[1], regular.getmetrics()[1])
    line_h = ascent + descent
    row_gap = round(line_h * 0.35)
    usable = width - 2 * margin
    column_w = (usable - gap) // 2
    column_x = [margin, margin + column_w + gap]
    fits = True

    def put(x, y, string, font):
        # "ls" = left, baseline: keeps bold and regular text aligned
        draw.text((x, y + ascent), string, font=font, fill=0, anchor="ls")

    def field(x, y, label, value, field_w):
        """Draw 'label value' with wrapping. Returns the height used."""
        nonlocal fits
        prefix = f"{label}: "
        prefix_w = bold.getlength(prefix)
        if prefix_w > field_w:
            fits = False
        put(x, y, prefix, bold)
        lines = wrap_text(value, regular,
                          max(1, field_w - prefix_w), max(1, field_w))
        # If nothing fits beside the label, start the value underneath it
        first_x = x + prefix_w
        for i, line in enumerate(lines):
            if regular.getlength(line) > field_w:
                fits = False
            put(first_x if i == 0 else x, y + i * line_h, line, regular)
        if regular.getlength(lines[0]) > field_w - prefix_w:
            fits = False
        return len(lines) * line_h

    def checkbox(x, y, label, checked):
        nonlocal fits
        put(x, y, label, bold)
        side = round(label_px * 0.9)
        bx = x + round(bold.getlength(label + " "))
        by = y + ascent - side
        stroke = max(2, label_px // 12)
        draw.rectangle([bx, by, bx + side, by + side], outline=0, width=stroke)
        if checked:
            inset = stroke * 2
            for a, b in (((bx + inset, by + inset),
                          (bx + side - inset, by + side - inset)),
                         ((bx + inset, by + side - inset),
                          (bx + side - inset, by + inset))):
                draw.line([a, b], fill=0, width=stroke + 1)
        if bx + side > x + column_w:
            fits = False

    y = margin
    put(margin, y, data["title"], bold)
    y += line_h
    draw.line([margin, y + row_gap // 2, width - margin, y + row_gap // 2],
              fill=0, width=max(2, dpi // 100))
    y += row_gap * 2

    left, right = MODES[data["mode"]]
    for left_name, right_name in zip(left, right):
        h1 = field(column_x[0], y, left_name, data["cells"][left_name], column_w)
        h2 = field(column_x[1], y, right_name, data["cells"][right_name], column_w)
        y += max(h1, h2) + row_gap

    highest, lowest = max_min(data["cells"])
    h1 = field(column_x[0], y, "Max", highest, column_w)
    h2 = field(column_x[1], y, "Min", lowest, column_w)
    y += max(h1, h2) + row_gap

    checkbox(column_x[0], y, "Charge", data["charge"])
    checkbox(column_x[1], y, "Discharge", data["discharge"])
    y += line_h + row_gap

    y += field(margin, y, "Notes", data["notes"], usable)

    if y > height - margin:
        fits = False
    return image, fits


def render_page(sections, size_name, dpi, label_pt, text_pt, margin_in):
    """Render the sheet. 'sections' holds one or two sets of data.

    Returns (image, list of section numbers that are cut off).
    """
    width_in, height_in = PAGE_SIZES[size_name]
    width, height = round(width_in * dpi), round(height_in * dpi)
    page = Image.new("L", (width, height), 255)
    slot_h = height // len(sections)
    cut_off = []

    for i, data in enumerate(sections):
        image, fits = draw_set(data, width, slot_h, dpi, label_pt, text_pt,
                               margin_in)
        page.paste(image, (0, i * slot_h))
        if not fits:
            cut_off.append(i + 1)

    if len(sections) > 1:  # dashed cut line between the two sections
        draw = ImageDraw.Draw(page)
        dash = max(4, dpi // 12)
        for x in range(0, width, dash * 2):
            draw.line([x, slot_h, x + dash, slot_h], fill=0,
                      width=max(1, dpi // 150))
    return page, cut_off


# ---------------------------------------------------------------- printing
def list_printers():
    if not HAS_WIN32:
        return [], ""
    flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
    names = [p[2] for p in win32print.EnumPrinters(flags)]
    try:
        default = win32print.GetDefaultPrinter()
    except Exception:
        default = ""
    return names, default


def open_printer_dc(printer, size_name):
    """Create a device context with the chosen paper size requested."""
    width_in, height_in = PAGE_SIZES[size_name]
    handle = win32print.OpenPrinter(printer)
    try:
        devmode = win32print.GetPrinter(handle, 2)["pDevMode"]
        if devmode is not None:
            devmode.PaperSize = 0  # custom size
            devmode.PaperWidth = round(width_in * 254)   # tenths of a mm
            devmode.PaperLength = round(height_in * 254)
            devmode.Orientation = win32con.DMORIENT_PORTRAIT
            devmode.Fields |= (win32con.DM_PAPERSIZE | win32con.DM_PAPERWIDTH |
                               win32con.DM_PAPERLENGTH |
                               win32con.DM_ORIENTATION)
            # Let the driver validate and merge the changes (this job only)
            win32print.DocumentProperties(
                0, handle, printer, devmode, devmode,
                win32con.DM_IN_BUFFER | win32con.DM_OUT_BUFFER)
    finally:
        win32print.ClosePrinter(handle)

    hdc = win32gui.CreateDC("WINSPOOL", printer, devmode)
    return win32ui.CreateDCFromHandle(hdc)


def print_page(printer, sections, size_name, label_pt, text_pt, copies,
               margin_in):
    dc = open_printer_dc(printer, size_name)
    try:
        dpi_x = dc.GetDeviceCaps(win32con.LOGPIXELSX)
        dpi_y = dc.GetDeviceCaps(win32con.LOGPIXELSY)
        area_w = dc.GetDeviceCaps(win32con.HORZRES)
        area_h = dc.GetDeviceCaps(win32con.VERTRES)

        page, _ = render_page(sections, size_name, dpi_x, label_pt, text_pt,
                              margin_in)
        # Pure black and white prints crisper on thermal heads
        page = page.point(lambda v: 255 if v > 160 else 0).convert("RGB")

        # Actual size, shrinking only if the printable area is smaller
        target_w = page.width
        target_h = page.height * dpi_y / dpi_x
        scale = min(1.0, area_w / target_w, area_h / target_h)
        target_w, target_h = int(target_w * scale), int(target_h * scale)
        left = max(0, (area_w - target_w) // 2)

        dc.StartDoc("Cell label")
        try:
            dib = ImageWin.Dib(page)
            for _ in range(copies):
                dc.StartPage()
                dib.draw(dc.GetHandleOutput(),
                         (left, 0, left + target_w, target_h))
                dc.EndPage()
            dc.EndDoc()
        except Exception:
            dc.AbortDoc()
            raise
        return scale
    finally:
        dc.DeleteDC()


# ---------------------------------------------------------------- GUI
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Thermal Label Printer")
        self.geometry("1000x800")
        self.minsize(820, 740)

        self.size_name = tk.StringVar(value="4x6")
        self.printer = tk.StringVar()
        self.label_pt = tk.StringVar(value="16")
        self.text_pt = tk.StringVar(value="16")
        self.copies = tk.StringVar(value="1")
        self.margin = tk.StringVar(value=str(MARGIN_IN))
        self.double = tk.BooleanVar(value=False)
        self.status = tk.StringVar()

        # One entry per section, each with its own voltage and entries
        self.sections = []
        self.preview_image = None
        self.preview_photo = None

        self._build()
        self.refresh_printers()
        self.toggle_double()
        self.after(100, self.update_preview)

    def _build(self):
        left = ttk.Frame(self, padding=10)
        left.pack(side="left", fill="y")
        right = ttk.LabelFrame(self, text="Preview", padding=6)
        right.pack(side="right", fill="both", expand=True, padx=(0, 10), pady=10)

        settings = ttk.LabelFrame(left, text="Print settings", padding=8)
        settings.pack(fill="x")
        settings.columnconfigure(1, weight=1)

        ttk.Label(settings, text="Printer").grid(row=0, column=0, sticky="w")
        self.printer_box = ttk.Combobox(settings, textvariable=self.printer,
                                        state="readonly", width=28)
        self.printer_box.grid(row=0, column=1, sticky="ew", pady=2)
        ttk.Button(settings, text="Refresh", command=self.refresh_printers).grid(
            row=0, column=2, padx=(4, 0))

        ttk.Label(settings, text="Page size (in)").grid(row=1, column=0, sticky="w")
        size_box = ttk.Combobox(settings, textvariable=self.size_name,
                                values=list(PAGE_SIZES), state="readonly", width=8)
        size_box.grid(row=1, column=1, sticky="w", pady=2)
        size_box.bind("<<ComboboxSelected>>", lambda e: self.update_preview())

        spins = [("Prompt size (pt)", self.label_pt, 6, 72),
                 ("Text size (pt)", self.text_pt, 6, 72),
                 ("Copies", self.copies, 1, 99)]
        for row, (label, var, low, high) in enumerate(spins, start=2):
            ttk.Label(settings, text=label).grid(row=row, column=0,
                                                 sticky="w", padx=(0, 8))
            ttk.Spinbox(settings, from_=low, to=high, textvariable=var,
                        width=6).grid(row=row, column=1, sticky="w", pady=2)

        ttk.Checkbutton(settings, text="Double up (2 sets on one sheet)",
                        variable=self.double, command=self.toggle_double).grid(
            row=5, column=0, columnspan=3, sticky="w", pady=(4, 0))

        ttk.Label(settings, text="Margin (in)").grid(row=6, column=0, sticky="w")
        ttk.Spinbox(settings, from_=0, to=1, increment=0.05, width=6,
                    textvariable=self.margin,
                    command=self.update_preview).grid(
            row=6, column=1, sticky="w", pady=2)

        # Section 1 sits under the settings. Section 2 gets its own column,
        # shown between this one and the preview when double up is checked.
        self.left_column = left
        self.preview_frame = right
        self.second_column = ttk.Frame(self, padding=(0, 10, 10, 10))
        for number, parent in ((1, left), (2, self.second_column)):
            self.sections.append(self._build_section(parent, number))
        self.sections[0]["panel"].pack_configure(pady=(12, 0))

        buttons = ttk.Frame(left)
        buttons.pack(fill="x", pady=(12, 4))
        ttk.Button(buttons, text="Update Preview",
                   command=self.update_preview).pack(side="left")
        self.print_button = ttk.Button(buttons, text="Print",
                                       command=self.do_print)
        self.print_button.pack(side="left", padx=8)

        ttk.Label(left, textvariable=self.status, wraplength=360,
                  foreground="#a33").pack(fill="x")

        self.canvas = tk.Canvas(right, background="#888", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda e: self.show_preview())

    def _build_section(self, parent, number):
        """One panel: its own voltage dropdown and a form for each voltage."""
        panel = ttk.LabelFrame(parent, text=f"Section {number}", padding=8)
        panel.pack(fill="x")
        section = {"panel": panel, "mode": tk.StringVar(value="12 V"),
                   "title": tk.StringVar(value="12 V"), "last_mode": "12 V"}

        top = ttk.Frame(panel)
        top.pack(fill="x", pady=(0, 4))
        ttk.Label(top, text="Battery").pack(side="left", padx=(0, 8))
        mode_box = ttk.Combobox(top, textvariable=section["mode"],
                                values=list(MODES), state="readonly", width=8)
        mode_box.pack(side="left")
        mode_box.bind("<<ComboboxSelected>>",
                      lambda e: self.change_mode(section))
        ttk.Button(top, text="Clear",
                   command=lambda: self.clear_form(section)).pack(side="right")

        heading = ttk.Frame(panel)
        heading.pack(fill="x", pady=(0, 4))
        ttk.Label(heading, text="Label title", font=("Arial", 10, "bold")).pack(
            side="left", padx=(0, 8))
        title_box = ttk.Entry(heading, textvariable=section["title"])
        title_box.pack(side="left", fill="x", expand=True)
        title_box.bind("<KeyRelease>", lambda e: self.update_preview())

        section["forms"] = {name: self._build_form(panel, name)
                            for name in MODES}
        if number == 2:
            ttk.Button(panel, text="Copy from Section 1",
                       command=self.copy_first).pack(side="bottom", anchor="w",
                                                     pady=(8, 0))
        return section

    def _build_form(self, parent, mode):
        frame = ttk.Frame(parent)
        frame.columnconfigure(1, weight=1)
        frame.columnconfigure(3, weight=1)
        cells = {}
        left, right = MODES[mode]
        for col, names in ((0, left), (2, right)):
            for row, name in enumerate(names):
                ttk.Label(frame, text=f"{name}:", font=("Arial", 10, "bold")).grid(
                    row=row, column=col, sticky="e", padx=(4, 4))
                cells[name] = tk.StringVar()
                ttk.Entry(frame, textvariable=cells[name], width=14).grid(
                    row=row, column=col + 1, sticky="ew", pady=2)

        style = ttk.Style(self)
        style.configure("Bold.TCheckbutton", font=("Arial", 10, "bold"))
        charge, discharge = tk.BooleanVar(), tk.BooleanVar()
        row = len(left)
        ttk.Checkbutton(frame, text="Charge", variable=charge,
                        style="Bold.TCheckbutton").grid(
            row=row, column=0, columnspan=2, pady=6)
        ttk.Checkbutton(frame, text="Discharge", variable=discharge,
                        style="Bold.TCheckbutton").grid(
            row=row, column=2, columnspan=2, pady=6)

        ttk.Label(frame, text="Notes:", font=("Arial", 10, "bold")).grid(
            row=row + 1, column=0, sticky="ne", padx=4)
        notes = tk.Text(frame, width=30, height=4, wrap="word",
                        font=("Arial", 10))
        notes.grid(row=row + 1, column=1, columnspan=3, sticky="ew")
        # Tab moves to the next control instead of typing a tab character
        notes.bind("<Tab>", lambda e: (e.widget.tk_focusNext().focus_set(),
                                       "break")[1])
        return {"frame": frame, "cells": cells, "charge": charge,
                "discharge": discharge, "notes": notes}

    # ---- actions
    def show_mode(self, section):
        for name, form in section["forms"].items():
            if name == section["mode"].get():
                form["frame"].pack(fill="x")
            else:
                form["frame"].pack_forget()

    def change_mode(self, section):
        # The title follows the dropdown unless it was edited by hand
        if section["title"].get().strip() in ("", section["last_mode"]):
            section["title"].set(section["mode"].get())
        section["last_mode"] = section["mode"].get()
        self.show_mode(section)  # print settings are deliberately left alone
        self.update_preview()

    def toggle_double(self):
        """Show the Section 2 area only when double up is checked."""
        for section in self.sections:
            self.show_mode(section)
        if self.double.get():
            self.second_column.pack(side="left", fill="y",
                                    before=self.preview_frame)
            self.widen_window()
        else:
            self.second_column.pack_forget()  # entries are kept
        self.update_preview()

    def widen_window(self):
        """Make room so the extra column does not squeeze the preview."""
        self.update_idletasks()
        needed = (self.left_column.winfo_reqwidth() +
                  self.second_column.winfo_reqwidth() + 400)
        needed = min(needed, self.winfo_screenwidth())
        if self.winfo_width() < needed:
            self.geometry(f"{needed}x{self.winfo_height()}")

    def copy_first(self):
        source, target = self.sections
        mode = source["mode"].get()
        target["mode"].set(mode)
        target["title"].set(source["title"].get())
        target["last_mode"] = mode
        old, new = source["forms"][mode], target["forms"][mode]
        for name, var in old["cells"].items():
            new["cells"][name].set(var.get())
        new["charge"].set(old["charge"].get())
        new["discharge"].set(old["discharge"].get())
        new["notes"].delete("1.0", "end")
        new["notes"].insert("1.0", old["notes"].get("1.0", "end-1c"))
        self.change_mode(target)

    def clear_form(self, section):
        form = section["forms"][section["mode"].get()]
        for var in form["cells"].values():
            var.set("")
        form["charge"].set(False)
        form["discharge"].set(False)
        form["notes"].delete("1.0", "end")
        self.update_preview()

    def refresh_printers(self):
        names, default = list_printers()
        self.printer_box["values"] = names
        if self.printer.get() not in names:
            self.printer.set(default if default in names
                             else (names[0] if names else ""))
        if not HAS_WIN32:
            self.status.set("Preview only: printing needs Windows and pywin32.")

    def get_data(self, section):
        form = section["forms"][section["mode"].get()]
        return {
            "mode": section["mode"].get(),
            "title": section["title"].get().strip(),
            "cells": {k: v.get().strip() for k, v in form["cells"].items()},
            "charge": form["charge"].get(),
            "discharge": form["discharge"].get(),
            "notes": form["notes"].get("1.0", "end").strip(),
        }

    def get_all_data(self):
        count = 2 if self.double.get() else 1
        return [self.get_data(s) for s in self.sections[:count]]

    def read_number(self, var, name, low, high):
        try:
            value = int(var.get())
        except ValueError:
            raise ValueError(f"{name} must be a whole number.")
        if not low <= value <= high:
            raise ValueError(f"{name} must be between {low} and {high}.")
        return value

    def get_sizes(self):
        return (self.read_number(self.label_pt, "Prompt size", 6, 72),
                self.read_number(self.text_pt, "Text size", 6, 72))

    def get_margin(self):
        try:
            value = float(self.margin.get())
        except ValueError:
            raise ValueError("Margin must be a number.")
        if not 0 <= value <= 1:
            raise ValueError("Margin must be between 0 and 1 inch.")
        return value

    def update_preview(self):
        """Redraw the preview. Returns True/False for fits, None on error."""
        try:
            label_pt, text_pt = self.get_sizes()
            self.preview_image, cut_off = render_page(
                self.get_all_data(), self.size_name.get(), DEFAULT_DPI,
                label_pt, text_pt, self.get_margin())
        except (ValueError, RuntimeError) as error:
            self.status.set(str(error))
            return None
        if cut_off:
            names = " and ".join(f"Section {n}" for n in cut_off)
            self.status.set(f"Warning: {names} cut off. Lower the text size, "
                            "use a bigger page, or turn off double up.")
        else:
            self.status.set("")
        self.show_preview()
        return not cut_off

    def show_preview(self):
        if self.preview_image is None:
            return
        area_w = max(self.canvas.winfo_width() - 20, 50)
        area_h = max(self.canvas.winfo_height() - 20, 50)
        scale = min(area_w / self.preview_image.width,
                    area_h / self.preview_image.height)
        size = (max(1, int(self.preview_image.width * scale)),
                max(1, int(self.preview_image.height * scale)))
        shown = self.preview_image.resize(size, Image.LANCZOS)
        self.preview_photo = ImageTk.PhotoImage(shown)
        self.canvas.delete("all")
        self.canvas.create_image(self.canvas.winfo_width() // 2,
                                 self.canvas.winfo_height() // 2,
                                 image=self.preview_photo)

    def do_print(self):
        fits = self.update_preview()
        if fits is None:
            return
        if not HAS_WIN32:
            messagebox.showerror("Cannot print",
                                 "Printing needs Windows and pywin32.")
            return
        if not self.printer.get():
            messagebox.showerror("Cannot print", "Select a printer first.")
            return
        if not fits and not messagebox.askyesno(
                "Content cut off", "Some content will be cut off. Print anyway?"):
            return
        try:
            copies = self.read_number(self.copies, "Copies", 1, 99)
            label_pt, text_pt = self.get_sizes()
            scale = print_page(self.printer.get(), self.get_all_data(),
                               self.size_name.get(), label_pt, text_pt,
                               copies, self.get_margin())
        except Exception as error:
            messagebox.showerror("Print failed", str(error))
            return
        message = f"Sent to {self.printer.get()}."
        if scale < 0.95:
            message += (f" Shrunk to {scale:.0%} to fit the printer's paper; "
                        "check the page size in the printer's preferences.")
        self.status.set(message)


def main():
    if sys.platform == "win32":
        try:  # keeps the GUI sharp on high-DPI screens
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    App().mainloop()


if __name__ == "__main__":
    main()