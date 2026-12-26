"""A small 5-D ParaVision-like study (two frame groups after the slice axis) for the 5-D viewer tests.

Scan 1 holds a 2D multi-slice scan with frame groups ``FG_SLICE`` (S), ``FG_ECHO`` (E) and ``FG_CYCLE`` (R): the 2dseq
shape is (4, 4, S, E, R), one slope/offset per frame (S*E*R values, slice fastest). Values are made up; no real data.
"""
from __future__ import annotations

from pathlib import Path
from typing import Tuple

import numpy as np

from synth_study import DATE, _jcamp, _s, make_study

XY = 4


def make_study_5d(
    root: Path, *, slices: int = 2, echoes: int = 3, cycles: int = 4, order: Tuple[str, ...] = ("SLICE", "ECHO", "CYCLE"),
    seed: int = 5, per_groups: bool = False, packs: Tuple[int, ...] = (),
) -> Tuple[Path, np.ndarray, np.ndarray, np.ndarray]:
    """Write the study; return ``(root, stored, slope, offset)``.

    ``per_groups``: one slope/offset per (group 2, group 3) value instead of per frame (they then repeat over the
    slices, which need ``order[0] == "SLICE"``): brkraw's "trailing axes" rule.

    ``stored`` has the shape ``(4, 4) + the group sizes in ``order``` (the order of VisuFGOrderDesc), int16 values as
    they are in the 2dseq (Fortran order); ``slope``/``offset`` hold one value per frame (first group fastest).
    """
    if packs:  # several slice packs (the slices are the sum of the pack sizes)
        slices = int(sum(packs))
    sizes = {"SLICE": slices, "ECHO": echoes, "CYCLE": cycles}
    root = make_study(root, {1: ("FLASH", 1)})
    shape = (XY, XY) + tuple(sizes[n] for n in order)
    nframes = int(np.prod(shape[2:]))
    rng = np.random.default_rng(seed)
    stored = rng.integers(-300, 300, size=shape).astype("<i2")
    n_values = nframes // slices if per_groups else nframes
    slope = rng.uniform(0.25, 3.0, n_values).round(3)
    offset = rng.uniform(-2.0, 2.0, n_values).round(3)
    sdir = root / "1"
    pdir = sdir / "pdata" / "1"
    method = (sdir / "method").read_text(encoding="utf-8")
    npk = len(packs) if packs else 1
    sizes_txt = " ".join(str(n) for n in (packs or (slices,)))
    method = method.replace("##$PVM_SPackArrNSlices=( 1 )\n1", f"##$PVM_SPackArrNSlices=( {npk} )\n{sizes_txt}")
    if packs:
        method = method.replace("##$PVM_NSPacks=1", f"##$PVM_NSPacks={npk}")
        method = method.replace("##$PVM_SPackArrSliceOrient=( 1 )\naxial", f"##$PVM_SPackArrSliceOrient=( {npk} )\n" + " ".join(["axial"] * npk))
        method = method.replace("##$PVM_SPackArrSliceDistance=( 1 )\n1", f"##$PVM_SPackArrSliceDistance=( {npk} )\n" + " ".join(["1"] * npk))
        method = method.replace("##$PVM_SPackArrSliceGap=( 1 )\n0", f"##$PVM_SPackArrSliceGap=( {npk} )\n" + " ".join(["0"] * npk))
    method = method.replace("##$PVM_NRepetitions=1", f"##$PVM_NRepetitions={cycles}")
    (sdir / "method").write_text(method, encoding="utf-8")
    acqp = (sdir / "acqp").read_text(encoding="utf-8").replace("##$NR=1", f"##$NR={cycles}")
    (sdir / "acqp").write_text(acqp, encoding="utf-8")
    below = int(np.prod(shape[2:2 + order.index("SLICE")]))  # frames per step of the slice index
    pos = [f"0 0 {float((f // below) % slices)}" for f in range(nframes)]
    desc = ", ".join(f"({sizes[n]}, <FG_{n}>, <>, 0, 0)" for n in order)
    visu = [
        ("VisuCoreDim", "2"),
        ("VisuCoreSize", "( 2 )\n4 4"),
        ("VisuCoreDimDesc", "( 2 )\nspatial spatial"),
        ("VisuCoreFrameCount", str(nframes)),
        ("VisuCoreFrameType", f"( {nframes} )\n" + " ".join(["MAGNITUDE_IMAGE"] * nframes)),
        ("VisuCoreOrientation", f"( {nframes}, 9 )\n" + " ".join(["1 0 0 0 1 0 0 0 1"] * nframes)),
        ("VisuCorePosition", f"( {nframes}, 3 )\n" + " ".join(pos)),
        ("VisuCoreDataSlope", f"( {n_values} )\n" + " ".join(f"{v:g}" for v in slope)),
        ("VisuCoreDataOffs", f"( {n_values} )\n" + " ".join(f"{v:g}" for v in offset)),
        ("VisuSubjectType", "Quadruped"),
        ("VisuSubjectPosition", "Head_Supine"),
        ("VisuCoreWordType", "_16BIT_SGN_INT"),
        ("VisuCoreByteOrder", "littleEndian"),
        ("VisuCoreExtent", "( 2 )\n20 20"),
        ("VisuStudyDate", _s(DATE)),
        ("VisuAcqProtocol", _s("FLASH_proto")),
        ("VisuExperimentNumber", "1"),
        ("VisuFGOrderDescDim", str(len(order))),
        ("VisuFGOrderDesc", f"( {len(order)} )\n{desc}"),
    ]
    (pdir / "visu_pars").write_text(_jcamp(visu), encoding="utf-8")
    (pdir / "2dseq").write_bytes(np.asfortranarray(stored).tobytes(order="F"))
    return root, stored, slope, offset
