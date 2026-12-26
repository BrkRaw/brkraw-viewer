"""A small ParaVision-like study on disk (trimmed from the brkraw suite's synthetic study helper).

Every scan has acqp, method, fid, pdata/1 (visu_pars, reco, procs) and a 4x4 int16 2dseq with
``frames`` repetitions (``FG_CYCLE``). Values are made up; no real data.
"""
from __future__ import annotations

import struct
from pathlib import Path
from typing import Dict, List, Tuple

DATE = "2024-03-15T10:10:10,123-0400"
TITLE = "ParaVision 6.0.1"


def _s(text: str) -> str:
    return f"( {max(len(text) + 1, 16)} )\n<{text}>"


def _jcamp(params: List[Tuple[str, str]]) -> str:
    lines = [
        f"##TITLE=Parameter List, {TITLE}",
        "##JCAMPDX=4.24",
        "##DATATYPE=Parameter Values",
        "##ORIGIN=Bruker BioSpin MRI GmbH",
        "##OWNER=synthuser",
        "$$ Fri Mar 15 10:10:10 2024 EDT (UT-4h)  synthuser",
    ]
    lines += [f"##${k}={v}" for k, v in params]
    lines.append("##END=")
    return "\n".join(lines) + "\n"


def make_study(root: Path, scans: Dict[int, Tuple[str, int]]) -> Path:
    """``scans``: scan id -> (method name, number of frames)."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    subject = [
        ("SUBJECT_name_string", _s("synthname")),
        ("SUBJECT_id", _s("synthid")),
        ("SUBJECT_study_name", _s("synthstudy")),
        ("SUBJECT_study_nr", "3"),
        ("SUBJECT_dbirth", _s("19870412")),
        ("SUBJECT_date", _s(DATE)),
        ("SUBJECT_abs_date", "(1710497410, 123, -240)"),
        ("SUBJECT_study_instance_uid", _s("2.16.synth.1")),
        ("SUBJECT_type", "Quadruped"),
        ("SUBJECT_entry", "SUBJ_ENTRY_HeadFirst"),
        ("SUBJECT_position", "SUBJ_POS_Supine"),
        ("SUBJECT_weight", "0.025"),
    ]
    (root / "subject").write_text(_jcamp(subject), encoding="utf-8")
    for sid, (method, n_frames) in scans.items():
        sdir = root / str(sid)
        pdir = sdir / "pdata" / "1"
        pdir.mkdir(parents=True, exist_ok=True)
        acqp = [
            ("ACQ_method", _s(f"Bruker:{method}")),
            ("ACQ_protocol_name", _s(f"{method}_proto")),
            ("ACQ_scan_name", _s(f"{method}_E{sid}")),
            ("ACQ_time", _s(DATE)),
            ("ACQ_abs_time", "(1710497410, 456, -240)"),
            ("ACQ_sw_version", _s("PV 6.0.1")),
            ("NI", "1"),
            ("NR", str(n_frames)),
        ]
        method_p = [
            ("Method", f"<Bruker:{method}>"),
            ("PVM_EchoTime", "10"),
            ("PVM_RepetitionTime", "2000"),
            ("PVM_Matrix", "( 2 )\n4 4"),
            ("PVM_NSPacks", "1"),
            ("PVM_SPackArrNSlices", "( 1 )\n1"),
            ("PVM_SPackArrSliceOrient", "( 1 )\naxial"),
            ("PVM_SPackArrSliceDistance", "( 1 )\n1"),
            ("PVM_SPackArrSliceGap", "( 1 )\n0"),
            ("PVM_SliceThick", "1"),
            ("PVM_NRepetitions", str(n_frames)),
        ]
        visu = [
            ("VisuCoreDim", "2"),
            ("VisuCoreSize", "( 2 )\n4 4"),
            ("VisuCoreDimDesc", "( 2 )\nspatial spatial"),
            ("VisuCoreFrameCount", str(n_frames)),
            ("VisuCoreFrameType", f"( {n_frames} )\n" + " ".join(["MAGNITUDE_IMAGE"] * n_frames)),
            ("VisuCoreOrientation", f"( {n_frames}, 9 )\n" + " ".join(["1 0 0 0 1 0 0 0 1"] * n_frames)),
            ("VisuCorePosition", f"( {n_frames}, 3 )\n" + " ".join(["0 0 0"] * n_frames)),
            ("VisuSubjectType", "Quadruped"),
            ("VisuSubjectPosition", "Head_Supine"),
            ("VisuCoreWordType", "_16BIT_SGN_INT"),
            ("VisuCoreByteOrder", "littleEndian"),
            ("VisuCoreExtent", "( 2 )\n20 20"),
            ("VisuStudyDate", _s(DATE)),
            ("VisuAcqProtocol", _s(f"{method}_proto")),
            ("VisuExperimentNumber", str(sid)),
        ]
        if n_frames > 1:
            visu += [
                ("VisuFGOrderDescDim", "1"),
                ("VisuFGOrderDesc", f"( 1 )\n({n_frames}, <FG_CYCLE>, <>, 0, 0)"),
            ]
        reco = [("RECO_size", "( 2 )\n4 4"), ("RECO_time", _s(DATE))]
        (sdir / "acqp").write_text(_jcamp(acqp), encoding="utf-8")
        (sdir / "method").write_text(_jcamp(method_p), encoding="utf-8")
        (sdir / "fid").write_bytes(b"\x00" * 64)
        (pdir / "visu_pars").write_text(_jcamp(visu), encoding="utf-8")
        (pdir / "reco").write_text(_jcamp(reco), encoding="utf-8")
        (pdir / "procs").write_text(_jcamp([("PROC_x", _s("x"))]), encoding="utf-8")
        count = 16 * n_frames
        (pdir / "2dseq").write_bytes(struct.pack(f"<{count}h", *range(count)))
    return root
