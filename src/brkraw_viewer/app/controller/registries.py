"""The Datasets window: which registry is open, and the work on a list, which the worker does.

This is the main thread: no file is asked for here, the record of the registries neither.
"""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, FrozenSet, Mapping, Optional, Sequence, Set, Union
from uuid import uuid4

from ..services.registries import Registries, Registry
from ..services.registry import seen_here
from ..workers.protocol import RegistryProgress, RegistryRequest, RegistryResult


def _result_text(action: str, result: RegistryResult, name: str) -> str:
    """The window puts the number of studies in the list after it."""
    if result.error:
        return f"Not done: {result.error.rstrip('.')}."
    if action == "remove":
        return f"Removed {result.removed} from {name}."
    text = f"Added {result.added} to {name}"
    return text + (f", {result.skipped} could not be read." if result.skipped else ".")


class RegistriesMixin:
    _registries: Optional[Registries] = None
    _registry_find: Optional[str] = None  # the job that looks for studies in a folder
    _registry_filled: Optional[Set[str]] = None  # registries whose pending studies were asked for
    _registry_backed_up: FrozenSet[str] = frozenset()  # registries whose backup a worker of this viewer has made

    @property
    def registries(self: Any) -> Registries:
        """The saved registries. Made at the first use: a start reads none of them, and neither does this."""
        if self._registries is None:
            self._registries = Registries()
        return self._registries

    def _submit_registry(
        self: Any, action: str, paths: Sequence[Union[str, Path]], registry: Registry,
        studies: Sequence[Mapping[str, Any]] = (),
    ) -> str:
        in_record = not (registry.first or registry.given)
        request = RegistryRequest(
            job_id=f"registry-{action}-{uuid4().hex}", action=action, paths=[str(p) for p in paths],
            registry_file=registry.path, studies=[dict(s) for s in studies],
            named=in_record or seen_here(registry.path), backed_up=registry.path in self._registry_backed_up)
        self._registry_jobs[request.job_id] = (action, registry)
        self._worker.submit(request)
        return request.job_id

    def _say_registry(self: Any, text: str) -> None:
        if self._view is not None:
            self._view.registry_set_status(text)

    def registry_add_paths(self: Any, paths: Sequence[Union[str, Path]], registry: Registry) -> None:
        self._submit_registry("add", paths, registry)
        self._say_registry("Adding...")

    def registry_remove_paths(self: Any, paths: Sequence[Union[str, Path]], registry: Registry) -> None:
        self._submit_registry("remove", paths, registry)
        self._say_registry("Removing...")

    def registry_find_studies(self: Any, folder: Union[str, Path], registry: Registry) -> str:
        """Look for the studies in ``folder``; nothing is added. The view gets them by ``registry_found``."""
        self.registry_cancel_find()
        self._registry_find = self._submit_registry("find", [folder], registry)
        return self._registry_find

    def registry_cancel_find(self: Any) -> None:
        if self._registry_find is not None:
            self._registry_find = None
            self._worker.cancel_registry_find()

    def registry_add_found(self: Any, studies: Sequence[Mapping[str, Any]], registry: Registry, folder: str) -> None:
        """Add the chosen ones of the studies found in ``folder``; the worker reads the rest of their fields."""
        self.registry_cancel_find()
        self._submit_registry("choose", [folder], registry, studies)
        self._say_registry("Adding...")

    def registry_fill(self: Any, registry: Registry) -> None:
        """Read the studies that an earlier viewer added and did not read; once per registry."""
        asked = self._registry_filled = self._registry_filled or set()
        if registry.path not in asked and not any(a == "choose" for a, _r in self._registry_jobs.values()):
            asked.add(registry.path)
            self._submit_registry("fill", [], registry)

    def _note_backup(self: Any, answer: Union[RegistryProgress, RegistryResult]) -> None:
        """One backup per registry and run of the viewer, also when the worker is started anew."""
        registry = self._registry_jobs.get(answer.job_id, ("", None))[1]
        if answer.backed_up and registry is not None:
            self._registry_backed_up |= {registry.path}

    def _record_chosen_registry(self: Any) -> None:
        """The worker may have made the file of a launched registry chosen by hand: it is recorded now, in a thread.

        The Datasets window may be closed by then, so this does not wait for its next look.
        """
        if self.registries.waits_for_file:
            threading.Thread(target=self.registries.record_chosen, name="registry-record", daemon=True).start()

    def _on_registry_progress(self: Any, progress: RegistryProgress) -> None:
        self._note_backup(progress)
        if progress.added is not None:
            self._record_chosen_registry()
        if self._view is None:
            return
        if progress.added is not None:  # written; their fields come later
            action, registry = self._registry_jobs.get(progress.job_id, ("", None))
            if registry is not None:
                self._say_registry(_result_text(action, RegistryResult(progress.job_id, action, added=progress.added),
                                                registry.name))
            self._view.registry_refresh()
        elif progress.job_id == self._registry_find:
            self._view.registry_found(progress)

    def _on_registry_result(self: Any, result: RegistryResult) -> None:
        self._note_backup(result)
        action, registry = self._registry_jobs.pop(result.job_id, (result.action, None))
        if action == "find":
            if result.job_id == self._registry_find:
                self._registry_find = None
                if self._view is not None:
                    self._view.registry_found(result)
            return
        self._record_chosen_registry()
        if self._view is None:
            return
        if result.error or action in ("add", "remove"):
            self._say_registry(_result_text(action, result, "the list" if registry is None else registry.name))
        self._view.registry_refresh()

    def registry_open_path(self: Any, path: Path) -> bool:
        """Open a study; False when unsaved labels kept the present one."""
        return self.action_open_dataset(path)

    def registry_current_path(self: Any) -> Optional[Path]:
        return self.state.dataset.path
