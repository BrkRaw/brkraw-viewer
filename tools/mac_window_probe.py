"""Which calls repeat without end while the viewer's window is built on a Mac? Each case runs in a process of its own."""
import os
import subprocess
import sys
import tempfile
import time

CODE = """
import collections, os, subprocess, sys, threading, tkinter as tk
hidden, repaired = sys.argv[1] == "hidden", sys.argv[2] == "repaired"
os.environ.setdefault("TCL_LIBRARY", os.path.join(sys.base_prefix, "lib", f"tcl{tk.TclVersion}"))
counts, last = collections.Counter(), collections.deque(maxlen=24)
call = tk.CallWrapper.__call__
def counted(self, *args):
    code = getattr(self.func, "__code__", None)
    name = f"{getattr(self.func, '__qualname__', self.func)}:{code.co_firstlineno if code else ''}"
    counts[name] += 1
    last.append(name + " " + " ".join(str(a) for a in args[-6:])[:110])
    return call(self, *args)
tk.CallWrapper.__call__ = counted
def report():
    print("STOPPED; calls from Tk, most frequent first:", flush=True)
    for name, n in counts.most_common(14):
        print(f"  {n:8d} {name}")
    print("last calls:")
    for line in list(last):
        print("  ", line)
    sys.stdout.flush()
    out = subprocess.run(["/usr/bin/sample", str(os.getpid()), "1", "-mayDie"], capture_output=True, text=True).stdout
    lines = [x for x in out.splitlines() if "libtk" in x or "libtcl" in x or "Tk" in x or "Tcl" in x]
    print("native calls:")
    for line in lines[:5]:
        print("  ", line.strip()[:150])
    sys.stdout.flush()
    os._exit(3)
timer = threading.Timer(15, report); timer.daemon = True; timer.start()
first = tk.Tk.__init__
def close(root):
    handler = root.tk.call("wm", "protocol", root._w, "WM_DELETE_WINDOW")
    if panels:
        print("at the end:", values(panels[0]), "calls", sum(n for k, n in counts.items() if "ViewerTopPanel" in k), flush=True)
    print("window reached its loop; size", root.winfo_width(), root.winfo_height(), flush=True)
    root.tk.eval(str(handler)) if handler else root.destroy()
def init(self, *args, **kwargs):
    first(self, *args, **kwargs)
    if hidden:
        self.withdraw()
    self.after(1500, lambda: close(self))
tk.Tk.__init__ = init
if hidden:
    for name in ("deiconify", "lift", "tkraise", "focus_force"):
        setattr(tk.Tk, name, lambda self, *a, **k: None)
from brkraw_viewer.ui.tabs.viewer import top_panel as tp
panels, seen = [], []
old = tp.ViewerTopPanel._align_sliders
def values(self):
    z, o, c, f = self._zoom_scale, self.layers_box.opacity_scale, self.control_frame, self.layer_style_frame
    return (f"mapped {z.winfo_ismapped()}{o.winfo_ismapped()} zoom {z.winfo_rootx()}+{z.winfo_width()} opacity {o.winfo_rootx()}+{o.winfo_width()} "
            f"control {c.winfo_rootx()}+{c.winfo_width()} (asks {c.winfo_reqwidth()}) layer {f.winfo_rootx()}+{f.winfo_width()} "
            f"entry {self._zoom_entry.winfo_width()} canvas {self._canvas.winfo_width()} inset {self._zoom_inset}")
def steady(self):
    z, o, c = self._zoom_scale, self.layers_box.opacity_scale, self.control_frame
    if not (z.winfo_ismapped() and o.winfo_ismapped()):
        return
    room = c.winfo_rootx() + c.winfo_width() - (o.winfo_rootx() + o.winfo_width())
    inset = max(0, room - tp.FRAME_PAD[0] - tp.COL_GAP - self._zoom_entry.winfo_reqwidth())
    if inset != self._zoom_inset:
        self._zoom_inset = inset
        self._zoom_box.grid_configure(padx=(0, inset))
def align(self):
    panels[:] = [self]
    before = values(self)
    (steady if repaired else old)(self)
    if len(seen) < 16:
        seen.append(before + f" -> {self._zoom_inset}")
        print("align", seen[-1], flush=True)
tp.ViewerTopPanel._align_sliders = align
sys.argv = ["brkraw", "viewer"]
from brkraw.cli import main
print("ended with", main(["viewer"]), flush=True)
"""
for env_dir, kind in (("env", "as-is"), ("env", "repaired")):
    for mode in ("hidden", "shown"):
        with tempfile.TemporaryDirectory() as config:
            env = dict(os.environ, BRKRAW_CONFIG_HOME=os.path.join(config, "brkraw"))
            start = time.time()
            try:
                done = subprocess.run([os.path.join(env_dir, "bin", "python"), "-I", "-c", CODE, mode, kind],
                                      stdin=subprocess.DEVNULL, env=env, stdout=subprocess.PIPE,
                                      stderr=subprocess.STDOUT, text=True, timeout=45)
                code, text = done.returncode, done.stdout
            except subprocess.TimeoutExpired as exc:
                code, text = "timeout", (exc.stdout or b"").decode(errors="replace")
        print(f"==== {kind} {mode}: exit {code}, {time.time() - start:.1f} s")
        print("\n".join(text.splitlines()[:110]), flush=True)
