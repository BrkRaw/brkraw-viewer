"""Frame and slice playback (play, pause, fps, axis) and lossless movie export (APNG or GIF), and the slider arrows.

The pure parts (the player with a fake ``after``, ``core.movie``) run anywhere. The GUI tests use the
same 4D phantom window as tests/test_paint_tool_gui.py (Xvfb, BRKRAW_VIEWER_SMOKE=1).
"""

from __future__ import annotations

import pathlib
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from brkraw_viewer.core import movie as mv
from brkraw_viewer.ui.tabs.viewer import playback
from brkraw_viewer.ui.tabs.viewer.playback import FramePlayer, clamp_fps, interval_ms
from test_paint_tool_gui import N, SHAPE, gui  # noqa: F401  (fixture: window on a 4D phantom)

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "brkraw_viewer"


class FakeAfter:
    def __init__(self):
        self.jobs = {}
        self.delays = []
        self._n = 0

    def after(self, ms, fn):
        self._n += 1
        self.jobs[str(self._n)] = fn
        self.delays.append(ms)
        return str(self._n)

    def after_cancel(self, job):
        self.jobs.pop(job, None)

    def run_next(self):
        job = next(iter(self.jobs))
        self.jobs.pop(job)()  # the player re-arms itself inside


def make_player(count=3, fps=10, busy=None):
    sched = FakeAfter()
    state = {"frame": 0, "count": count, "fps": fps, "playing": []}
    player = FramePlayer(
        sched,
        get_frame=lambda: state["frame"],
        get_count=lambda: state["count"],
        set_frame=lambda f: state.__setitem__("frame", f),
        get_fps=lambda: state["fps"],
        busy=busy,
        on_state=state["playing"].append,
    )
    return sched, state, player


# ----- player -----

def test_play_advances_by_after_and_wraps():
    sched, state, player = make_player(count=3)
    player.play()
    assert player.playing and state["playing"] == [True]
    seen = []
    for _ in range(4):
        sched.run_next()
        seen.append(state["frame"])
    assert seen == [1, 2, 0, 1]  # wraps at the last frame


def test_pause_stops_stepping():
    sched, state, player = make_player()
    player.play()
    sched.run_next()
    player.pause()
    assert not player.playing and not sched.jobs and state["playing"] == [True, False]
    assert state["frame"] == 1


def test_fps_sets_the_interval_and_applies_while_playing(monkeypatch):
    now = []
    # the clock of the playback module only: a step takes exactly what the test says
    monkeypatch.setattr(playback, "time", SimpleNamespace(monotonic=lambda: now.pop(0)))
    sched, state, player = make_player(fps=10)
    player.play()
    assert sched.delays[-1] == 100
    state["fps"] = 20
    # the next tick uses the new speed, less the time the step took
    for spent_ms, delay in ((0, 50), (12, 38), (70, playback.MIN_GAP_MS)):
        now[:] = [0.0, spent_ms / 1000.0]  # read before and after the step
        sched.run_next()
        assert sched.delays[-1] == delay
    assert interval_ms(1) == 1000 and interval_ms(60) == 17
    assert clamp_fps(0) == 1 and clamp_fps(500) == 60 and clamp_fps("x") == 10


def test_no_playback_for_one_frame():
    sched, state, player = make_player(count=1)
    player.play()
    assert not player.playing and not sched.jobs


def test_busy_frame_is_not_skipped_over():
    flag = {"busy": True}
    sched, state, player = make_player(busy=lambda: flag["busy"])
    player.play()
    sched.run_next()
    assert state["frame"] == 0  # still loading: wait
    flag["busy"] = False
    sched.run_next()
    assert state["frame"] == 1


# ----- movie writer -----

def _frames(n=4, h=5, w=7, seed=3):
    rng = np.random.default_rng(seed)
    out = []
    for _ in range(n):
        g = rng.integers(0, 256, size=(h, w), dtype=np.uint8)
        out.append(np.stack([g, g, g], axis=2))
    return out


def _read(path):
    with Image.open(path) as im:
        n = getattr(im, "n_frames", 1)
        out = []
        for i in range(n):
            im.seek(i)
            out.append(np.asarray(im.convert("RGB")))
        return out


