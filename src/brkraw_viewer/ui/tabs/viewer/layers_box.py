"""The "Layers" box of the Viewer tab's top row.

Lists the layers in draw order (top row is drawn last, the base layer is the last row) with a
visibility toggle, and holds one row of icon buttons (New label layer, Up, Down, Delete) and the Underlay button. Selecting an editable
label layer makes it the paint target; for a non-base image layer the box also sets the colormap and
the display range. The widgets are thin: every change goes through the controller callbacks, and the
list is rebuilt from ``viewer_layer_rows`` whenever the controller renders (so layers added or removed
from the GUI, from the Python layers API or by a scan reload show up).
"""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk
from typing import Callable, Optional

from brkraw_viewer.ui.components.tooltip import Tooltip
from brkraw_viewer.ui.tabs.viewer.layout import BUTTON_WIDTH, COL_GAP, FRAME_PAD, ROW_GAP

CMAPS = ("gray", "hot", "jet", "red", "green", "blue")
_BOX = 13
_CHECK_COL = 26  # minimum width of the check column: image 13 px + padding
_WIN_INDENT = 20  # Treeview item indent Windows themes apply regardless of the style
_CHECK_PAD = 6  # minimum padding on each side of the box


def _to_int(value: object) -> int:
    try:
        return int(float(str(value).split()[0]))
    except Exception:
        return 0


def check_column_width(style: ttk.Style, master: tk.Misc, style_name: str = "Layers.Treeview") -> int:
    """Width of tree column #0: the platform's item indent + box + padding on both sides."""
    indent = 0
    for name in (style_name, "Treeview"):
        indent = _to_int(style.lookup(name, "indent"))
        if indent:
            break
    pad = 0
    for name in ("Treeitem", style_name, "Treeview"):
        pad = max(pad, _to_int(style.lookup(name, "padding")))
    try:
        windows = str(master.tk.call("tk", "windowingsystem")) == "win32"
    except Exception:
        windows = False
    if windows and not indent:
        indent = _WIN_INDENT
    return max(_CHECK_COL, indent + _BOX + 2 * max(pad, _CHECK_PAD))
_UNDERLAY_TEXT = "Underlay..."
_UNDERLAY_MAX = 16


def _make_icon(master: tk.Misc, kind: str, color: str) -> tk.PhotoImage:
    """Draw a 13x13 plus, up arrow, down arrow or minus with pixel puts (no font glyphs)."""
    n = _BOX
    img = tk.PhotoImage(master=master, width=n, height=n)
    mid = n // 2

    def put(x0: int, y0: int, x1: int, y1: int) -> None:
        img.put(color, to=(x0, y0, x1, y1))

    if kind in ("plus", "minus"):
        put(1, mid - 1, n - 1, mid + 2)
        if kind == "plus":
            put(mid - 1, 1, mid + 2, n - 1)
    else:
        for i in range(6):
            width = 2 * i + 1
            y = (2 + i) if kind == "up" else (n - 3 - i)
            put(mid - i, y, mid + i + 1, y + 1)
        stem_y = (8, n - 1) if kind == "up" else (1, 5)
        put(mid - 1, stem_y[0] if kind == "up" else stem_y[0], mid + 2, stem_y[1])
    return img


def _make_box_image(master: tk.Misc, checked: bool) -> tk.PhotoImage:
    """Draw a small checkbox (13x13) with pixel puts; no font or glyph is involved."""
    img = tk.PhotoImage(master=master, width=_BOX, height=_BOX)
    img.put("#ffffff", to=(0, 0, _BOX, _BOX))
    edge = "#444444"
    img.put(edge, to=(0, 0, _BOX, 1))
    img.put(edge, to=(0, _BOX - 1, _BOX, _BOX))
    img.put(edge, to=(0, 0, 1, _BOX))
    img.put(edge, to=(_BOX - 1, 0, _BOX, _BOX))
    if checked:
        # a check mark: short down stroke then long up stroke, two pixels thick
        for i in range(3):
            x, y = 3 + i, 6 + i
            img.put("#1a5fb4", to=(x, y, x + 2, y + 2))
        for i in range(5):
            x, y = 5 + i, 8 - i
            img.put("#1a5fb4", to=(x, y, x + 2, y + 2))
    return img


