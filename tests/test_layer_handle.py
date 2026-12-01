"""Headless tests for core/layer_handle.py: the handle, copy=False, get_overlay_array and the space check."""

from __future__ import annotations

import re
import tracemalloc

import numpy as np
import pytest

from brkraw_viewer.core.layer_handle import LayerHandle, LayerInfo
from brkraw_viewer.core.layers import Layer, LayerError, LayerStack


def make(with_base=True):
    stack, data, calls = LayerStack(), {}, []
    if with_base:
        stack.add(Layer(id="base", name="base", kind="image", source="scan", space="scanner",
                        shape=(4, 5, 6), affine=np.eye(4), dtype="int16"))
        data["base"] = np.zeros((4, 5, 6), dtype=np.int16)
    return stack, data, calls, LayerHandle(stack, data, on_change=lambda: calls.append(1))


def raises(exc, field, fn, *a, **k):
    with pytest.raises(exc) as e:
        fn(*a, **k)
    assert re.match(rf"^{field}: got .*expected", str(e.value)), str(e.value)


def test_list_order_and_copy():
    stack, data, calls, h = make()
    assert make(False)[3].list_layers() == []
    h.add_overlay(np.ones((4, 5, 6)), np.eye(4), name="a")
    h.add_overlay(np.ones((4, 5, 6, 2)), np.eye(4), name="b")
    infos = h.list_layers()
    assert [i.id for i in infos] == stack.ids() and infos[0].id == "base"
    assert isinstance(infos[1], LayerInfo) and infos[2].frames == 2 and infos[1].source == "array"
    infos[1].affine[0, 0] = 9
    assert stack.get(infos[1].id).affine[0, 0] == 1


def test_add_remove_round_trip():
    stack, data, calls, h = make()
    lid = h.add_overlay(np.ones((4, 5, 6)), np.eye(4), name="a", cmap="hot", alpha=0.5)
    assert lid in stack.ids() and lid in data and stack.get(lid).cmap == "hot"
    h.remove_overlay(lid)
    assert lid not in stack.ids() and lid not in data and len(calls) == 2


def test_duplicate_layer_id_gets_unique():
    _, _, _, h = make()
    a = h.add_overlay(np.ones((4, 5, 6)), np.eye(4), name="a", layer_id="x")
    b = h.add_overlay(np.ones((4, 5, 6)), np.eye(4), name="b", layer_id="x")
    assert a == "x" and b != a


def test_unknown_and_base_refusal():
    _, _, calls, h = make()
    raises(ValueError, "layer_id", h.set_overlay, "nope", alpha=0.5)
    raises(ValueError, "layer_id", h.remove_overlay, "nope")
    raises(ValueError, "layer_id", h.set_overlay, "base", alpha=0.5)
    raises(ValueError, "layer_id", h.remove_overlay, "base")
    assert calls == []


def test_remove_not_added_through_handle():
    stack, data, calls, h = make()
    stack.add(Layer(id="ext", name="ext", kind="image", source="array", space="scanner",
                    shape=(4, 5, 6), affine=np.eye(4), dtype="int16"))
    raises(ValueError, "layer_id", h.remove_overlay, "ext")
    assert calls == []


def test_two_d_and_no_base():
    _, _, calls, h = make()
    raises(ValueError, "data", h.add_overlay, np.zeros((4, 4)), np.eye(4), name="a")
    raises(ValueError, "image", make(False)[3].add_overlay, np.zeros((4, 5, 6)), np.eye(4), name="a")
    assert calls == []


def test_copy_semantics():
    stack, data, _, h = make()
    src = np.ones((4, 5, 6))
    lid = h.add_overlay(src, np.eye(4), name="a")
    src[:] = 7
    assert data[lid].max() == 1 and data[lid] is not src


def test_grid_refusal():
    _, _, calls, h = make()
    raises(ValueError, "shape", h.add_overlay, np.zeros((3, 5, 6)), np.eye(4), name="a")
    aff = np.eye(4)
    aff[0, 3] = 5
    raises(ValueError, "affine", h.add_overlay, np.zeros((4, 5, 6)), aff, name="a")
    assert calls == []


def test_kind_and_editable():
    stack, data, calls, h = make()
    raises(ValueError, "kind", h.add_overlay, np.zeros((4, 5, 6)), np.eye(4), name="a", kind="rgb")
    raises(ValueError, "editable", h.add_overlay, np.zeros((4, 5, 6)), np.eye(4), name="a", editable=True)
    raises(ValueError, "field", h.add_overlay, np.zeros((4, 5, 6)), np.eye(4), name="a", editable_x=1)
    assert calls == [] and len(stack) == 1
    lid = h.add_overlay(np.zeros((4, 5, 6)), np.eye(4), name="l", kind="label", editable=True)
    assert stack.get(lid).editable and len(calls) == 1