@pytest.mark.parametrize("fmt", ["apng", "gif"])
def test_exported_frames_equal_the_replicated_frames(tmp_path, fmt):
    frames = _frames()
    path = tmp_path / ("m" + mv.FORMAT_SUFFIX[fmt])
    info = {}
    assert mv.write_movie(frames, path, fmt, fps=10, scale=3, info=info) == len(frames)
    got = _read(path)
    assert info["lossless"] is True
    assert len(got) == len(frames)
    for src, back in zip(frames, got):
        assert back.shape == (src.shape[0] * 3, src.shape[1] * 3, 3)
        assert np.array_equal(back, np.repeat(np.repeat(src, 3, axis=0), 3, axis=1))  # exact: no interpolation
    assert not list(tmp_path.glob("*.part"))


def test_gif_with_more_than_256_colors_is_reported_lossy(tmp_path):
    rng = np.random.default_rng(1)
    frames = [rng.integers(0, 256, size=(16, 16, 3), dtype=np.uint8) for _ in range(2)]
    info = {}
    mv.write_movie(frames, tmp_path / "m.gif", "gif", info=info)
    assert info["lossless"] is False
    apng = {}
    mv.write_movie(frames, tmp_path / "m.png", "apng", info=apng)
    assert apng["lossless"] is True and all(np.array_equal(a, b) for a, b in zip(frames, _read(tmp_path / "m.png")))


def test_scale_defaults_and_limits():
    assert mv.default_scale(256, 300) == 1
    assert mv.default_scale(64, 64) == 4
    assert mv.default_scale(100, 40) == 7
    assert mv.default_scale(8, 8) == mv.MAX_SCALE
    assert mv.clamp_scale(0) == 1 and mv.clamp_scale(99) == 8
    a = np.arange(6, dtype=np.uint8).reshape(2, 3, 1).repeat(3, axis=2)
    up = mv.upscale(a, 2)
    assert up.shape == (4, 6, 3) and set(np.unique(up)) == set(np.unique(a))  # no new values


def test_there_is_no_mpeg_choice_and_no_encoder_lookup():
    assert mv.FORMATS == ("apng", "gif")
    with pytest.raises(ValueError):
        mv.normalize_format("mp4")
    for path in (SRC / "core" / "movie.py", SRC / "ui" / "tabs" / "viewer" / "movie_dialog.py",
                 SRC / "ui" / "tabs" / "viewer" / "playback.py", SRC / "app" / "controller" / "movie.py"):
        text = path.read_text().lower()
        assert "mp4" not in text and "ffmpeg" not in text and "which(" not in text, path


def test_cancel_removes_the_partial_file(tmp_path):
    target = tmp_path / "m.png"
    job = mv.MovieJob(str(target), "apng", 10, 1)
    for f in _frames(2):
        assert job.feed(f)
    job.cancel()
    job.join(5.0)
    assert job.poll()[1] == "cancelled"
    assert not target.exists() and not list(tmp_path.iterdir())


def test_an_error_removes_the_partial_file_and_is_one_line(tmp_path):
    target = tmp_path / "m.gif"
    job = mv.MovieJob(str(target), "gif", 10, 1)
    job.feed(_frames(1)[0])
    job.feed(np.zeros((3, 3), np.uint8))  # not an RGB frame
    job.finish()
    job.join(5.0)
    _n, state, err = job.poll()
    assert state == "error" and err and "\n" not in err
    assert not list(tmp_path.iterdir())


def test_plane_rgb_window_layers_and_crosshair():
    base = np.array([[0.0, 5.0], [10.0, 10.0]])
    rgb = mv.plane_rgb(base, (0.0, 10.0))
    assert rgb.shape == (2, 2, 3) and rgb[1, 0, 0] == 0 and rgb[0, 0, 0] == 255  # rows flipped like the viewport
    layer = (np.full((2, 2, 3), 200, np.uint8), np.ones((2, 2), np.float32))
    assert mv.plane_rgb(base, (0.0, 10.0), [layer]).min() == 200
    cross = mv.plane_rgb(base, (0.0, 10.0), crosshair=(0, 1), color="#ff0000")
    assert tuple(cross[1, 1]) == (255, 0, 0)
    tiles = mv.mosaic_rgb([rgb, rgb, rgb], 2)
    assert tiles.shape == (4, 4, 3)


