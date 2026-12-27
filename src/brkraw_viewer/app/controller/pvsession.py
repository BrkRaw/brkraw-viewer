"""Load > "ParaVision session...": ask ParaVision in the background and load what it has open."""
from __future__ import annotations

import logging
import os
import threading
from pathlib import Path
from typing import Any, List, Optional

from brkraw_viewer.core import pvsession

logger = logging.getLogger(__name__)

PV_TITLE = "ParaVision session"
ASKING_TEXT = "Asking ParaVision for its open datasets..."
NO_PARAVISION_TEXT = "There is no ParaVision on this computer."
UNREACHABLE_TEXT = (
    "ParaVision was found but cannot be reached.\n\n"
    "Is it running, and was it started by this account ({user})? "
    "Only the ParaVision of the same account can be found."
)
NOT_ANSWERING_TEXT = (
    "ParaVision was found but cannot be reached.\n\n"
    "A ParaVision of this account ({user}) is running, but it does not answer."
)
NOT_RUNNING_TEXT = "No ParaVision is running under this account ({user})."
OTHER_ACCOUNT_TEXT = "A ParaVision of another account is running: {accounts}."
DETAILS_TEXT = "What was tried:\n{details}"
NO_DATASET_TEXT = "ParaVision is running, but no dataset is open in it."
POLL_MS = 100


def _unreachable_text(session: Any) -> str:
    if session.running:
        parts = [NOT_ANSWERING_TEXT.format(user=session.user)]
    else:
        parts = [UNREACHABLE_TEXT.format(user=session.user)]
        if session.running is False:  # None: the processes were not looked at
            parts.append(NOT_RUNNING_TEXT.format(user=session.user))
    if session.others:
        parts.append(OTHER_ACCOUNT_TEXT.format(accounts=", ".join(session.others)))
    if session.details:
        parts.append(DETAILS_TEXT.format(details=session.details))
    return "\n\n".join(parts)


class PvSessionMixin:
    _pv_answer: Optional[List[Any]] = None  # not None while a query runs; the thread puts its answer in
    _pv_thread: Optional[threading.Thread] = None

    def on_open_pv_session(self: Any) -> None:
        if self._view is None or self._pv_answer is not None:
            return
        self._view.close_pv_sessions()
        self._view.set_status(ASKING_TEXT)
        answer: List[Any] = []

        def ask() -> None:  # no Tk call here
            try:
                answer.append(pvsession.query())
            except Exception as exc:
                logger.warning("ParaVision could not be asked", exc_info=True)
                answer.append(exc)

        self._pv_answer = answer
        self._pv_thread = threading.Thread(target=ask, name="pv-session", daemon=True)
        self._pv_thread.start()
        self._view.schedule_poll(self._poll_pv_session, POLL_MS)

    def _poll_pv_session(self: Any) -> None:
        answer = self._pv_answer
        if answer is None or self._view is None or self._main_closed:
            return
        if not answer:
            self._view.schedule_poll(self._poll_pv_session, POLL_MS)
            return
        self._pv_answer = None
        self._show_pv_session(answer[0])

    def _pv_message(self: Any, status: str, message: str) -> None:
        self._view.set_status(status)
        self._view.notify_warning(PV_TITLE, message)

    def _show_pv_session(self: Any, session: Any) -> None:
        if isinstance(session, Exception):
            text = f"ParaVision could not be asked: {session}"
            self._pv_message(text, text)
        elif session.status == pvsession.NO_PARAVISION:
            self._pv_message(NO_PARAVISION_TEXT, NO_PARAVISION_TEXT)
        elif session.status == pvsession.UNREACHABLE:
            self._pv_message("ParaVision cannot be reached.", _unreachable_text(session))
        elif session.status == pvsession.NO_DATASET:
            self._pv_message(NO_DATASET_TEXT, NO_DATASET_TEXT)
        elif len(session.datasets) == 1:
            self._load_pv_dataset(session.datasets[0])
        else:
            self._view.set_status(f"ParaVision has {len(session.datasets)} open datasets.")
            self._view.show_pv_sessions(session.datasets, self._load_pv_dataset)

    def _load_pv_dataset(self: Any, dataset: Any) -> None:
        """Open the study of ``dataset`` and select its scan and reco."""
        path = Path(dataset.path)
        try:
            if not (path.is_dir() and os.access(path, os.R_OK | os.X_OK)):
                raise OSError("the folder is missing or this account may not read it")
            if self.action_open_dataset(path) is False:
                return
            sid, rid = int(dataset.scan_id), int(dataset.reco_id)
            if sid not in self.dataset.list_scans():
                self._view.set_status(f"Opened: {path} (scan {sid} of ParaVision is not in it)")
                return
            if self.state.dataset.selected_scan_id != sid:
                self.action_select_scan(sid)
            if rid not in [r for r, _ in self.dataset.reco_entries(sid)]:
                self._view.set_status(f"Opened: {path} (scan {sid} has no reco {rid})")
            elif self.state.dataset.selected_reco_id != rid:
                self.action_select_reco(rid)
        except Exception as exc:
            logger.warning("ParaVision dataset %s could not be read", path, exc_info=True)
            self._pv_message(
                f"Cannot read the dataset: {path}",
                f"The dataset open in ParaVision cannot be read:\n{path}\n\n{exc}",
            )
