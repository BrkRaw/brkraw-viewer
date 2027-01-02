"""Headless checks that the layers, planes and 3D scene use the same image."""
from __future__ import annotations

import numpy as np
import pytest

from brkraw_viewer.core import colormaps, render3d
from test_core_layers_in_viewer import ctrl, load  # noqa: F401
from test_random_colors import _map
from test_saved_colormaps import home  # noqa: F401


@pytest.fixture
def series(ctrl):
    ctrl._viewer_frames = 2
    load(ctrl, np.zeros((6, 5, 4, 2), dtype=np.float32), np.eye(4))
    return ctrl


def _labels(ctrl):
    data = np.ones(ctrl._viewer_volume.shape, dtype=np.uint8)
    data[0, ..., 1] = 2
    return ctrl._add_array_layer(data, ctrl._layers.base.affine, name="labels", kind="label")


def _frame(ctrl, index):
    ctrl.state.viewer.frame_index = index
    ctrl._render_viewer_views()


def test_mask_and_popup_follow_linked_and_fixed_frames(series):
    lid = _labels(series)
    for policy, fixed, base, expected in (
        ("linked", 0, 0, [1]), ("linked", 0, 1, [1, 2]), ("linked", 0, 0, [1]),
        ("fixed", 1, 0, [1, 2]), ("fixed", 0, 1, [1]), ("fixed", 1, 1, [1, 2]),
    ):
        series._layers.update(lid, frame_policy=policy, fixed_frame=fixed)
        _frame(series, base)
        mode = "Surfaces" if len(expected) > 1 else "Surface"
        assert series.viewer_3d_choices(lid) == (render3d.OFF, mode)
        assert [v for v, _ in series.viewer_3d_label_choices(lid)] == expected
        series.on_viewer_layer_3d(lid, mode=mode)
        drawn, = series.viewer_3d_scene().layers
        assert set(np.unique(drawn.volume)) == set(expected)


@pytest.mark.usefixtures("home")
def test_saved_map_uses_the_same_frame_for_plane_table_and_popup(series, monkeypatch):
    series.on_viewer_save_colormap("atlas", _map())
    data = np.full(series._viewer_volume.shape, 7, dtype=np.int16)
    data[..., 1] = 40
    reads = []
    original = colormaps.present_labels

    def count(frame):
        reads.append(frame.shape)
        return original(frame)

    monkeypatch.setattr(colormaps, "present_labels", count)
    lid = series._add_array_layer(data, series._layers.base.affine, name="map")
    series.on_viewer_style_change(lid, cmap="atlas")
    series.on_viewer_layer_3d(lid, mode="Surfaces")
    for policy, fixed, base, value in (
        ("linked", 0, 1, 40), ("linked", 0, 0, 7), ("fixed", 1, 0, 40), ("fixed", 0, 1, 7),
    ):
        series._layers.update(lid, frame_policy=policy, fixed_frame=fixed)
        _frame(series, base)
        rgb, _ = series._view.calls[-1][1]["layers"]["xy"][0]
        assert [v for v, _ in series.viewer_3d_label_choices(lid)] == [value]
        drawn, = series.viewer_3d_scene().layers
        np.testing.assert_array_equal(drawn.label_colors[value], rgb[0, 0].astype(np.uint8))
        np.testing.assert_array_equal(drawn.label_colors[value], colormaps.label_list("atlas")[0])
        before = len(reads)
        series.viewer_3d_key()
        series.viewer_3d_label_choices(lid)
        assert len(reads) == before
    assert reads and all(shape == data.shape[:3] for shape in reads)


def test_explicit_subset_survives_erasure_and_undo(series):
    data = np.ones(series._viewer_volume.shape[:3], dtype=np.uint8)
    data[0, 0, 0] = 2
    lid = series._add_array_layer(data, series._layers.base.affine, name="atlas", kind="label", editable=True)
    series.select_layer(lid)
    series.on_viewer_layer_3d(lid, mode="Surfaces", labels=[2])
    assert series.remove_label_index(lid, 2, confirm=True)
    assert "Surfaces" in series.viewer_3d_choices(lid)
    drawn, = series.viewer_3d_scene().layers
    assert drawn.mode == "atlas" and list(drawn.labels) == [2]
    assert not np.isin(drawn.volume, drawn.labels).any()
    assert series.on_viewer_paint_undo()
    restored, = series.viewer_3d_scene().layers
    assert list(restored.labels) == [2]
    assert np.count_nonzero(np.isin(restored.volume, restored.labels)) == 1


def test_reusing_an_id_starts_with_fresh_options(series):
    lid = _labels(series)
    _frame(series, 1)
    series.on_viewer_layer_3d(lid, mode="Surfaces", labels=[2])
    series.__dict__.setdefault("_cmap_chosen", set()).add(lid)
    series._color_undo_layer = series._labels_last_id = lid
    assert series._remove_layer(lid)
    new = series._add_array_layer(np.ones(series._viewer_volume.shape[:3], dtype=np.uint8),
                                  series._layers.base.affine, name="new", kind="label", layer_id=lid)
    assert new == lid
    assert series.viewer_layer_3d(new)["mode"] == render3d.OFF
    assert series.viewer_layer_3d(new)["labels"] is None
    assert new not in series.__dict__.get("_cmap_chosen", set())
    assert series._color_undo_layer is None and series._labels_last_id is None


@pytest.mark.usefixtures("home")
def test_base_map_follows_the_held_group_and_extra_slider(series):
    series.on_viewer_save_colormap("atlas", _map())
    data = np.zeros(series._viewer_volume.shape + (2,), dtype=np.int16)
    data[..., 0, 0], data[..., 0, 1] = 3, 8
    series._viewer_volume = data
    series._viewer_shape = data.shape
    series._fg = {"shape": (2, 2), "names": ("echo", "cycle"), "order": "F"}
    series.state.viewer.flatten_frame_groups = False
    series.state.viewer.style.cmap = "atlas"
    for extra, label in ((1, 8), (0, 3)):
        series.state.viewer.extra_indices = [extra]
        _frame(series, 0)
        assert [v for v, _ in series.viewer_3d_label_choices("base")] == [label]
        assert np.all(series._shown_frame(data)["data"] == label)


def test_paint_source_and_rendered_overlay_share_the_unlinked_fallback(series):
    # A linked layer whose length differs uses its fixed frame until the base matches.
    data = np.zeros(series._viewer_volume.shape[:3] + (3,), dtype=np.float32)
    data[..., 1], data[..., 2] = 10, 20
    lid = series._add_array_layer(data, series._layers.base.affine, name="source", fixed_frame=2)
    _frame(series, 1)
    source, _ = series._source_volume(lid)
    assert np.all(source == 20)
    assert series._layers.frame_for(lid, 1) == 2