# ----- GUI -----

@pytest.fixture
def store(monkeypatch):
    from brkraw_viewer.app.controller import movie as movie_module

    data = {}
    monkeypatch.setattr(movie_module, "load_viewer_config", lambda root=None: dict(data))
    monkeypatch.setattr(movie_module, "save_viewer_config", lambda cfg, root=None: data.update(cfg))
    return data


def test_fps_is_saved_in_the_viewer_config(store, gui):
    assert gui.ctrl.viewer_playback_fps() == 10
    gui.right._fps_var.set(25)
    gui.right._on_fps_edit()
    assert store["playback"]["fps"] == 25 and gui.ctrl.viewer_playback_fps() == 25


def test_play_button_steps_frames_wraps_and_pauses(store, gui):
    right = gui.right
    assert right.play_button.instate(["!disabled"]) and N == 3
    right._fps_var.set(60)
    right.play_button.invoke()
    assert right._player.playing
    # wait until the frame index has wrapped (3 frames: 0 -> 1 -> 2 -> 0)
    state = {"max": 0, "wrapped": False}

    def wrapped():
        f = right._frame_var.get()
        if f < state["max"]:
            state["wrapped"] = True
        state["max"] = max(state["max"], f)
        return state["wrapped"]

    assert gui.pump(wrapped, 5.0)
    assert gui.ctrl.state.viewer.frame_index == right._frame_var.get() or gui.pump(
        lambda: gui.ctrl.state.viewer.frame_index == right._frame_var.get(), 2.0)
    right.play_button.invoke()
    assert not right._player.playing
    frozen = right._frame_var.get()
    gui.pump(lambda: False, 0.3)
    assert right._frame_var.get() == frozen


def test_manual_frame_edit_stops_playback(store, gui):
    right = gui.right
    right.play_button.invoke()
    assert right._player.playing
    right._on_frame(gui.ctrl, "1")
    assert not right._player.playing


def test_scan_change_stops_playback(store, gui):
    gui.right.play_button.invoke()
    assert gui.right._player.playing
    try:
        gui.ctrl.action_select_reco(1)
    except Exception:  # the phantom has no dataset behind it; playback was stopped first
        pass
    assert not gui.right._player.playing


def test_controls_are_disabled_for_one_frame(store, gui):
    right = gui.right
    right.play_button.invoke()
    right.set_ranges(x=5, y=5, z=5, frames=1, slicepacks=1)
    assert not right._player.playing
    assert not right.play_button.instate(["!disabled"]) and not right.save_movie_button.instate(["!disabled"])
    assert "disabled" in right.fps_spin.state()
    right.play_button.invoke()
    assert not right._player.playing
    right.set_ranges(x=5, y=5, z=5, frames=N, slicepacks=1)
    assert right.play_button.instate(["!disabled"]) and right.save_movie_button.instate(["!disabled"])


def _expected(gui, view, scale):
    out = []
    for f in range(N):
        gui.right._goto_frame(f)
        out.append(np.repeat(np.repeat(gui.ctrl.viewer_movie_plane(view), scale, axis=0), scale, axis=1))
    return out


@pytest.mark.parametrize("label,suffix", [("APNG (lossless)", ".png"), ("GIF", ".gif")])
def test_dialog_exports_every_frame_exactly(store, gui, tmp_path, label, suffix):
    right = gui.right
    dlg = right.open_movie_dialog()
    assert dlg is not None
    choices = str(dlg.format_box.cget("values"))
    assert "APNG" in choices and "GIF" in choices and "MP4" not in choices.upper()
    assert dlg.format_name() == "apng" and dlg.settings()["fps"] == right._current_fps()  # defaults
    assert dlg.settings()["start"] == 0 and dlg.settings()["end"] == N - 1
    assert "xy" in dlg._view_names and "mosaic" not in dlg._view_names
    dlg._fmt.set(label)
    dlg._scale.set(2)
    origin = right._frame_var.get()
    expected = _expected(gui, "xy", 2)
    right._goto_frame(origin)
    target = str(tmp_path / ("movie" + suffix))
    dlg.start(path=target)
    assert gui.pump(lambda: dlg.result is not None or "Error" in dlg._msg.cget("text"), 20.0), dlg._msg.cget("text")
    assert dlg.result == target, dlg._msg.cget("text")
    assert mv.GIF_WARNING not in dlg._msg.cget("text")
    got = _read(target)
    assert len(got) == N
    for want, back in zip(expected, got):
        assert back.shape == want.shape and np.array_equal(back, want)
    assert right._frame_var.get() == origin  # the viewer is back on the frame it showed
    dlg.destroy()


