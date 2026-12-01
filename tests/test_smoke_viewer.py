from brkraw_viewer.app.controller import ViewerController
from brkraw_viewer.ui.main import MainWindow


def test_viewer_app_init_smoke(tk_roots) -> None:
    root = tk_roots()
    controller = ViewerController()
    MainWindow(root, controller)
    root.update_idletasks()
    tk_roots.destroy(root)
