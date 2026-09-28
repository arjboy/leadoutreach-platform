"""Shared services handed to every page factory."""
from __future__ import annotations

import json
from typing import Any, Callable

from PySide6.QtCore import QObject, Signal

from ..workers import FnWorker, Worker
from .plan import PlanState


class AppContext(QObject):
    navigateRequested = Signal(str, object)   # page key, payload dict
    leadsChanged = Signal()                   # any page that mutates leads emits this
    settingsChanged = Signal(str)             # key
    activeProjectChanged = Signal(object)     # project id, or None for "All projects"
    projectsChanged = Signal()                # projects created / edited / archived / deleted / counts changed

    def __init__(self, repo, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.repo = repo
        self.window = None
        self.toasts = None
        self._workers: set[Worker] = set()
        self._known_active: int | None = self.active_project_id
        self.plan = PlanState(self)              # plan limits / locked features / usage meters (ui/plan.py)

    # ---- navigation / feedback ----
    def navigate(self, key: str, **payload: Any) -> None:
        self.navigateRequested.emit(key, payload)

    def toast(self, message: str, kind: str = "info", action: tuple[str, Callable[[], None]] | None = None,
              timeout: int = 3500) -> None:
        if self.toasts is not None:
            self.toasts.show_toast(message, kind, action=action, timeout=timeout)

    # ---- settings ----
    def setting(self, key: str, default: str | None = None) -> str | None:
        return self.repo.get_setting(key, default)

    def set_setting(self, key: str, value: Any) -> None:
        self.repo.set_setting(key, value)
        self.settingsChanged.emit(key)

    def json_setting(self, key: str, default: Any = None) -> Any:
        raw = self.repo.get_setting(key)
        if not raw:
            return default
        try:
            return json.loads(raw)
        except ValueError:
            return default

    def set_json_setting(self, key: str, value: Any) -> None:
        self.set_setting(key, json.dumps(value))

    @property
    def country_code(self) -> str:
        return self.setting("default_country_code", "91") or "91"

    # ---- projects ----
    @property
    def active_project_id(self) -> int | None:
        """The active project, or None ("All projects"). A deleted/archived active project falls back to None."""
        pid = self.repo.get_active_project_id()
        if pid is None:
            return None
        row = self.repo.get_project(pid)
        if row is None or row["status"] != "active":
            try:
                self.repo.set_active_project_id(None)
            except Exception:
                pass
            return None
        return pid

    def active_project(self):
        pid = self.active_project_id
        return self.repo.get_project(pid) if pid is not None else None

    def set_active_project(self, project_id: int | None) -> None:
        """Persist the active project and refresh every page (no restart needed)."""
        self.repo.set_active_project_id(project_id)
        self._sync_active()

    def _sync_active(self) -> bool:
        after = self.active_project_id
        if after == self._known_active:
            return False
        self._known_active = after
        self.activeProjectChanged.emit(after)
        self.leadsChanged.emit()
        return True

    def projects_changed(self) -> None:
        """Call after any project mutation. Reconciles the active project (deleted/archived -> All projects)."""
        self._sync_active()
        self.projectsChanged.emit()

    # ---- background work ----
    def run(self, fn: Callable[..., Any], *args: Any, on_result: Callable[[Any], None] | None = None,
            on_error: Callable[[str], None] | None = None, pass_worker: bool = False, **kwargs: Any) -> FnWorker:
        w = FnWorker(fn, *args, pass_worker=pass_worker, **kwargs)
        self.start(w, on_result=on_result, on_error=on_error)
        return w

    def start(self, w: Worker, on_result: Callable[[Any], None] | None = None,
              on_error: Callable[[str], None] | None = None) -> Worker:
        if on_result:
            w.result.connect(on_result)
        w.error.connect(on_error or (lambda msg: self.toast(msg, "danger")))
        self._workers.add(w)
        w.finished.connect(lambda: self._workers.discard(w))
        w.finished.connect(w.deleteLater)
        w.start()
        return w

    def wait_all(self, ms: int = 5000) -> None:
        for w in list(self._workers):
            w.cancel()
            w.wait(ms)