def test_dialog_reports_color_reduction_with_the_saved_file(store, gui, tmp_path, monkeypatch):
    dlg = gui.right.open_movie_dialog()
    dlg._fmt.set("GIF")
    dlg._scale.set(1)
    rng = np.random.default_rng(1)
    monkeypatch.setattr(dlg._src, "grab", lambda view: rng.integers(0, 256, size=(20, 20, 3), dtype=np.uint8))
    dlg.start(path=str(tmp_path / "colors.gif"))
    assert gui.pump(lambda: dlg.result is not None, 20.0)
    assert "colors.gif" in dlg._msg.cget("text")
    assert mv.GIF_WARNING in dlg._msg.cget("text")
    dlg.destroy()


def test_dialog_cancel_removes_the_partial_file(store, gui, tmp_path):
    dlg = gui.right.open_movie_dialog()
    out = tmp_path / "out"
    out.mkdir()
    target = out / "movie.png"
    dlg.start(path=str(target))
    dlg.cancel()
    assert dlg.winfo_exists() and "Cancelled" in dlg._msg.cget("text")
    assert not target.exists() and not list(out.iterdir())
    dlg.destroy()


def test_dialog_offers_the_frame_range_and_export_tooltips(store, gui, tmp_path):
    dlg = gui.right.open_movie_dialog()
    dlg._start.set(2)
    dlg._end.set(3)
    dlg._fmt.set("APNG (lossless)")
    dlg.start(path=str(tmp_path / "r.png"))
    assert gui.pump(lambda: dlg.result is not None, 20.0)
    assert len(_read(dlg.result)) == 2
    assert dlg._scale_tip.widget is dlg.scale_spin
    assert "without smoothing" in dlg._scale_tip.text
    assert dlg._format_tip.widget is dlg.format_box
    assert "GIF" in dlg._format_tip.text and "256 colors" in dlg._format_tip.text
    assert int(dlg.progress.grid_info()["row"]) == int(dlg.scale_spin.grid_info()["row"]) + 1
    dlg.destroy()


# ----- axis choice: playback and export can step Frame, X, Y or Z -----

def test_axis_names():
    assert mv.AXES == ("frame", "x", "y", "z") and mv.DEFAULT_AXIS == "frame"
    assert mv.normalize_axis(" Z ") == "z" and mv.normalize_axis("Frame") == "frame"
    with pytest.raises(ValueError):
        mv.normalize_axis("t")


def test_player_steps_any_axis_range_and_wraps():
    # the player is generic over what it steps: a 6-slice axis wraps at 6
    sched, state, player = make_player(count=6)
    player.play()
    seen = []
    for _ in range(7):
        sched.run_next()
        seen.append(state["frame"])
    assert seen == [1, 2, 3, 4, 5, 0, 1]


def test_play_steps_the_chosen_slice_axis(store, gui):
    right, state = gui.right, gui.ctrl.state.viewer
    assert right.play_axis() == "frame" and "Z" in str(right.axis_combo.cget("values"))
    right.set_play_axis("z")
    assert right.play_axis() == "z" and right.play_button.instate(["!disabled"])
    assert right.axis_count("z") == SHAPE[2]
    right._fps_var.set(60)
    frame_before = right._frame_var.get()
    start = right._z_var.get()
    count = right.axis_count("z")
    right.play_button.invoke()
    assert right._player.playing
    seen = [start]

    def wrapped():
        z = right._z_var.get()
        if not seen or seen[-1] != z:
            seen.append(z)
        return len(seen) > 1 and seen[-1] < seen[-2]  # wrapped at the last slice

    assert gui.pump(wrapped, 8.0), seen
    assert state.z_index == right._z_var.get() or gui.pump(lambda: state.z_index == right._z_var.get(), 2.0)
    right.play_button.invoke()
    assert not right._player.playing
    assert right._frame_var.get() == frame_before  # the frame did not move
    assert seen[1] == (start + 1) % count  # the first step is the next slice


