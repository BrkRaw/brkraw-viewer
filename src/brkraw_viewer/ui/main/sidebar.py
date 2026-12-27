from __future__ import annotations

import re
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk
from typing import Any, Callable, Mapping, Optional, Sequence

from .crosshair_card import CrosshairCard
from .deferred_open import DeferredOpen
from ..components.tooltip import CellTip
from .status_panel import StatusPanel

# Column key -> (heading, default width, anchor). The ID lives in the tree column (#0) so that recos can
# fold under their scan.
COLUMNS: dict[str, tuple[str, int, str]] = {
    "protocol": ("Protocol", 110, "w"),
    "method": ("Method", 80, "w"),
    "reco": ("Reco", 34, "w"),
    "frames": ("Frames", 56, "e"),
    "matrix": ("Matrix", 90, "w"),
    "tr": ("TR", 64, "e"),
    "time": ("Acq. time", 120, "w"),
}
DEFAULT_COLUMNS = ("protocol", "method")
TOGGLE_COLUMNS = ("reco", "frames", "matrix", "tr", "time")
ID_WIDTH = 52
NO_RECO_TIP = "No reconstructed data"


def _sid_of(iid: str) -> int:
    """Scan id of a scan row (``s2``) or of one of its placeholder rows (``s2p0``)."""
    return int(iid[1:].split("p")[0])


def _scan_iid(sid: int) -> str:
    return f"s{int(sid)}"


def keep_list_height(panel: tk.Misc) -> None:
    """The list (row 0) never gets lower than its heading and a few rows, however many cards stand below."""
    line = tkfont.Font(root=panel, name="TkDefaultFont", exists=True).metrics("linespace")
    panel.rowconfigure(0, minsize=6 * int(line))


LIST_ROWS = 5  # rows of the list that stay visible above the cards
CARD_GAP = 6  # px above each card


def fit_crosshair_card(panel: Any, box: tk.Misc, tree: ttk.Treeview) -> None:
    """The panel's Crosshair card takes only the height that leaves the list ``LIST_ROWS`` rows and the
    Image card below it whole. ``box`` holds ``tree`` and what stands above and below it."""
    card, status = panel.crosshair_card, panel.status_panel
    font = tkfont.Font(root=panel, name="TkDefaultFont", exists=True)

    def room() -> Optional[int]:
        height = int(panel.winfo_height())
        if height <= 1:  # not laid out yet
            return None
        row = int(float(str(ttk.Style(panel).lookup("Treeview", "rowheight") or 20)))
        listed = (box.winfo_reqheight() - tree.winfo_reqheight()  # scroll bar, button
                  + tree.winfo_reqheight() - (int(tree.cget("height")) - LIST_ROWS) * row)
        # a large font does not make the rows of the list higher: the 6 lines never ask for more than the rows
        lowest = min(6 * int(font.metrics("linespace")), listed)
        if int(panel.rowconfigure(0)["minsize"]) != lowest:
            panel.rowconfigure(0, minsize=lowest)
        below = int(status.canvas.cget("height")) + 2  # its frame
        gaps = 2 * CARD_GAP
        return height - listed - below - gaps

    card.room = room
    for widget in (panel, box, status.canvas):
        widget.bind("<Configure>", lambda _e: card.refit(), add="+")
    for widget in box.winfo_children():
        if widget is not tree:  # a scroll bar or button that comes or goes takes room from the list
            for event in ("<Map>", "<Unmap>"):
                widget.bind(event, lambda _e: card.refit(), add="+")


