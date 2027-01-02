"""Orientation correction of a NIfTI (no Tk): a signed permutation M of world space about the grid center.

``corrected = T(c) . M . T(-c) . affine`` with ``c`` the world position of the grid center, so the voxel sizes
and the field of view center stay. Two ways to build M: a pose correction (brkraw's own subject type and pose
transform) and an axes correction (flips and an orientation code). Data is never touched.
"""
from __future__ import annotations

import errno
import gzip
import json
import os
import shutil
import tempfile
import zlib
from pathlib import Path
from typing import Any, BinaryIO, Callable, Dict, List, Optional, Sequence, Tuple

import nibabel as nib
import numpy as np

from brkraw_viewer.core import niftiinfo

DEFAULT_TYPE = "Quadruped"
DEFAULT_POSE = ("Head", "Prone")
SUBJECT_TYPES = ("Biped", "Quadruped", "Phantom", "Other", "OtherAnimal")
POSE_PRIMARY = ("Head", "Foot")
POSE_SECONDARY = ("Supine", "Prone", "Left", "Right")
MIRROR_TEXT = "mirror: left and right swap"
NO_CHANGE_TEXT = "no change: the orientation in the file"
_CHUNK = 4 << 20


def _check_pose(subject_type: str, pose: Sequence[str]) -> str:
    if subject_type not in SUBJECT_TYPES:
        raise ValueError(f"subject type: got {subject_type!r}, expected one of {SUBJECT_TYPES}")
    if len(pose) != 2 or pose[0] not in POSE_PRIMARY or pose[1] not in POSE_SECONDARY:
        raise ValueError(f"pose: got {tuple(pose)!r}, expected (one of {POSE_PRIMARY}, one of {POSE_SECONDARY})")
    return f"{pose[0]}_{pose[1]}"


def pose_matrix(made_type: str, made_pose: Sequence[str], actual_type: str, actual_pose: Sequence[str]) -> np.ndarray:
    """World map T(actual) . inverse(T(made with)) from brkraw's own subject-pose transform (about the origin)."""
    from brkraw.resolver.affine import wrap_to_subject_ras

    made = wrap_to_subject_ras(np.eye(4), made_type, _check_pose(made_type, made_pose))  # type: ignore[arg-type]
    actual = wrap_to_subject_ras(np.eye(4), actual_type, _check_pose(actual_type, actual_pose))  # type: ignore[arg-type]
    return _snap(np.asarray(actual, dtype=float) @ np.linalg.inv(np.asarray(made, dtype=float)))


def _snap(mat: np.ndarray) -> np.ndarray:
    out = np.array(mat, dtype=float)
    out[:3, :3] = np.round(out[:3, :3])
    out[:3, 3] = 0.0
    return out


def check_code(code: str) -> str:
    code = str(code).strip().upper()
    if len(code) != 3 or any(ch not in "RLAPSI" for ch in code):
        raise ValueError(f"orientation code: got {code!r}, expected three letters such as RAS or LPI")
    axes = {"R": 0, "L": 0, "A": 1, "P": 1, "S": 2, "I": 2}
    if len({axes[ch] for ch in code}) != 3:
        raise ValueError(f"orientation code: got {code!r}, expected one of R/L, one of A/P and one of S/I")
    return code


def axes_matrix(affine: np.ndarray, code: str, flips: Sequence[bool] = (False, False, False)) -> np.ndarray:
    """World map that makes data axis ``i`` point to ``code[i]`` instead of where the header says, then flips.

    ``code`` says what the current data axes really point to; the header direction of each data axis is the
    nearest world axis (``nibabel.io_orientation``). ``flips`` mirror R-L, A-P, S-I of the result.
    """
    code = check_code(code)
    cur = nib.orientations.io_orientation(np.asarray(affine, dtype=float))
    new = nib.orientations.axcodes2ornt(tuple(code))
    lin = np.zeros((3, 3))
    for i in range(3):
        src = np.zeros(3)
        src[int(cur[i, 0])] = cur[i, 1]
        dst = np.zeros(3)
        dst[int(new[i, 0])] = new[i, 1]
        lin += np.outer(dst, src)
    flip = np.diag([-1.0 if f else 1.0 for f in flips])
    out = np.eye(4)
    out[:3, :3] = flip @ lin
    return out