def test_manual_edit_of_the_stepped_axis_stops_playback(store, gui):
    right = gui.right
    right.set_play_axis("x")
    right.play_button.invoke()
    assert right._player.playing
    right._on_axis(gui.ctrl, "y", "1")  # another axis: playback goes on
    assert right._player.playing
    right._on_axis(gui.ctrl, "x", "1")
    assert not right._player.playing


def test_changing_the_axis_pauses_and_checks_its_range(store, gui):
    right = gui.right
    right.play_button.invoke()
    assert right._player.playing
    right.set_play_axis("y")
    assert not right._player.playing
    right.set_ranges(x=5, y=1, z=5, frames=N, slicepacks=1)
    assert not right.play_button.instate(["!disabled"])  # Y has one value
    right.set_play_axis("x")
    assert right.play_button.instate(["!disabled"])
    right.set_ranges(x=SHAPE[0], y=SHAPE[1], z=SHAPE[2], frames=N, slicepacks=1)


def _expected_axis(gui, axis, view, scale):
    out = []
    for i in range(gui.right.axis_count(axis)):
        gui.right._goto_axis(axis, i)
        out.append(np.repeat(np.repeat(gui.ctrl.viewer_movie_plane(view), scale, axis=0), scale, axis=1))
    return out


@pytest.mark.parametrize("axis,label", [("z", "Z"), ("x", "X"), ("y", "Y")])
def test_dialog_exports_a_slice_axis_exactly(store, gui, tmp_path, axis, label):
    right = gui.right
    right.set_play_axis(axis)
    dlg = right.open_movie_dialog()
    assert dlg is not None and dlg.axis_name() == axis
    n = right.axis_count(axis)
    assert dlg.settings()["axis"] == axis and dlg.settings()["start"] == 0 and dlg.settings()["end"] == n - 1
    dlg._fmt.set("APNG (lossless)")
    dlg._scale.set(2)
    origin = right.axis_index(axis)
    expected = _expected_axis(gui, axis, "xy", 2)
    right._goto_axis(axis, origin)
    target = str(tmp_path / "slices.png")
    dlg.start(path=target)
    assert gui.pump(lambda: dlg.result is not None or "Error" in dlg._msg.cget("text"), 30.0), dlg._msg.cget("text")
    got = _read(target)
    assert len(got) == n
    for want, back in zip(expected, got):
        assert back.shape == want.shape and np.array_equal(back, want)
    assert right.axis_index(axis) == origin  # the viewer is back on the index it showed
    dlg.destroy()


def test_dialog_axis_choice_changes_the_range_and_the_export(store, gui, tmp_path):
    right = gui.right
    dlg = right.open_movie_dialog()
    assert dlg.axis_name() == "frame" and dlg.settings()["end"] == N - 1
    assert [str(v) for v in dlg.axis_box.cget("values")] == ["Frame", "X", "Y", "Z"]
    dlg._axis.set("Z")
    dlg._axis_changed()
    s = dlg.settings()
    assert s["axis"] == "z" and s["start"] == 0 and s["end"] == SHAPE[2] - 1
    dlg._start.set(2)
    dlg._end.set(4)
    dlg._fmt.set("GIF")
    dlg.start(path=str(tmp_path / "z.gif"))
    assert gui.pump(lambda: dlg.result is not None or "Error" in dlg._msg.cget("text"), 30.0), dlg._msg.cget("text")
    assert len(_read(dlg.result)) == 3
    dlg.destroy()


# ----- slider arrows -----

def _arrow_rows(right):
    return {id(scale): (scale, var, left, rt) for scale, var, left, rt in right._arrows}


def _scales(right):
    return {"x": right._x_scale, "y": right._y_scale, "z": right._z_scale, "frame": right._frame_scale}


def test_every_index_slider_has_left_and_right_arrows(store, gui):
    right = gui.right
    rows = _arrow_rows(right)
    for name, scale in _scales(right).items():
        assert id(scale) in rows, name
        _s, _v, left, rt = rows[id(scale)]
        assert left.winfo_exists() and rt.winfo_exists()
        assert right.ARROW_REPEAT_DELAY_MS == 400 and right.ARROW_REPEAT_INTERVAL_MS == 60
        for b in (left, rt):  # held = repeats: bindings exist and route to the panel methods
            assert b.bind("<ButtonPress-1>") and b.bind("<ButtonRelease-1>") and b.bind("<Leave>")
            assert b in right._hold