class Sidebar(ttk.Frame):
    """Scan tree (recos as child rows) with optional columns, and the Status panel below it."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        on_select_scan: Callable[[int], None],
        on_select_reco: Callable[[int], None],
        get_prefs: Optional[Callable[[], Mapping[str, Any]]] = None,
        on_prefs_change: Optional[Callable[[dict], None]] = None,
        on_use_underlay: Optional[Callable[[int, int], None]] = None,
        on_full_load: Optional[Callable[[int, int], None]] = None,
        on_select_layer: Optional[Callable[[str], None]] = None,
    ) -> None:
        super().__init__(master, padding=(0, 0, 8, 0))
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)

        self._on_select_scan = on_select_scan
        self._on_select_reco = on_select_reco
        self._on_prefs_change = on_prefs_change
        self._on_use_underlay = on_use_underlay
        self._on_full_load = on_full_load
        self._scan_ids: list[int] = []
        self._disabled: set[int] = set()
        self._recos: dict[int, list[tuple[int, str]]] = {}
        self._method_full: dict[str, str] = {}
        self._current_scan: Optional[int] = None
        self._current_reco: Optional[int] = None
        self._block: Optional[tk.Frame] = None
        self._block_sid: Optional[int] = None
        self._yfirst = "0.0"
        self._block_tree: Optional[ttk.Treeview] = None
        self._known_sel: tuple[str, ...] = ()
        prefs: Mapping[str, Any] = {}
        if callable(get_prefs):
            try:
                prefs = dict(get_prefs() or {})
            except Exception:
                prefs = {}
        cols = [c for c in prefs.get("columns", []) if c in TOGGLE_COLUMNS] if isinstance(prefs.get("columns"), list) else []
        if prefs.get("reco") is not False:  # the Reco column is on by default
            cols.append("reco")
        self._shown_optional: list[str] = [c for c in TOGGLE_COLUMNS if c in cols]
        widths = prefs.get("widths", {})
        self._widths: dict[str, int] = {}
        if isinstance(widths, dict):
            for k, v in widths.items():
                if (k in COLUMNS or k == "id") and isinstance(v, (int, float)) and int(v) > 10:
                    self._widths[str(k)] = int(v)

        box = ttk.Frame(self)
        box.grid(row=0, column=0, sticky="nsew")
        box.columnconfigure(0, weight=1)
        box.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(
            box, columns=tuple(COLUMNS), show="tree headings", selectmode="browse", height=10
        )
        self.tree.grid(row=0, column=0, sticky="nsew")
        self._sb_y = ttk.Scrollbar(box, orient="vertical", command=self.tree.yview)
        self._sb_y.grid(row=0, column=1, sticky="ns")
        self._sb_x = ttk.Scrollbar(box, orient="horizontal", command=self.tree.xview)
        self._sb_x.grid(row=1, column=0, sticky="ew")
        self.tree.configure(
            yscrollcommand=self._yscroll, xscrollcommand=self._auto(self._sb_x)
        )
        self.tree.heading("#0", text="ID", anchor="e")
        self.tree.column("#0", width=self._widths.get("id", ID_WIDTH), minwidth=36, anchor="e", stretch=False)
        for key, (title, width, anchor) in COLUMNS.items():
            self.tree.heading(key, text=title, anchor=anchor)
            self.tree.column(key, width=self._widths.get(key, width), minwidth=30, anchor=anchor, stretch=False)
        self._proto_base = int(self._widths.get("protocol", COLUMNS["protocol"][1]))  # the saved width, never the filled one
        self.tree.column("protocol", minwidth=self._proto_base, stretch=True)  # native fill: the free width goes here
        self._press_width = int(self.tree.column("protocol", "width"))
        self._sep_press = False
        self._sep_protocol = False
        self._apply_columns()
        self._border = self._measure_border()

        self._opener = DeferredOpen(self.tree)
        self.tree.bind("<<TreeviewSelect>>", self._handle_select)
        self.tree.bind("<Button-3>", self._on_right_click)
        self.tree.bind("<ButtonPress-1>", self._on_press, add="+")
        self.tree.bind("<ButtonRelease-1>", self._on_release, add="+")
        self.tree.bind("<<TreeviewOpen>>", self._on_tree_open, add="+")
        self.tree.bind("<<TreeviewClose>>", self.hide_reco_block, add="+")
        self.tree.bind("<Escape>", self._escape_block, add="+")
        self.winfo_toplevel().bind("<Escape>", self._escape_block, add="+")
        self.tree.bind("<Configure>", self._place_block, add="+")
        self._col_vars: dict[str, tk.BooleanVar] = {}
        self._menu = tk.Menu(self, tearoff=False)
        for key in TOGGLE_COLUMNS:
            var = tk.BooleanVar(master=self, value=key in self._shown_optional)
            self._col_vars[key] = var
            self._menu.add_checkbutton(
                label=COLUMNS[key][0], variable=var, command=lambda k=key: self.set_column_shown(k, self._col_vars[k].get())
            )
        self._row_menu = tk.Menu(self, tearoff=False)
        self._row_menu.add_command(label="Use as underlay", command=self._use_underlay)
        self._row_menu.add_command(label="Full load", command=self._full_load)
        self._row_target: tuple[Optional[int], Optional[int]] = (None, None)
        self.tree.tag_configure("disabled", foreground="#9a9a9a")
        self._tip = CellTip(self.tree, self.tooltip_at)

        self.crosshair_card = CrosshairCard(self, on_select=on_select_layer)
        self.crosshair_card.grid(row=1, column=0, sticky="ew", pady=(CARD_GAP, 0))
        self.status_panel = StatusPanel(self)
        self.status_panel.grid(row=2, column=0, sticky="ew", pady=(CARD_GAP, 0))
        keep_list_height(self)
        fit_crosshair_card(self, box, self.tree)

    # -- helpers
    @staticmethod
    def _auto(sb: ttk.Scrollbar) -> Callable[[str, str], None]:
        def _handler(first: str, last: str) -> None:
            try:
                sb.set(first, last)
                if float(first) <= 0.0 and float(last) >= 1.0:
                    sb.grid_remove()
                else:
                    sb.grid()
            except Exception:
                pass
        return _handler

    def _yscroll(self, first: str, last: str) -> None:
        self._auto(self._sb_y)(first, last)
        if first != self._yfirst:  # a real scroll, not a repeated report
            self._yfirst = first
        self._place_block()

    def _apply_columns(self) -> None:
        self.hide_reco_block()
        self.tree.configure(displaycolumns=list(DEFAULT_COLUMNS) + list(self._shown_optional))

    def _column_sum(self) -> int:
        total = int(self.tree.column("#0", "width"))
        for key in self.shown_columns():
            total += int(self.tree.column(key, "width"))
        return total

    def _measure_border(self) -> int:
        try:
            return max(0, int(self.tree.winfo_reqwidth()) - self._column_sum())
        except Exception:
            return 0

    def _refill_protocol(self) -> None:
        """After a column change set Protocol so the shown columns fill the inner width (once, no update)."""
        try:
            if not self.tree.winfo_ismapped():
                return
            inner = int(self.tree.winfo_width()) - self._border
            others = self._column_sum() - int(self.tree.column("protocol", "width"))
            self.tree.column("protocol", width=max(self._proto_base, inner - others))
        except Exception:
            pass

    def _on_press(self, event: Any) -> None:
        """A heading separator is pressed: free the Protocol minwidth so the drag can shrink it."""
        self._sep_press = False
        self._sep_protocol = False
        if self.tree.identify_region(event.x, event.y) == "separator":
            self._sep_press = True
            # only the Protocol column's own right separator may change the base width
            self._sep_protocol = self.tree.identify_column(event.x) == self._display_column_id("protocol")
            self._press_width = int(self.tree.column("protocol", "width"))
            self.tree.column("protocol", minwidth=30)

    def shown_columns(self) -> list[str]:
        """Column keys now displayed after the ID column."""
        return list(DEFAULT_COLUMNS) + list(self._shown_optional)

    def set_column_shown(self, key: str, shown: bool) -> None:
        if key not in TOGGLE_COLUMNS:
            return
        if shown and key not in self._shown_optional:
            self._shown_optional.append(key)
        elif not shown and key in self._shown_optional:
            self._shown_optional.remove(key)
        self._shown_optional = [c for c in TOGGLE_COLUMNS if c in self._shown_optional]
        if key in self._col_vars:
            self._col_vars[key].set(key in self._shown_optional)
        self._apply_columns()
        self._refill_protocol()
        self._save_prefs()

    def column_widths(self) -> dict[str, int]:
        out = {"id": int(self.tree.column("#0", "width"))}
        for key in COLUMNS:
            out[key] = int(self.tree.column(key, "width"))
        out["protocol"] = int(self._proto_base)  # the base width, not the filled one
        return out

    def prefs(self) -> dict:
        return {
            "columns": [c for c in self._shown_optional if c != "reco"],
            "reco": "reco" in self._shown_optional,
            "widths": self.column_widths(),
        }

    def _save_prefs(self) -> None:
        if callable(self._on_prefs_change):
            try:
                self._on_prefs_change(self.prefs())
            except Exception:
                pass

    def row_ids(self, iid: str) -> tuple[Optional[int], Optional[int]]:
        """(scan id, reco id) of a tree row; a scan row gives its first reco."""
        if re.fullmatch(r"s\d+r\d+", str(iid)):
            return self.block_row_ids(iid)
        if not iid or not self.tree.exists(iid):
            return (None, None)
        sid = _sid_of(iid)
        if sid in self._disabled:
            return (None, None)
        recos = self._recos.get(sid, [])
        return (sid, recos[0][0] if recos else 1)

    def block_row_ids(self, iid: str) -> tuple[Optional[int], Optional[int]]:
        """(scan id, reco id) of a reco block row (iid ``s<scan>r<reco>``)."""
        m = re.fullmatch(r"s(\d+)r(\d+)", str(iid))
        return (int(m.group(1)), int(m.group(2))) if m else (None, None)

    def _use_underlay(self) -> None:
        sid, rid = self._row_target
        self._opener.flush()
        if sid is not None and callable(self._on_use_underlay):
            self._on_use_underlay(int(sid), int(rid if rid is not None else 1))

    def _full_load(self) -> None:
        sid, rid = self._row_target
        self._opener.flush()
        if sid is not None and callable(self._on_full_load):
            self._on_full_load(int(sid), int(rid if rid is not None else 1))

    def _on_right_click(self, event: Any) -> Optional[str]:
        region = self.tree.identify_region(event.x, event.y)
        if region in ("tree", "cell"):
            iid = self.tree.identify_row(event.y)
            if not iid:
                return None
            self._row_target = self.row_ids(iid)
            if self._row_target[0] is None:
                return "break"
            try:
                self._row_menu.entryconfigure(0, state="normal" if callable(self._on_use_underlay) else "disabled")
                self._row_menu.entryconfigure(1, state="normal" if callable(self._on_full_load) else "disabled")
                self._row_menu.tk_popup(event.x_root, event.y_root)
            finally:
                self._row_menu.grab_release()
            return "break"
        if region != "heading":
            return None
        try:
            self._menu.tk_popup(event.x_root, event.y_root)
        finally:
            self._menu.grab_release()
        return "break"

    def _on_release(self, event: Any) -> None:
        region = self.tree.identify_region(event.x, event.y)
        if self._sep_press:  # finish the press on any release, wherever the pointer is
            self._sep_press = False
            width = int(self.tree.column("protocol", "width"))
            if self._sep_protocol and width != self._press_width:
                self._proto_base = width  # the user's width is the base
            self._sep_protocol = False
            self.tree.column("protocol", minwidth=self._proto_base)
            self._save_prefs()
        elif region in ("tree", "cell") and self._block is None and not self._opener.pending:
            iid = self.tree.identify_row(event.y)
            if iid and _sid_of(iid) not in self._disabled and tuple(self.tree.selection()) == (iid,):
                self.show_reco_block(_sid_of(iid))  # a click on the selected scan reopens the block

    def tooltip_at(self, x: int, y: int) -> str:
        """Full method name when (x, y) is over a Method cell, else an empty string."""
        iid = self.tree.identify_row(y)
        if not iid:
            return ""
        if iid in self._disabled_iids():
            return NO_RECO_TIP
        if self.tree.identify_column(x) != self._display_column_id("method"):
            return ""
        return self._method_full.get(iid, "")

    def _disabled_iids(self) -> set[str]:
        return {_scan_iid(s) for s in self._disabled}

    def is_disabled(self, scan_id: int) -> bool:
        """True for a scan row without reconstructed data (gray, not selectable)."""
        return int(scan_id) in self._disabled

    def _display_column_id(self, key: str) -> str:
        cols = self.shown_columns()
        return f"#{cols.index(key) + 1}" if key in cols else ""

    # -- content
    def set_scan_list(self, scans: Sequence[Any]) -> None:
        """Replace the tree. Items: ``int``, ``(id, label)`` or a row mapping.

        A mapping has ``id`` and optional ``protocol``, ``method``, ``method_full``, ``frames``, ``matrix``,
        ``tr``, ``time`` and ``recos`` (a list of ``(reco id, type)``). ``disabled: True`` makes a gray row that
        cannot be selected (a scan without reconstructed data).
        """
        self.tree.delete(*self.tree.get_children(""))
        self._scan_ids = []
        self._disabled = set()
        self._recos = {}
        self._method_full = {}
        self._current_scan = None
        self._current_reco = None
        self.hide_reco_block()
        self.cancel_pending_open()
        self._known_sel = ()
        for item in scans:
            if isinstance(item, Mapping):
                row = dict(item)
            elif isinstance(item, tuple):
                row = {"id": int(item[0]), "protocol": str(item[1])}
            else:
                row = {"id": int(item), "protocol": ""}
            sid = int(row["id"])
            iid = _scan_iid(sid)
            if row.get("disabled"):
                self._disabled.add(sid)
                self.tree.insert(
                    "", "end", iid=iid, text=str(sid), open=False, tags=("disabled",),
                    values=(str(row.get("protocol", "-")), "", "", "", "", "", ""),
                )
                continue
            self._scan_ids.append(sid)
            method = str(row.get("method", ""))
            self.tree.insert(
                "", "end", iid=iid, text=str(sid), open=False,
                values=(
                    str(row.get("protocol", "")), method, "", str(row.get("frames", "-")),
                    str(row.get("matrix", "-")), str(row.get("tr", "-")), str(row.get("time", "-")),
                ),
            )
            self._method_full[iid] = str(row.get("method_full", method))
            recos = [(int(r), str(t)) for r, t in row.get("recos", [])]
            if recos:
                self._set_recos(sid, recos)

    def _set_recos(self, sid: int, recos: Sequence[tuple[int, str]]) -> None:
        iid = _scan_iid(sid)
        if not self.tree.exists(iid):
            return
        self._recos[sid] = list(recos)
        self.tree.set(iid, "reco", ", ".join(str(r) for r, _t in recos))
        self.tree.delete(*self.tree.get_children(iid))
        if len(recos) > 1:  # empty placeholder rows: Tk draws the arrow and the open gap fits the block
            for k in range(len(recos)):
                self.tree.insert(iid, "end", iid=f"{iid}p{k}", text="", values=("",) * len(COLUMNS))

    def set_reco_list(self, recos: Sequence[Any]) -> None:
        """Set the recos of the selected scan when the tree does not already hold them."""
        sid = self._current_scan
        if sid is None:
            return
        norm = [(int(r[0]), str(r[1])) if isinstance(r, tuple) else (int(r), str(r)) for r in recos]
        if not norm or self._recos.get(sid) == norm:
            return
        self._set_recos(sid, norm)

    def reco_ids(self, scan_id: int) -> list[int]:
        return [r for r, _t in self._recos.get(int(scan_id), [])]

    def select_scan_id(self, scan_id: int) -> None:
        sid = int(scan_id)
        if sid not in self._scan_ids:
            return
        iid = _scan_iid(sid)
        self.hide_reco_block()
        self.cancel_pending_open()  # the caller opens this scan itself
        self._current_scan = sid
        self._current_reco = None
        self._known_sel = (iid,)
        self.tree.selection_set(iid)
        self.tree.see(iid)

    def clear_selection(self) -> None:
        """No scan row is selected (another image is shown): a click on any scan opens it."""
        self.hide_reco_block()
        self.cancel_pending_open()
        self._current_scan = self._current_reco = None
        self._known_sel = ()
        self.tree.selection_remove(*self.tree.selection())

    def select_reco_id(self, reco_id: int) -> None:
        """Remember the open reco of the current scan (the scan row stays selected)."""
        sid = self._current_scan
        if sid is None or int(reco_id) not in self.reco_ids(sid):
            return
        if self._opener.tag == "reco":
            self.cancel_pending_open()
        self._current_reco = int(reco_id)

    def selected_ids(self) -> tuple[Optional[int], Optional[int]]:
        """(scan id, reco id) of the selected scan row: the open reco, else the first."""
        sel = self.tree.selection()
        if not sel:
            return (None, None)
        sid = _sid_of(sel[0])
        ids = self.reco_ids(sid)
        if sid == self._current_scan and self._current_reco in ids:
            return (sid, self._current_reco)
        return (sid, ids[0] if ids else None)

    def _handle_select(self, _evt: object) -> None:
        sel = tuple(self.tree.selection())
        if not sel or sel == self._known_sel:
            return
        if "p" in sel[0]:  # a placeholder row is not selectable
            self.tree.selection_set(_scan_iid(_sid_of(sel[0])))
            return
        if _sid_of(sel[0]) in self._disabled:  # no reconstructed data: not selectable
            if self._known_sel:
                self.tree.selection_set(self._known_sel)
            else:
                self.tree.selection_remove(*sel)
            return
        self._known_sel = sel
        self.hide_reco_block()
        sid = _sid_of(sel[0])
        self._current_scan = sid
        self._current_reco = None
        self.tree.focus(sel[0])
        self._opener.request(lambda: self._open_scan(sid), "scan")

    def _open_scan(self, sid: int) -> None:
        self._on_select_scan(sid)  # the controller then selects the first reco
        if self._current_scan == sid and not self._opener.pending:
            self.show_reco_block(sid)

    def cancel_pending_open(self) -> None:
        """Drop a scan or reco open that has not started."""
        self._opener.cancel()

    # -- temporary reco block (scans with 2+ recos)
    def _on_tree_open(self, _event: object = None) -> None:
        iid = self.tree.focus()
        if iid and "p" not in iid and self.tree.exists(iid):
            self.show_reco_block(_sid_of(iid))

    def reco_block_visible(self) -> bool:
        return self._block is not None

    def show_reco_block(self, sid: int) -> None:
        """Show the (Reco, Type) block under the scan row, in place of spacer rows that push the rows below down."""
        self.hide_reco_block()
        recos = self._recos.get(int(sid), [])
        iid = _scan_iid(sid)
        if len(recos) < 2 or not self.tree.exists(iid):
            return
        n = len(recos)
        self.tree.see(iid)
        self.tree.update_idletasks()
        if not self.tree.bbox(iid):
            return
        if not self.tree.exists(f"{iid}p{n}"):  # n permanent placeholders plus one: n recos and the heading
            self.tree.insert(iid, "end", iid=f"{iid}p{n}", text="", values=("",) * len(COLUMNS))
        self.tree.item(iid, open=True)
        self._block_sid = int(sid)
        style = ttk.Style(self)
        try:
            style.layout("RecoBlock.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
            style.configure("RecoBlock.Treeview", borderwidth=0, relief="flat")
        except tk.TclError:
            pass
        bg = style.lookup("Treeview", "fieldbackground") or style.lookup("Treeview", "background") or "white"
        frame = tk.Frame(self.tree.master, borderwidth=0, highlightthickness=0, background=bg)
        bt = ttk.Treeview(
            frame, columns=("reco", "type"), show="headings", selectmode="browse", height=n, style="RecoBlock.Treeview"
        )
        bt.heading("reco", text="Reco", anchor="e")
        bt.heading("type", text="Type", anchor="w")
        bt.column("reco", width=int(self.tree.column("#0", "width")), anchor="e", stretch=False)
        bt.column("type", width=80, anchor="w", stretch=True)
        for rid, rtype in recos:
            bt.insert("", "end", iid=f"s{int(sid)}r{int(rid)}", values=(rid, rtype))
        bt.pack(fill="both", expand=True)
        bt.bind("<ButtonRelease-1>", self._on_block_click)
        bt.bind("<Escape>", self._escape_block)
        bt.bind("<Button-3>", self._on_block_right_click)
        self._block, self._block_tree = frame, bt
        self._place_block()

    def _place_block(self, _event: object = None) -> None:
        """Put the block over the spacer rows (full tree width); hide it while they are scrolled out of view."""
        frame, sid = self._block, self._block_sid
        if frame is None or sid is None:
            return
        recos = self._recos.get(sid, [])
        iid = _scan_iid(sid)
        n = len(recos)
        try:
            first = self.tree.bbox(f"{iid}p0")
            last = self.tree.bbox(f"{iid}p{n}")
            if not first or not last:
                frame.place_forget()
                return
            h = int(first[3])
            frame.place(x=0, y=int(first[1]), width=int(self.tree.winfo_width()), height=(n + 1) * h)
            frame.lift()
        except tk.TclError:
            pass

    def _escape_block(self, _event: object = None) -> Optional[str]:
        """Esc closes the open block and then means nothing more (a drawing tool stays on)."""
        if self._block is None:
            return None
        self.hide_reco_block()
        return "break"

    def hide_reco_block(self, _event: object = None) -> None:
        frame = self._block
        self._block = self._block_tree = None
        bsid, self._block_sid = self._block_sid, None
        if bsid is not None and self.tree.exists(_scan_iid(bsid)):
            self.tree.item(_scan_iid(bsid), open=False)
            extra = f"{_scan_iid(bsid)}p{len(self._recos.get(bsid, []))}"
            if self.tree.exists(extra):
                self.tree.delete(extra)
        if frame is not None:
            try:
                frame.destroy()
            except tk.TclError:
                pass

    def _on_block_click(self, event: Any) -> None:
        bt = self._block_tree
        if bt is None or self._current_scan is None:
            return
        row = bt.identify_row(event.y)
        rid = self.block_row_ids(row)[1]
        if rid is None:
            return
        if self._opener.tag == "scan":  # the scan of this reco is opened first
            self._opener.flush()
            bt = self._block_tree
            if bt is None or not bt.exists(row):
                return
        bt.selection_set(row)
        bt.focus(row)
        self._opener.request(lambda: self._open_reco(int(rid)), "reco")

    def _open_reco(self, rid: int) -> None:
        self.hide_reco_block()
        self._current_reco = rid
        self._on_select_reco(rid)

    def _on_block_right_click(self, event: Any) -> Optional[str]:
        bt = self._block_tree
        if bt is None:
            return None
        row = bt.identify_row(event.y)
        if not row:
            return None
        self._row_target = self.block_row_ids(row)
        try:
            self._row_menu.entryconfigure(0, state="normal" if callable(self._on_use_underlay) else "disabled")
            self._row_menu.entryconfigure(1, state="normal" if callable(self._on_full_load) else "disabled")
            self._row_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self._row_menu.grab_release()
        return "break"

    def set_status_rows(self, rows: Sequence[Any]) -> None:
        self.status_panel.set_rows(rows)
        self.crosshair_card.refit()