def world_matrix(matrix: np.ndarray, affine: np.ndarray, shape: Sequence[int]) -> np.ndarray:
    """``T(c) . M . T(-c)`` with ``c`` the world position of the grid center: the whole correction, so that
    ``world_matrix @ affine`` is the corrected affine."""
    center = np.asarray(affine, dtype=float) @ np.append((np.asarray(shape[:3], dtype=float) - 1.0) / 2.0, 1.0)
    pre, post = np.eye(4), np.eye(4)
    pre[:3, 3] = -center[:3]
    post[:3, 3] = center[:3]
    return post @ np.asarray(matrix, dtype=float) @ pre


def centered_affine(matrix: np.ndarray, affine: np.ndarray, shape: Sequence[int]) -> np.ndarray:
    """The corrected affine ``T(c) . M . T(-c) . affine``."""
    return world_matrix(matrix, affine, shape) @ np.asarray(affine, dtype=float)


def header_code(affine: np.ndarray) -> str:
    """Where the header says the data axes point to, as a code such as ``RAS`` (the nearest world axes)."""
    return "".join(str(c) for c in nib.orientations.aff2axcodes(np.asarray(affine, dtype=float)))


def is_identity(matrix: np.ndarray) -> bool:
    return bool(np.allclose(np.asarray(matrix, dtype=float), np.eye(4), rtol=0.0, atol=1e-9))


def is_mirror(matrix: np.ndarray) -> bool:
    return float(np.linalg.det(np.asarray(matrix, dtype=float)[:3, :3])) < 0


def describe(matrix: np.ndarray) -> str:
    if is_identity(matrix):
        return NO_CHANGE_TEXT
    return MIRROR_TEXT if is_mirror(matrix) else "no mirror (rotation or permutation only)"


def is_signed_permutation(matrix: np.ndarray) -> bool:
    lin = np.asarray(matrix, dtype=float)[:3, :3]
    return bool(np.allclose(np.abs(lin).sum(axis=0), 1) and np.allclose(np.abs(lin).sum(axis=1), 1)
                and np.allclose(np.abs(lin), np.round(np.abs(lin))))


def default_output(src: Path) -> Path:
    src = Path(src)
    return src.with_name(niftiinfo.stem_of(src.name) + "_reoriented.nii.gz")


def sidecar_of(path: Path) -> Path:
    """The JSON file beside a NIfTI file."""
    path = Path(path)
    return path.with_name(niftiinfo.stem_of(path.name) + ".json")


def _same_file(a: Path, b: Path) -> bool:
    """One file, also under two names (links, a disk that ignores case), or one path without a file yet."""
    try:
        if os.path.samefile(a, b):
            return True
    except OSError:
        pass
    return os.path.realpath(a) == os.path.realpath(b)  # also for a link that points to itself


def check_output(src: Path, out: Path) -> None:
    """ValueError when ``out`` or the JSON file beside it cannot be made as a new file: the name is one of the
    original, or a file, a folder or a link (also one without a target) has it already."""
    src, out = Path(src), Path(out)
    if not niftiinfo.is_nifti_name(out.name):
        raise ValueError(f"path: got {out.name!r}, expected a name ending in .nii or .nii.gz")
    if _same_file(out, src):
        raise ValueError(f"{out.name} is the original file, which is never changed. Choose another name.")
    if _same_file(sidecar_of(out), sidecar_of(src)):
        raise ValueError(f"The JSON file beside {out.name} would be that of the original. Choose another name.")
    for path in (out, sidecar_of(out)):
        if _same_file(path, src) or _same_file(path, sidecar_of(src)):
            raise ValueError(f"{path.name} is a file of the original under another name. Choose another name.")
    if not out.parent.is_dir():
        raise ValueError(f"The folder {out.parent} does not exist.")
    there = [f"{p.name}{' (a link)' if p.is_symlink() else ' (a folder)' if p.is_dir() else ''}"
             for p in (out, sidecar_of(out)) if os.path.lexists(p)]
    if there:
        raise ValueError(f"{' and '.join(there)} {'is' if len(there) == 1 else 'are'} already there, and Save as... "
                         "replaces nothing. Choose another name.")