def test_arrow_click_steps_one_index_and_clamps(store, gui):
    right = gui.right
    rows = _arrow_rows(right)
    for name, var in (("x", right._x_var), ("y", right._y_var), ("z", right._z_var), ("frame", right._frame_var)):
        scale = _scales(right)[name]
        _s, _v, left, rt = rows[id(scale)]
        hi = int(float(scale.cget("to")))
        var.set(0)
        left.invoke()
        assert var.get() == 0  # clamped at the start, no wrap
        rt.invoke()
        assert var.get() == 1
        left.invoke()
        assert var.get() == 0
        var.set(hi)
        rt.invoke()
        assert var.get() == hi  # clamped at the end, no wrap
        gui.root.update()
    # the click reaches the controller
    right._z_var.set(0)
    rows[id(right._z_scale)][3].invoke()
    gui.pump(lambda: gui.ctrl.state.viewer.z_index == 1, 2.0)
    assert gui.ctrl.state.viewer.z_index == 1


def test_arrow_hold_repeats_until_release_and_stops_at_the_end(store, gui):
    right = gui.right
    _s, _v, left, rt = _arrow_rows(right)[id(right._z_scale)]
    hi = int(float(right._z_scale.cget("to")))
    assert hi >= 2
    right._z_var.set(0)
    right._arrow_press(rt)
    assert right._z_var.get() == 1  # press steps once
    assert right._hold[rt]["job"] is not None
    assert gui.pump(lambda: right._z_var.get() == hi, 4.0), right._z_var.get()  # repeats while held
    gui.pump(lambda: right._hold[rt]["job"] is None, 1.0)
    assert right._hold[rt]["job"] is None  # timer stopped at the end
    right._arrow_release(rt)
    assert right._z_var.get() == hi  # never past the end
    # release cancels a running repeat
    right._arrow_press(left)
    right._arrow_release(left)
    v = right._z_var.get()
    gui.pump(lambda: False, 0.6)
    assert right._z_var.get() == v and right._hold[left]["job"] is None


def test_arrows_are_disabled_for_a_single_value(store, gui):
    right = gui.right
    rows = _arrow_rows(right)
    right.set_ranges(x=1, y=SHAPE[1], z=SHAPE[2], frames=1, slicepacks=1)
    _s, _v, left, rt = rows[id(right._x_scale)]
    assert str(left.cget("state")) == "disabled" and str(rt.cget("state")) == "disabled"
    _s, _v, left, rt = rows[id(right._frame_scale)]
    assert str(left.cget("state")) == "disabled" and str(rt.cget("state")) == "disabled"
    _s, _v, left, rt = rows[id(right._y_scale)]
    assert str(left.cget("state")) == "normal" and str(rt.cget("state")) == "normal"
    right.set_ranges(x=SHAPE[0], y=SHAPE[1], z=SHAPE[2], frames=N, slicepacks=1)
    _s, _v, left, rt = rows[id(right._x_scale)]
    assert str(left.cget("state")) == "normal" and str(rt.cget("state")) == "normal"


def test_extra_dimension_sliders_have_arrows(store, gui, monkeypatch):
    right = gui.right
    seen = []
    monkeypatch.setattr(gui.ctrl, "on_viewer_extra_dim_change", lambda i, v: seen.append((i, v)), raising=False)
    right.set_extra_dims([3, 1], [0, 0], ("echo", "flip"))
    assert len(right._extra_dim_scales) == 2
    rows = _arrow_rows(right)
    _s, var, left, rt = rows[id(right._extra_dim_scales[0])]
    rt.invoke()
    assert var.get() == 1 and seen[-1] == (0, 1)
    rt.invoke()
    rt.invoke()
    assert var.get() == 2  # clamped
    left.invoke()
    assert var.get() == 1
    _s, _v, left1, rt1 = rows[id(right._extra_dim_scales[1])]
    assert str(left1.cget("state")) == "disabled" and str(rt1.cget("state")) == "disabled"  # one value
    right.set_extra_dims([], [])