def test_set_overlay_and_on_change():
    stack, _, calls, h = make()
    lid = h.add_overlay(np.ones((4, 5, 6)), np.eye(4), name="a")
    h.set_overlay(lid, alpha=0.3, visible=False)
    assert stack.get(lid).alpha == 0.3 and len(calls) == 2
    raises(LayerError, "alpha", h.set_overlay, lid, alpha=3)
    raises(LayerError, "field", h.set_overlay, lid, bogus=1)
    assert len(calls) == 2


def test_non_numeric_affine_refused():
    _, _, calls, h = make()
    with pytest.raises(ValueError, match=r"affine: got .*expected"):
        h.add_overlay(np.zeros((4, 5, 6)), affine="not an affine", name="a")
    assert calls == []


def make_2(shape=(4, 5, 6)):
    stack, data, calls = LayerStack(), {}, []
    stack.add(Layer(id="base", name="base", kind="image", source="scan", space="scanner",
                    shape=shape, affine=np.eye(4), dtype="int16"))
    data["base"] = np.zeros((1, 1, 1), dtype=np.int16)
    return stack, data, calls, LayerHandle(stack, data, on_change=lambda: calls.append(1))


def msg(fn, *a, **k):
    with pytest.raises(ValueError) as e:
        fn(*a, **k)
    text = str(e.value)
    assert ": got" in text and "expected" in text, text
    return text


def test_copy_true_isolates_source():
    stack, data, _, h = make_2()
    src = np.ones((4, 5, 6), dtype=np.float32)
    lid = h.add_overlay(src, np.eye(4), name="a")
    src[:] = 7
    assert float(data[lid].max()) == 1.0
    assert stack.get(lid).nbytes == data[lid].nbytes == src.nbytes


def test_copy_false_shares_and_refreshes():
    stack, data, calls, h = make_2()
    src = np.ones((4, 5, 6), dtype=np.float32)
    lid = h.add_overlay(src, np.eye(4), name="a", copy=False)
    assert data[lid] is src and np.shares_memory(src, data[lid])
    assert stack.get(lid).nbytes == src.nbytes
    src[0, 0, 0] = 5
    assert h.get_overlay_array(lid, copy=False)[0, 0, 0] == 5
    n = len(calls)
    h.set_overlay(lid)
    assert len(calls) == n + 1


def test_bad_data_type_and_bad_copy_flag():
    _, _, _, h = make_2()
    assert "data: got list" in msg(h.add_overlay, [[[1]]], np.eye(4), name="a", copy=False)
    assert "copy: got" in msg(h.add_overlay, np.ones((4, 5, 6)), np.eye(4), name="a", copy="yes")
    lid = h.add_overlay(np.ones((4, 5, 6)), np.eye(4), name="a")
    assert "copy: got" in msg(h.get_overlay_array, lid, copy="yes")


def test_get_overlay_array_copy_and_view():
    _, data, _, h = make_2()
    lid = h.add_overlay(np.ones((4, 5, 6)), np.eye(4), name="a")
    c = h.get_overlay_array(lid)
    assert np.array_equal(c, data[lid]) and not np.shares_memory(c, data[lid])
    v = h.get_overlay_array(lid, copy=False)
    assert v.flags.writeable is False and np.shares_memory(v, data[lid])
    with pytest.raises(ValueError):
        v[0, 0, 0] = 3
    assert data[lid].flags.writeable
    assert "layer_id: got" in msg(h.get_overlay_array, "nope")
    assert "layer_id: got" in msg(h.get_overlay_array, "base")


def test_space_shape_affine_mismatch_store_nothing():
    stack, data, calls, h = make_2()
    before = h.list_layers()
    assert "space: got" in msg(h.add_overlay, np.ones((4, 5, 6)), np.eye(4), name="a", space="other")
    assert "shape: got" in msg(h.add_overlay, np.ones((3, 5, 6)), np.eye(4), name="a")
    assert "affine: got" in msg(h.add_overlay, np.ones((4, 5, 6)), np.eye(4) * 2, name="a")
    assert len(h.list_layers()) == len(before) and len(data) == 1 and not calls
    h.add_overlay(np.ones((4, 5, 6)), np.eye(4), name="ok", space="scanner")


def test_large_volume_memory_tracemalloc():
    stack, data, _, h = make_2(shape=(256, 256, 256))
    big = np.zeros((256, 256, 256), dtype=np.float32)
    assert big.nbytes >= 64 * 1024 * 1024
    tracemalloc.start()
    try:
        base0 = tracemalloc.get_traced_memory()[0]
        lid0 = h.add_overlay(big, np.eye(4), name="ref", copy=False)
        used0 = tracemalloc.get_traced_memory()[0] - base0
        base1 = tracemalloc.get_traced_memory()[0]
        lid1 = h.add_overlay(big, np.eye(4), name="cp", copy=True)
        used1 = tracemalloc.get_traced_memory()[0] - base1
    finally:
        tracemalloc.stop()
    assert used0 < 1024 * 1024
    assert used1 >= big.nbytes
    assert stack.get(lid0).nbytes == big.nbytes == stack.get(lid1).nbytes == data[lid1].nbytes
    assert data[lid0] is big
