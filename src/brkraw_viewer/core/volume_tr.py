"""The volume TR of a scan: the time of one volume, never the TR of one spoke.

For the SORDINO and ZTE family the volume TR is NPro x PVM_RepetitionTime of the method file (RepetitionTime
only in old scans without PVM_RepetitionTime). Without these, and for every other scan, it is
VisuAcqScanTime / cycles (the brkraw convert rule), known only for more than one cycle.
"""
from __future__ import annotations

import logging
import math
from typing import Any, Optional, Tuple

import numpy as np
from brkraw import api as brkapi

logger = logging.getLogger(__name__)

SOURCE_NPRO = "NPro x PVM_RepetitionTime"
SOURCE_NPRO_OLD = "NPro x RepetitionTime"  # old scans without PVM_RepetitionTime
SOURCE_CYCLES = "scan time / cycles"


def is_radial_family(method: object) -> bool:
    """True when the ``Method`` name contains "sordino" or "zte" (case ignored)."""
    name = str(method or "").lower()
    return "sordino" in name or "zte" in name


def _positive(value: Any) -> Optional[float]:
    if value is None:
        return None
    values = np.asarray(value, dtype=float).ravel()
    if values.size and math.isfinite(values[0]) and values[0] > 0:
        return float(values[0])
    return None


def _family_tr(scan: Any) -> Tuple[bool, Optional[float], str]:
    """(scan is of the family, NPro x TR in s or None, the source naming that TR), from the method file."""
    params = getattr(scan, "file_method", None)
    if params is None or not is_radial_family(params.get("Method")):
        return False, None, SOURCE_NPRO
    repetition, source = params.get("PVM_RepetitionTime"), SOURCE_NPRO
    if repetition is None:
        repetition, source = params.get("RepetitionTime"), SOURCE_NPRO_OLD
    try:
        npro, step = _positive(params.get("NPro")), _positive(repetition)
    except (TypeError, ValueError):
        logger.warning("Volume TR: NPro or the repetition time is not a number", exc_info=True)
        return True, None, source
    if npro is None or step is None:
        return True, None, source
    return True, npro * step / 1000.0, source


def _cycle_tr(scan: Any, reco_id: int) -> Optional[float]:
    try:
        info = brkapi.shape_resolver.resolve(scan, reco_id=reco_id)
        cycle = None if info is None else info["objs"].cycle
        if cycle is None or int(cycle["num_cycles"]) <= 1:
            return None
        step = float(cycle["time_step"])
    except FileNotFoundError:
        return None
    except Exception:
        logger.warning("Volume TR: the cycles of reco %s were not read", reco_id, exc_info=True)
        return None
    return step / 1000.0 if math.isfinite(step) and step > 0 else None


def volume_tr(scan: Any, reco_id: int) -> Tuple[Optional[float], Optional[str], bool]:
    """(volume TR in s or None, its source or None, scan is of the SORDINO/ZTE family).

    For the family VisuAcqRepetitionTime is the spoke TR: a caller must not use it instead of None.
    """
    try:
        family, tr, source = _family_tr(scan)
    except Exception:
        # Without the method name the scan can be of the family: no other TR may stand in.
        logger.warning("Volume TR: the method file was not read", exc_info=True)
        family, tr, source = True, None, SOURCE_NPRO
    if tr is not None:
        return tr, source, family
    tr = _cycle_tr(scan, reco_id)
    return tr, None if tr is None else SOURCE_CYCLES, family
