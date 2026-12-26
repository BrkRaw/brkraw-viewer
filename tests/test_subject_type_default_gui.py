"""The Type lists of Orientation and Convert start with brkraw's default (BRKRAW_VIEWER_SMOKE=1, a display)."""
from __future__ import annotations

from unittest.mock import MagicMock

from brkraw import api as brkapi

from brkraw_viewer.ui.main.orientation import OrientationSection
from brkraw_viewer.ui.tabs.convert.window import ConvertTab


def test_type_list_starts_with_brkraws_default(tk_roots):
    section = OrientationSection(tk_roots(), callbacks=MagicMock(name="callbacks"))
    assert brkapi.DEFAULT_SUBJECT_TYPE == "Quadruped"
    assert section._subject_type_combo.get() == "Quadruped"


def test_convert_type_list_starts_with_brkraws_default_and_passes_on_the_chosen_type(tk_roots):
    callbacks = MagicMock(name="callbacks")
    tab = ConvertTab(tk_roots(), callbacks)
    assert tab._subject_type_combo.get() == "Quadruped"

    tab._use_viewer_orientation_var.set(False)
    tab._on_use_viewer_orientation_toggle()
    tab._space_var.set("subject_ras")
    tab._on_convert()
    assert callbacks.on_convert_submit.call_args.kwargs["subject_type"] == "Quadruped"

    tab._subject_type_combo.current(tab._subject_type_combo.cget("values").index("Biped"))
    tab._on_convert()
    assert callbacks.on_convert_submit.call_args.kwargs["subject_type"] == "Biped"
