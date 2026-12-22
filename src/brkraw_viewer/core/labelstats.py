"""Per-label mean timecourses of a volume (numpy only, no GUI)."""

import re
from typing import Dict, Optional

import numpy as np


def label_timecourse(data: np.ndarray, labels: np.ndarray) -> Dict[int, np.ndarray]:
    """Mean of ``data`` over each label's voxels, per frame.

    Parameters
    ----------
    data : numpy.ndarray
        3-D (x, y, z) or 4-D (x, y, z, t) array.
    labels : numpy.ndarray
        3-D integer array with shape ``data.shape[:3]``. Label 0 is background.

    Returns
    -------
    dict[int, numpy.ndarray]
        For every label value > 0 present in ``labels`` (ascending), an array of shape
        (t,) for 4-D data or (1,) for 3-D data. NaN voxels are ignored; a frame whose
        voxels are all NaN gives NaN. Absent labels are not reported.

    Raises
    ------
    ValueError
        If ``data`` is not 3-D or 4-D, ``labels`` is not an integer array, has negative
        values, or its shape differs from ``data.shape[:3]``.
    """
    data = np.asarray(data)
    labels = np.asarray(labels)
    if data.ndim not in (3, 4):
        raise ValueError(f"data.ndim: got {data.ndim}, expected 3 or 4")
    if not np.issubdtype(labels.dtype, np.integer):
        raise ValueError(f"labels.dtype: got {labels.dtype}, expected an integer dtype")
    if labels.shape != data.shape[:3]:
        raise ValueError(f"labels.shape: got {labels.shape}, expected {data.shape[:3]}")
    if labels.size and labels.min() < 0:
        raise ValueError(f"labels: got minimum {int(labels.min())}, expected values >= 0")

    flat_labels = labels.reshape(-1)
    # Compact the (possibly sparse) label values to 0..n-1 so bincount stays small.
    values, inverse = np.unique(flat_labels, return_inverse=True)
    inverse = inverse.reshape(-1)
    if not (values > 0).any():
        return {}
    n = len(values)
    frames = data.reshape(flat_labels.size, -1)
    n_frames = frames.shape[1]
    sums = np.empty((n, n_frames), dtype=np.float64)
    counts = np.empty((n, n_frames), dtype=np.float64)
    for t in range(n_frames):
        frame = frames[:, t].astype(np.float64, copy=False)
        valid = ~np.isnan(frame)
        if valid.all():
            sums[:, t] = np.bincount(inverse, weights=frame, minlength=n)
            counts[:, t] = np.bincount(inverse, minlength=n)
        else:
            sums[:, t] = np.bincount(inverse, weights=np.where(valid, frame, 0.0), minlength=n)
            counts[:, t] = np.bincount(inverse, weights=valid.astype(np.float64), minlength=n)
    with np.errstate(invalid="ignore", divide="ignore"):
        means = sums / counts
    means[counts == 0] = np.nan
    return {int(v): means[i] for i, v in enumerate(values) if v > 0}


def label_series(data: np.ndarray, labels: np.ndarray) -> Dict[int, Dict[str, np.ndarray]]:
    """Per label value > 0: voxel count and per-frame mean, sample SD (ddof=1) and finite count.

    ``data`` is 3-D or 4-D, ``labels`` an integer 3-D array of shape ``data.shape[:3]`` (checked as in
    ``label_timecourse``). Each entry holds ``n_voxels`` (int array of shape (1,)) and ``mean``, ``sd``
    (float) and ``n`` (int) arrays of shape (t,) or (1,) for 3-D data. NaN voxels are ignored; a frame
    without a finite voxel gives NaN mean and SD; a single finite voxel gives SD 0.
    """
    data = np.asarray(data)
    labels = np.asarray(labels)
    means = label_timecourse(data, labels)  # validates the arguments
    out: Dict[int, Dict[str, np.ndarray]] = {}
    frames = data.reshape(labels.size, -1).astype(np.float64, copy=False)
    flat = labels.reshape(-1)
    for value, mean in means.items():
        sel = frames[flat == value]  # (n_voxels, t)
        finite = np.isfinite(sel)
        n = finite.sum(axis=0).astype(int)
        dev = np.where(finite, sel - mean[None, :], 0.0)
        with np.errstate(invalid="ignore", divide="ignore"):
            sd = np.sqrt((dev**2).sum(axis=0) / (n - 1))
        sd = np.where(n > 1, sd, np.where(n == 1, 0.0, np.nan))
        with np.errstate(invalid="ignore", divide="ignore"):
            sem = np.where(n > 0, sd / np.sqrt(np.where(n > 0, n, 1)), np.nan)
        out[value] = {"n_voxels": np.array([sel.shape[0]]), "mean": mean, "sd": sd, "sem": sem, "n": n}
    return out