def _make_disabled_box_image(master: tk.Misc) -> tk.PhotoImage:
    """A greyed checked box: the base row's check box, which does nothing."""
    img = tk.PhotoImage(master=master, width=_BOX, height=_BOX)
    img.put("#ececec", to=(0, 0, _BOX, _BOX))
    edge = "#b0b0b0"
    img.put(edge, to=(0, 0, _BOX, 1))
    img.put(edge, to=(0, _BOX - 1, _BOX, _BOX))
    img.put(edge, to=(0, 0, 1, _BOX))
    img.put(edge, to=(_BOX - 1, 0, _BOX, _BOX))
    for i in range(3):
        x, y = 3 + i, 6 + i
        img.put("#9a9a9a", to=(x, y, x + 2, y + 2))
    for i in range(5):
        x, y = 5 + i, 8 - i
        img.put("#9a9a9a", to=(x, y, x + 2, y + 2))
    return img


_BASE_TIP = "Base image: always shown; set its opacity with Underlay..."


def place_near(dlg: tk.Toplevel, main: tk.Misc, anchor: Optional[tk.Misc] = None) -> None:
    """Place ``dlg`` just below ``anchor`` (left-aligned) when that fits on the main window's screen,
    else centred over ``main``; always clamped inside that screen. Makes ``dlg`` transient to ``main``."""
    top = main.winfo_toplevel()
    try:
        dlg.transient(top)
    except tk.TclError:
        pass
    dlg.update_idletasks()
    w, h = dlg.winfo_reqwidth(), dlg.winfo_reqheight()
    sw, sh = max(1, top.winfo_screenwidth()), max(1, top.winfo_screenheight())
    mx, my = top.winfo_rootx(), top.winfo_rooty()
    mw, mh = top.winfo_width(), top.winfo_height()
    # Clamp box is [0, sw) x [0, sh) unless the main window's top-left corner lies outside it
    # (another monitor); then that monitor's box. A window larger than the screen stays on box 0.
    ox = (mx // sw) * sw if (mx < 0 or mx >= sw) else 0
    oy = (my // sh) * sh if (my < 0 or my >= sh) else 0
    x = y = None
    if anchor is not None:
        ax, ay = anchor.winfo_rootx(), anchor.winfo_rooty() + anchor.winfo_height() + 2
        if ox <= ax and ax + w <= ox + sw and oy <= ay and ay + h <= oy + sh:
            x, y = ax, ay
    if x is None or y is None:
        x, y = mx + (mw - w) // 2, my + (mh - h) // 2
    x = max(ox, min(x, ox + sw - w))
    y = max(oy, min(y, oy + sh - h))
    dlg.geometry(f"+{x}+{y}")


def _fmt(value: float) -> str:
    return f"{float(value):g}"


class LayersBox(ttk.LabelFrame):
    def __init__(
        self, parent: tk.Misc, *, callbacks, on_changed: Optional[Callable[[], None]] = None,
        style_parent: Optional[tk.Misc] = None,
    ) -> None:
        super().__init__(parent, text="Layers", padding=FRAME_PAD)
        self._callbacks = callbacks
        self._on_changed = on_changed
        self._rows: list[dict] = []
        self._selected: Optional[str] = None
        self._synced: Optional[tuple] = None
        self._busy = False
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)  # a taller Layers box gives the list the extra height

        list_frame = ttk.Frame(self)
        list_frame.grid(row=0, column=0, sticky="nsew")
        list_frame.columnconfigure(0, weight=1)
        list_frame.rowconfigure(0, weight=1)
        tree_style = ttk.Style(self)
        if not _to_int(tree_style.lookup("Layers.Treeview", "indent")):
            tree_style.configure("Layers.Treeview", indent=0, padding=0)
        check_col = check_column_width(tree_style, self)
        self.tree = ttk.Treeview(
            list_frame,
            style="Layers.Treeview",
            columns=("name", "kind", "value"),
            show="tree headings",
            selectmode="browse",
            height=4,
        )
        self.img_on = _make_box_image(self, True)
        self.img_off = _make_box_image(self, False)  # kept referenced on the widget
        self.img_base = _make_disabled_box_image(self)
        self._base_tip: Optional[tk.Toplevel] = None
        self._base_tip_job: Optional[str] = None
        self.tree.heading("#0", text="")
        self.tree.heading("name", text="Name")
        self.tree.heading("kind", text="Kind")
        self.tree.column("#0", width=check_col, minwidth=check_col, stretch=False, anchor="center")
        self.tree.column("name", width=90, minwidth=60, stretch=True)
        self.tree.column("kind", width=44, minwidth=40, stretch=False)
        self.tree.heading("value", text="Value")
        self.tree.column("value", width=64, minwidth=40, stretch=False, anchor="e")
        self.tree.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(list_frame, orient=tk.VERTICAL, command=self.tree.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.bind("<Button-1>", self._on_click, add="+")
        self.tree.bind("<Motion>", self._on_motion, add="+")
        self.tree.bind("<Leave>", self._hide_base_tip, add="+")
        self.tree.bind("<ButtonPress>", self._hide_base_tip, add="+")

        buttons = ttk.Frame(self)
        buttons.grid(row=1, column=0, sticky="ew", pady=(ROW_GAP, 0))
        buttons.columnconfigure(0, weight=1)  # the one button row is right-aligned
        self._icons = {
            name: (_make_icon(self, name, "#222222"), _make_icon(self, name, "#a0a0a0"))
            for name in ("plus", "up", "down", "minus")
        }
        self.new_button = self._icon_button(buttons, "plus", "New label layer", self.new_layer)
        self.up_button = self._icon_button(buttons, "up", "Up", lambda: self.move("up"))
        self.down_button = self._icon_button(buttons, "down", "Down", lambda: self.move("down"))
        self.delete_button = self._icon_button(buttons, "minus", "Delete", self.delete)
        for idx, btn in enumerate((self.new_button, self.up_button, self.down_button, self.delete_button)):
            btn.grid(row=0, column=idx + 1, padx=(0, 2), sticky="ns")
        self.underlay_button = ttk.Button(buttons, text=_UNDERLAY_TEXT, command=self.open_underlay_dialog)
        self.underlay_button.grid(row=0, column=5, sticky="nse", padx=(COL_GAP, 0))

        # Colormap and range: built into ``style_parent`` (the side panel's Control section) when the
        # caller passes one, else into this box.
        if style_parent is None:
            style_parent = ttk.Frame(self)
            style_parent.grid(row=2, column=0, sticky="ew", pady=(ROW_GAP, 0))
        self._style_parent = style_parent
        style = ttk.Frame(style_parent)
        style.grid(row=0, column=0, sticky="ew")
        ttk.Label(style, text="Colormap").grid(row=0, column=0, sticky="w", padx=(0, 4))
        self.cmap_var = tk.StringVar(master=self, value="gray")
        self.cmap_combo = ttk.Combobox(style, textvariable=self.cmap_var, values=CMAPS, state="disabled", width=6)
        self.cmap_combo.grid(row=0, column=1, sticky="w")
        self.apply_button = ttk.Button(style, text="Apply", width=BUTTON_WIDTH, command=self.apply_style, state="disabled")
        self.apply_button.grid(row=0, column=2, sticky="e", padx=(6, 0))
        ttk.Label(style, text="Min").grid(row=1, column=0, sticky="w", padx=(0, 4), pady=(3, 0))
        self.min_var = tk.StringVar(master=self, value="")
        self.max_var = tk.StringVar(master=self, value="")
        range_row = ttk.Frame(style)
        range_row.grid(row=1, column=1, columnspan=2, sticky="w", pady=(3, 0))
        self.min_entry = ttk.Entry(range_row, textvariable=self.min_var, width=6, state="disabled")
        self.min_entry.pack(side=tk.LEFT)
        ttk.Label(range_row, text="Max").pack(side=tk.LEFT, padx=(6, 4))
        self.max_entry = ttk.Entry(range_row, textvariable=self.max_var, width=6, state="disabled")
        self.max_entry.pack(side=tk.LEFT)
        for entry in (self.min_entry, self.max_entry):
            entry.bind("<Return>", lambda _e: self.apply_style())
        self.error_var = tk.StringVar(master=self, value="")
        ttk.Label(style, textvariable=self.error_var, foreground="#b00020", wraplength=210).grid(
            row=2, column=0, columnspan=3, sticky="w"
        )

        # Opacity of the selected non-base layer (any kind), in the same Control section.
        opacity = ttk.Frame(style_parent)
        opacity.grid(row=1, column=0, sticky="ew", pady=(3, 0))
        opacity.columnconfigure(1, weight=1)
        ttk.Label(opacity, text="Opacity").grid(row=0, column=0, sticky="w", padx=(0, 4))
        self.opacity_var = tk.DoubleVar(master=self, value=100.0)
        self.opacity_text_var = tk.StringVar(master=self, value="100 %")
        self.opacity_scale = ttk.Scale(
            opacity, from_=0.0, to=100.0, orient=tk.HORIZONTAL, variable=self.opacity_var,
            command=lambda _v: self._on_opacity_move(),
        )
        self.opacity_scale.state(["disabled"])
        self.opacity_scale.bind("<ButtonRelease-1>", lambda e: self._end_opacity_drag(e), add="+")
        self.opacity_scale.grid(row=0, column=1, sticky="ew")
        self.opacity_label = ttk.Label(opacity, textvariable=self.opacity_text_var, width=6, anchor="e")
        self.opacity_label.grid(row=0, column=2, sticky="e", padx=(4, 0))
        self._opacity_syncing = False
        self._opacity_job = None
        self._opacity_pending: Optional[tuple] = None

        # Underlay (display only): an image of another scan below the shown scan. The controls live in a
        # small dialog opened by the Underlay button; the variables and widgets exist from the start.
        self.underlay_dialog = tk.Toplevel(self)
        self.underlay_dialog.withdraw()
        self.underlay_dialog.title("Underlay")
        self.underlay_dialog.resizable(False, False)
        self.underlay_dialog.protocol("WM_DELETE_WINDOW", self.underlay_dialog.withdraw)
        under = ttk.Frame(self.underlay_dialog, padding=FRAME_PAD)
        under.grid(row=0, column=0, sticky="nsew")
        under.columnconfigure(1, weight=1)
        ttk.Label(under, text="Underlay").grid(row=0, column=0, sticky="w", padx=(0, 4))
        self.underlay_var = tk.StringVar(master=self, value="none")
        self.underlay_combo = ttk.Combobox(under, textvariable=self.underlay_var, values=("none",), state="readonly", width=24)
        self.underlay_combo.grid(row=0, column=1, sticky="ew")
        self.underlay_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_underlay_select())
        ttk.Label(under, text="Scan map").grid(row=1, column=0, sticky="w", padx=(0, 4), pady=(3, 0))
        self.underlay_cmap_var = tk.StringVar(master=self, value="gray")
        self.underlay_cmap_combo = ttk.Combobox(
            under, textvariable=self.underlay_cmap_var, values=CMAPS, state="readonly", width=6
        )
        self.underlay_cmap_combo.grid(row=1, column=1, sticky="w", pady=(3, 0))
        self.underlay_cmap_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_underlay_style())
        opacity_label = ttk.Label(under, text="Scan opacity")
        opacity_label.grid(row=2, column=0, sticky="w", padx=(0, 4), pady=(3, 0))
        self.underlay_opacity_label = opacity_label
        Tooltip(opacity_label, "opacity of the scan (base) drawn over the underlay; 0 shows only the underlay")
        self.underlay_alpha_var = tk.DoubleVar(master=self, value=0.6)
        self.underlay_alpha = ttk.Scale(
            under, from_=0.0, to=1.0, orient=tk.HORIZONTAL, variable=self.underlay_alpha_var,
            command=lambda _v: self._on_underlay_alpha(),
        )
        self.underlay_alpha.grid(row=2, column=1, sticky="ew", pady=(3, 0))
        self.underlay_smooth_var = tk.BooleanVar(master=self, value=False)
        self.underlay_smooth = ttk.Checkbutton(
            under, text="Smooth overlay", variable=self.underlay_smooth_var, command=self._on_underlay_style
        )
        self.underlay_smooth.grid(row=3, column=0, columnspan=2, sticky="w", pady=(3, 0))
        self._underlay_synced: Optional[tuple] = None
        self.refresh()

    def _icon_button(self, parent: tk.Misc, name: str, tip: str, command) -> ttk.Button:
        normal, disabled = self._icons[name]
        # The text is the action name (findable by text); compound="image" shows only the icon.
        btn = ttk.Button(
            parent, text=tip, image=(normal, "disabled", disabled), compound="image", command=command, width=2
        )
        Tooltip(btn, tip)
        return btn

    def open_underlay_dialog(self) -> None:
        """Show the Underlay dialog (one instance); a second call raises it."""
        dlg = self.underlay_dialog
        try:
            place_near(dlg, self, self.underlay_button)
            dlg.deiconify()
            dlg.lift()
            dlg.focus_set()
        except tk.TclError:
            pass

    # ----- state -----

    @property
    def selected_layer(self) -> Optional[str]:
        return self._selected

    @staticmethod
    def _display_name(row: dict) -> str:
        return f"{row['name']} (base)" if row["base"] else str(row["name"])

    def _row(self, layer_id: Optional[str]) -> Optional[dict]:
        for row in self._rows:
            if row["id"] == layer_id:
                return row
        return None

    def refresh(self) -> None:
        """Rebuild the list from the controller; keeps the selection and any typed range."""
        getter = getattr(self._callbacks, "viewer_layer_rows", None)
        rows = list(getter()) if callable(getter) else []
        sel_getter = getattr(self._callbacks, "viewer_selected_layer", None)
        ctrl_sel = sel_getter() if callable(sel_getter) else None
        ids = [r["id"] for r in rows]
        if ctrl_sel is not None and ctrl_sel in ids:
            self._selected = ctrl_sel  # the paint target (new layer, API, Python) wins
        elif self._selected not in ids:
            self._selected = None
        else:
            chosen = next(r for r in rows if r["id"] == self._selected)
            if chosen["kind"] == "label" and chosen["editable"]:
                self._selected = None  # the paint target was cleared elsewhere
        self._rows = rows
        self._busy = True
        try:
            self.tree.delete(*self.tree.get_children())
            for row in rows:
                name = self._display_name(row)
                self.tree.insert(
                    "", tk.END, iid=row["id"], text="",
                    image=self.img_base if row["base"] else (self.img_on if row["visible"] else self.img_off), values=(name, row["kind"], row.get("value", "")),
                )
            if self._selected is not None:
                self.tree.selection_set(self._selected)
                self.tree.see(self._selected)
        finally:
            self._busy = False
        self._refresh_buttons()
        self._refresh_style()
        self._refresh_underlay()

    # ----- underlay -----

    def _refresh_underlay(self) -> None:
        getter = getattr(self._callbacks, "viewer_underlay_state", None)
        state = getter() if callable(getter) else None
        enabled = bool(state) and len(state.get("options", ())) > 1
        self.underlay_combo.configure(state="readonly" if enabled else "disabled")
        self.underlay_cmap_combo.configure(state="readonly" if enabled else "disabled")
        self.underlay_alpha.configure(state="normal" if enabled else "disabled")
        self.underlay_smooth.configure(state="normal" if enabled else "disabled")
        if not state:
            return
        key = (tuple(state["options"]), state["selected"], state["cmap"], state["alpha"], state["smooth"])
        if key == self._underlay_synced:
            return
        self._underlay_synced = key
        self.underlay_combo.configure(values=tuple(state["options"]))
        self.underlay_var.set(state["selected"])
        self.underlay_cmap_var.set(state["cmap"])
        self.underlay_alpha_var.set(float(state["alpha"]))
        self.underlay_smooth_var.set(bool(state["smooth"]))
        self._refresh_underlay_text(state["selected"])

    def _refresh_underlay_text(self, selected: object) -> None:
        name = str(selected) if selected is not None else "none"
        if name in ("", "none"):
            self.underlay_button.configure(text=_UNDERLAY_TEXT)
            return
        if len(name) > _UNDERLAY_MAX:
            name = name[: _UNDERLAY_MAX - 3] + "..."
        self.underlay_button.configure(text=f"Underlay: {name}")

    def _on_underlay_select(self) -> None:
        handler = getattr(self._callbacks, "on_viewer_underlay_select", None)
        if callable(handler):
            handler(self.underlay_var.get())
        self._refresh_underlay()

    def _on_underlay_alpha(self) -> None:
        self._on_underlay_style()

    def _on_underlay_style(self) -> None:
        handler = getattr(self._callbacks, "on_viewer_underlay_style", None)
        if callable(handler):
            handler(self.underlay_cmap_var.get(), round(float(self.underlay_alpha_var.get()), 2), bool(self.underlay_smooth_var.get()))

    def _refresh_buttons(self) -> None:
        row = self._row(self._selected)
        getter = getattr(self._callbacks, "viewer_paint_state", None)
        state = getter() if callable(getter) else {}
        self.new_button.configure(state="normal" if state.get("can_new") else "disabled")
        self.up_button.configure(state="normal" if row and row["can_up"] else "disabled")
        self.down_button.configure(state="normal" if row and row["can_down"] else "disabled")
        self.delete_button.configure(state="normal" if row and row["can_delete"] else "disabled")

    def _refresh_opacity(self) -> None:
        row = self._row(self._selected)
        self._opacity_syncing = True
        try:
            if row is None or not row.get("can_opacity"):
                self.opacity_scale.state(["disabled"])
                self.opacity_var.set(100.0)
                self.opacity_text_var.set("")
                return
            self.opacity_scale.state(["!disabled"])
            if self._opacity_pending is None:  # do not fight a value not yet applied
                pct = round(float(row["alpha"]) * 100.0)
                self.opacity_var.set(float(pct))
                self.opacity_text_var.set(f"{pct} %")
        finally:
            self._opacity_syncing = False

    def _on_opacity_move(self) -> None:
        if self._opacity_syncing:
            return
        row = self._row(self._selected)
        if row is None or not row.get("can_opacity"):
            return
        pct = int(round(float(self.opacity_var.get())))
        self.opacity_text_var.set(f"{pct} %")
        self._opacity_pending = (row["id"], pct / 100.0)
        if self._opacity_job is None:  # throttle: one redraw per ~40 ms while dragging
            self._flush_opacity()
            self._opacity_job = self.after(40, self._opacity_tick)

    def _opacity_tick(self) -> None:
        self._opacity_job = None
        if self._opacity_pending is not None:
            self._flush_opacity()
            self._opacity_job = self.after(40, self._opacity_tick)

    def _end_opacity_drag(self, _event: Optional[tk.Event] = None) -> None:
        if self._opacity_job is not None:
            try:
                self.after_cancel(self._opacity_job)
            except Exception:
                pass
            self._opacity_job = None
        self._flush_opacity()

    def _flush_opacity(self) -> None:
        pending, self._opacity_pending = self._opacity_pending, None
        if pending is None:
            return
        try:
            self._call("on_viewer_layer_alpha", pending[0], pending[1])
        except ValueError as exc:
            self.error_var.set(str(exc))
            return
        self._after_change()

    def _refresh_style(self) -> None:
        self._refresh_opacity()
        row = self._row(self._selected)
        parent = self._style_parent
        if isinstance(parent, ttk.LabelFrame):
            parent.configure(text="Layer" if row is None else f"Layer: {self._display_name(row)}")
        if row is None or not row["can_style"]:
            self._synced = None
            self.cmap_var.set("gray")
            self.min_var.set("")
            self.max_var.set("")
            self.cmap_combo.configure(state="disabled")
            self.min_entry.configure(state="disabled")
            self.max_entry.configure(state="disabled")
            self.apply_button.configure(state="disabled")
            self.error_var.set("")
            return
        self.cmap_combo.configure(state="readonly")
        self.min_entry.configure(state="normal")
        self.max_entry.configure(state="normal")
        self.apply_button.configure(state="normal")
        key = (row["id"], row["cmap"], row["window"])
        if key != self._synced:  # do not overwrite what the user is typing on unrelated redraws
            self._synced = key
            self.cmap_var.set(row["cmap"])
            window = row["window"]
            self.min_var.set("" if window is None else _fmt(window[0]))
            self.max_var.set("" if window is None else _fmt(window[1]))
            self.error_var.set("")

    # ----- user actions -----

    def _call(self, name: str, *args):
        handler = getattr(self._callbacks, name, None)
        if not callable(handler):
            return None
        return handler(*args)

    def _after_change(self) -> None:
        self.refresh()
        if self._on_changed is not None:
            self._on_changed()

    def _on_select(self, _event: Optional[tk.Event] = None) -> None:
        if self._busy:
            return
        chosen = self.tree.selection()
        layer_id = chosen[0] if chosen else None
        if layer_id == self._selected:
            return  # the echo of a refresh
        self._end_opacity_drag()  # a pending value goes to the OLD layer
        self._selected = layer_id
        self._call("on_viewer_layer_select", layer_id)
        self._after_change()

    def _on_click(self, event: tk.Event) -> None:
        if self.tree.identify_region(event.x, event.y) != "tree":
            return
        if self.tree.identify_column(event.x) != "#0":
            return
        layer_id = self.tree.identify_row(event.y)
        if layer_id:
            row = self._row(layer_id)
            if row is not None and row["base"]:
                return  # the base check box is disabled
            self.toggle_visible(layer_id)

    def _on_motion(self, event: tk.Event) -> None:
        over_base = False
        if self.tree.identify_region(event.x, event.y) == "tree" and self.tree.identify_column(event.x) == "#0":
            row = self._row(self.tree.identify_row(event.y))
            over_base = row is not None and bool(row["base"])
        if not over_base:
            self._hide_base_tip()
            return
        if self._base_tip is None and self._base_tip_job is None:
            x, y = event.x_root + 12, event.y_root + 16
            self._base_tip_job = self.after(500, lambda: self._show_base_tip(x, y))

    def _show_base_tip(self, x: int, y: int) -> None:
        self._base_tip_job = None
        if self._base_tip is not None:
            return
        try:
            tip = tk.Toplevel(self)
            tip.wm_overrideredirect(True)
            tip.wm_geometry(f"+{x}+{y}")
            tk.Label(tip, text=_BASE_TIP, background="#ffffe0", relief="solid", borderwidth=1, padx=3, pady=1).pack()
            self._base_tip = tip
        except tk.TclError:
            self._base_tip = None

    def _hide_base_tip(self, _event: object = None) -> None:
        if self._base_tip_job is not None:
            try:
                self.after_cancel(self._base_tip_job)
            except tk.TclError:
                pass
            self._base_tip_job = None
        if self._base_tip is not None:
            try:
                self._base_tip.destroy()
            except tk.TclError:
                pass
            self._base_tip = None

    def toggle_visible(self, layer_id: str) -> None:
        row = self._row(layer_id)
        if row is None:
            return
        self._call("on_viewer_layer_visible", layer_id, not row["visible"])
        self._after_change()

    def new_layer(self) -> None:
        handler = getattr(self._callbacks, "on_viewer_paint_new_layer", None)
        if not callable(handler):
            return
        try:
            handler()
        except ValueError as exc:
            messagebox.showerror("New label layer", str(exc), parent=self)
        self._after_change()

    def move(self, direction: str) -> None:
        if self._selected is None:
            return
        try:
            self._call("on_viewer_layer_move", self._selected, direction)
        except ValueError as exc:
            messagebox.showerror("Layers", str(exc), parent=self)
        self._after_change()

    def delete(self) -> None:
        if self._selected is None:
            return
        try:
            self._call("on_viewer_layer_delete", self._selected)
        except ValueError as exc:
            messagebox.showerror("Layers", str(exc), parent=self)
        self._after_change()

    def apply_style(self) -> None:
        """Send the colormap and range; empty Min and Max mean the automatic window."""
        row = self._row(self._selected)
        if row is None or not row["can_style"]:
            return
        lo_text, hi_text = self.min_var.get().strip(), self.max_var.get().strip()
        window = None
        if lo_text or hi_text:
            try:
                lo, hi = float(lo_text), float(hi_text)
            except ValueError:
                self.error_var.set(f"Min and Max: got {lo_text!r} and {hi_text!r}, expected two numbers or both empty")
                return
            if not lo < hi:
                self.error_var.set(f"Min and Max: got {lo_text!r} and {hi_text!r}, expected Min < Max")
                return
            window = (lo, hi)
        try:
            self._call("on_viewer_layer_style", row["id"], str(self.cmap_var.get()), window)
        except ValueError as exc:
            self.error_var.set(str(exc))
            return
        self.error_var.set("")
        self._after_change()
