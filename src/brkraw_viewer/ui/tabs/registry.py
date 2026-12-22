from .viewer import TITLE as VIEWER, build as build_viewer
from .params import TITLE as PARAMS, build as build_params
from .convert import TITLE as CONVERT, build as build_convert
from .config import TITLE as CONFIG, build as build_config
from .addons import TITLE as ADDONS, build as build_addons

def iter_tabs():
    return [
        (VIEWER, build_viewer),
        (PARAMS, build_params),
        (CONVERT, build_convert),
        (ADDONS, build_addons),
        (CONFIG, build_config),
    ]