def _write_error(exc: BaseException, folder: Path) -> str:
    code = getattr(exc, "errno", None)
    if code is not None and code in (errno.ENOSPC, getattr(errno, "EDQUOT", None)):
        return f"Not saved: the disk of {folder} is full."
    if code in (errno.EACCES, errno.EPERM, errno.EROFS):
        return f"Not saved: no permission to write in the folder {folder}."
    return f"Not saved: {getattr(exc, 'strerror', None) or exc or type(exc).__name__}."


def _open_plain(path: Path) -> BinaryIO:
    """The uncompressed bytes of a .nii or .nii.gz file, for reading only."""
    with open(path, "rb") as fh:
        packed = fh.read(2) == b"\x1f\x8b"
    return gzip.open(path, "rb") if packed else open(path, "rb")  # type: ignore[return-value]


def _write_nifti(src: Path, part: Path, packed: bool, header: bytes,
                 progress: Optional[Callable[[int], Any]]) -> None:
    """``src`` with its first bytes replaced by ``header``, as the new file ``part``; the rest is copied as is."""
    with _open_plain(src) as fin, open(part, "xb") as raw:
        fin.seek(len(header))
        out: Any = gzip.GzipFile(filename="", mode="wb", compresslevel=1, fileobj=raw, mtime=0) if packed else raw
        done = len(header)
        out.write(header)
        while True:
            block = fin.read(_CHUNK)
            if not block:
                break
            out.write(block)
            done += len(block)
            if progress is not None:
                progress(done)
        if packed:
            out.close()
        raw.flush()
        os.fsync(raw.fileno())  # a full disk is told here, not after the file has its name


def _remove(path: Path) -> bool:
    """Whether ``path`` is gone; tried twice, for a file that another program holds for a moment."""
    for _ in range(2):
        try:
            path.unlink()
            return True
        except FileNotFoundError:
            return True
        except OSError:
            pass
    return False


def _clear(folder: Path, parts: Sequence[Path]) -> str:
    """Remove what this run wrote and its folder; the names, as told to the user, of what stays."""
    stay = [f"{folder.name}/{part.name}" for part in parts if not _remove(part)]
    if not stay:
        try:
            folder.rmdir()
        except OSError:
            stay = [folder.name]
    return " and ".join(stay)


def _place(part: Path, name: Path, made: List[Tuple[Path, Optional[os.stat_result]]]) -> None:
    """Give the finished ``part`` its ``name``; FileExistsError when anything has that name. What is made is
    noted in ``made`` with its identity (None: made here, its identity could not be read)."""
    made.append((name, os.lstat(part)))  # a hard link is the same file; another file there is not
    try:
        os.link(part, name)
        return
    except FileExistsError:
        raise
    except OSError:  # a disk without hard links
        pass

    def make(path: str, flags: int) -> int:  # noted in the step that makes it, before anything else can fail
        fd = os.open(path, flags, 0o666)
        made.append((name, None))
        return fd

    with open(part, "rb") as old, open(name, "xb", opener=make) as new:
        made[-1] = (name, os.fstat(new.fileno()))
        shutil.copyfileobj(old, new, _CHUNK)
        new.flush()
        os.fsync(new.fileno())


