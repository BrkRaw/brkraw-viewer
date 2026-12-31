from __future__ import annotations

import tkinter as tk
from tkinter import ttk, filedialog
from typing import Any, Optional

from brkraw_viewer.app.services.log_hub import LogHub
from brkraw_viewer.ui.assets import apply_window_icon


class WorkerLogWindow(tk.Toplevel):
    """The viewer Log window: worker records and extension lines in one stream."""

    def __init__(self, parent: tk.Misc, log_queue: Any = None, hub: Optional[LogHub] = None) -> None:
        super().__init__(parent)
        apply_window_icon(self)
        self.title("Log")
        self.geometry("700x420")
        self.log_queue = log_queue
        self.hub = hub if hub is not None else LogHub()
        self._seen = 0

        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)

        frame = ttk.Frame(self, padding=10)
        frame.grid(row=0, column=0, sticky="nsew")
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)

        self.text = tk.Text(frame, wrap="word", state="disabled")
        self.text.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(frame, orient="vertical", command=self.text.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.text.configure(yscrollcommand=scroll.set)

        actions = ttk.Frame(frame)
        actions.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        actions.columnconfigure(0, weight=1)

        ttk.Button(actions, text="Clear", command=self._clear).grid(row=0, column=0, sticky="w")
        ttk.Button(actions, text="Save", command=self._save).grid(row=0, column=1, sticky="e")

        self._polling = True
        self.bind("<Destroy>", self._on_destroy, add="+")
        self.refresh()
        self._poll_logs()

    def _on_destroy(self, event: Any) -> None:
        if event.widget is self:
            self._polling = False

    def refresh(self) -> None:
        """Pull worker records and new hub lines into the text (Tk thread)."""
        self.hub.drain_worker_queue(self.log_queue)
        lines, newest = self.hub.since(self._seen)
        self._seen = newest
        if lines:
            self.append_text("".join(line + "\n" for line in lines))

    def _poll_logs(self) -> None:
        if not self._polling:
            return
        try:
            self.refresh()
        except tk.TclError:
            return
        self.after(100, self._poll_logs)

    def append_text(self, text: str) -> None:
        self.text.configure(state="normal")
        self.text.insert("end", text)
        self.text.see("end")
        self.text.configure(state="disabled")

    def _clear(self) -> None:
        self.refresh()
        self.hub.clear()
        self.text.configure(state="normal")
        self.text.delete("1.0", tk.END)
        self.text.configure(state="disabled")

    def _save(self) -> None:
        path = filedialog.asksaveasfilename(
            title="Save log",
            defaultextension=".txt",
            filetypes=(("Text", "*.txt"), ("All files", "*.*")),
        )
        if not path:
            return
        self.refresh()
        content = "".join(line + "\n" for line in self.hub.lines())
        try:
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(content)
        except Exception:
            return
