from .window import PluginsTab

TITLE = PluginsTab.TITLE


def build(parent, callbacks):
    return PluginsTab(parent, callbacks).frame