def _put_in_place(parts: Sequence[Path], out: Path) -> None:
    """Give the written ``parts`` (NIfTI, JSON) their names, both or none. The NIfTI comes last: a stop between
    the two leaves no image without its JSON file."""
    made: List[Tuple[Path, Optional[os.stat_result]]] = []
    name = out
    try:
        for part, name in ((parts[1], sidecar_of(out)), (parts[0], out)):
            _place(part, name, made)
    except BaseException as exc:
        stay = []
        for path, own in made:
            try:
                there = os.lstat(path)
            except OSError:
                continue  # not there
            if (own is None or os.path.samestat(there, own)) and not _remove(path):
                stay.append(path.name)
        if not isinstance(exc, OSError):
            raise
        text = (f"Not saved: {name.name} was made by another program meanwhile, and Save as... replaces nothing. "
                "Choose another name." if isinstance(exc, FileExistsError) else _write_error(exc, out.parent))
        if stay:
            text += f" Could not be removed: {' and '.join(stay)}."
        raise OSError(text) from exc


def save_reoriented(src: Path, out: Path, matrix: np.ndarray, details: Optional[Dict[str, Any]] = None, *,
                    shown: Optional[niftiinfo.NiftiInfo] = None,
                    progress: Optional[Callable[[int], Any]] = None) -> Path:
    """Write a NEW NIfTI with the same data bytes and the corrected sform and qform, plus a JSON sidecar.

    ValueError for a path of the original, which is only read, and for a name that is taken. Both files are
    written first into a new folder with an unpredictable name beside ``out`` and then get their names in a step
    that fails when a name is taken by then: nothing that this run did not make is written, renamed or deleted.
    After a failure at any step (OSError, in plain words) nothing of this save is left; a file that cannot be
    removed is named.
    ``shown``: what is on the screen; ValueError when the file has another header by now. ``progress`` is
    called with the bytes done. ``ReorientMatrix @ (affine of the original)`` is the new affine.
    """
    src, out = Path(src), Path(out)
    check_output(src, out)
    if not src.is_file():
        raise ValueError(f"The original file is not there any more: {src}")
    img = nib.load(str(src))
    with _open_plain(src) as fh:
        header = type(img.header).from_fileobj(fh)  # with the scaling of the data, which a loaded image drops
    affine = niftiinfo.world_affine(header)
    if shown is not None and (tuple(img.shape) != tuple(shown.shape) or not np.array_equal(affine, shown.affine)):
        raise ValueError(f"{src.name} was changed on the disk since it was opened. Open it again.")
    whole = world_matrix(matrix, affine, img.shape)
    corrected = whole @ affine
    codes = {name: int(header[name]) or 1 for name in ("sform_code", "qform_code")}
    header.set_sform(corrected, code=1)
    header.set_qform(corrected, code=1)
    for name, code in codes.items():
        header[name] = code
    side: Dict[str, Any] = {"ReorientedFrom": src.name, "ReorientMatrix": whole.tolist()}
    side.update(details or {})
    tr = niftiinfo.sidecar_tr(src)
    if tr is not None:  # known only from the JSON file of the original
        side["RepetitionTime"] = tr
    try:
        folder = Path(tempfile.mkdtemp(prefix="reorient-unfinished-", dir=out.parent))
    except OSError as exc:
        raise OSError(_write_error(exc, out.parent)) from exc
    parts = [folder / "nii.part", folder / "json.part"]
    try:
        try:
            _write_nifti(src, parts[0], out.name.lower().endswith(".gz"), header.binaryblock, progress)
            with open(parts[1], "x", encoding="utf-8") as text:
                text.write(json.dumps(side, indent=2) + "\n")
                text.flush()
                os.fsync(text.fileno())
        except (OSError, EOFError, zlib.error) as exc:
            raise OSError(_write_error(exc, out.parent)) from exc
        _put_in_place(parts, out)
    except BaseException as exc:
        stay = _clear(folder, parts)
        if stay and isinstance(exc, OSError):
            raise OSError(f"{exc} Could not be removed: {stay}.") from exc
        raise
    stay = _clear(folder, parts)
    if stay:
        raise OSError(f"Saved as {out.name}, but could not be removed: {stay}.")
    return out
