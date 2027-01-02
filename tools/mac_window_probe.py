"""Where does the viewer stop on a Mac when standard input is /dev/null? Each case runs in a process of its own."""
import os
import subprocess
import sys
import tempfile
import time

COMMON = """
import faulthandler, os, sys
faulthandler.dump_traceback_later(40, exit=True)
def pipe_input():
    r, w = os.pipe()
    os.dup2(r, 0); os.close(r); os.close(w)
def library():
    import tkinter as tk
    os.environ["TCL_LIBRARY"] = os.path.join(sys.base_prefix, "lib", f"tcl{tk.TclVersion}")
def bare():
    import tkinter as tk
    root = tk.Tk()
    print("patchlevel", root.tk.call("info", "patchlevel"), "console", repr(root.tk.call("info", "commands", "console")), flush=True)
    root.withdraw()
    root.after(1500, root.destroy)
    root.mainloop()
    print("mainloop ended", flush=True)
def viewer():
    import runpy
    import brkraw_viewer.app.services.updater as u
    path = u.__file__
    sys.argv = [path, "try-window"]
    runpy.run_path(path, run_name="__main__")
"""
CASES = {
    "bare window, nothing set": "bare()",
    "bare window, TCL_LIBRARY": "library(); bare()",
    "bare window, input is an empty pipe": "pipe_input(); bare()",
    "viewer as it is": "viewer()",
    "viewer, input is an empty pipe": "pipe_input(); viewer()",
}
for name, call in CASES.items():
    with tempfile.TemporaryDirectory() as config:
        env = dict(os.environ, BRKRAW_CONFIG_HOME=os.path.join(config, "brkraw"))
        start = time.time()
        try:
            done = subprocess.run([sys.executable, "-I", "-c", COMMON + call], stdin=subprocess.DEVNULL, env=env,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=70)
            code, text = done.returncode, done.stdout
        except subprocess.TimeoutExpired as exc:
            code, text = "timeout", (exc.stdout or b"").decode(errors="replace")
    print(f"==== {name}: exit {code}, {time.time() - start:.1f} s")
    print("\n".join(text.splitlines()[-45:]), flush=True)