def column_tag(index: int, name: str = "") -> str:
    """Column suffix of a label: the index, plus the sanitised name when set."""
    clean = re.sub(r"[^A-Za-z0-9_-]+", "_", str(name or "").strip()).strip("_")
    return f"{int(index)}_{clean}" if clean else f"{int(index)}"


def labels_csv_text(
    *,
    layer: str,
    scan: object,
    reco: object,
    values: "list[int]",
    series: Dict[int, Dict[str, np.ndarray]],
    names: "Optional[Dict[int, str]]" = None,
) -> str:
    """CSV of the given labels: ``#`` header lines, then frame and mean_L, sd_L, sem_L, n_L per label L.

    ``names`` maps an index to its name; a named index gives columns ``mean_L_name`` (the name with
    characters outside letters, digits, ``-`` and ``_`` replaced by ``_``).
    """
    names = names or {}
    lines = [f"# label layer: {layer}", f"# scan: {scan}", f"# reco: {reco}"]
    for v in values:
        label = f"{v} ({names[v]})" if names.get(v) else f"{v}"
        lines.append(f"# label {label}: n voxels {int(series[v]['n_voxels'][0])}")
    cols = ["frame"]
    for v in values:
        tag = column_tag(v, names.get(v, ""))
        cols += [f"mean_{tag}", f"sd_{tag}", f"sem_{tag}", f"n_{tag}"]
    lines.append(",".join(cols))
    n_frames = max((len(series[v]["mean"]) for v in values), default=0)
    for i in range(n_frames):
        row = [str(i)]
        for v in values:
            s = series[v]
            row += [f"{float(s['mean'][i]):.10g}", f"{float(s['sd'][i]):.10g}", f"{float(s['sem'][i]):.10g}", str(int(s["n"][i]))]
        lines.append(",".join(row))
    return "\n".join(lines) + "\n"


def label_series_chunked(
    data: np.ndarray, labels: np.ndarray, *, chunk_bytes: int = 64 * 1024 * 1024
) -> Dict[int, Dict[str, np.ndarray]]:
    """``label_series`` of a 4-D array read a few frames at a time (a memmap is never copied whole).

    Each frame is independent, so the per-frame arrays of the chunks are joined. ``chunk_bytes`` bounds the
    float64 working copy of one chunk (at least one frame). 3-D data is passed on as it is.
    """
    if getattr(data, "ndim", None) != 4:  # a lazy series (ScaledSeries) or a memmap is kept as it is: no copy
        return label_series(np.asarray(data), labels)
    voxels = int(np.prod(data.shape[:3])) or 1
    step = max(1, int(chunk_bytes // (8 * voxels)))
    n_frames = int(data.shape[3])
    if n_frames <= step:
        return label_series(data, labels)
    parts = [label_series(data[..., a : a + step], labels) for a in range(0, n_frames, step)]
    out: Dict[int, Dict[str, np.ndarray]] = {}
    for value in parts[0]:
        out[value] = {"n_voxels": parts[0][value]["n_voxels"]}
        for key in ("mean", "sd", "sem", "n"):
            out[value][key] = np.concatenate([p[value][key] for p in parts])
    return out
