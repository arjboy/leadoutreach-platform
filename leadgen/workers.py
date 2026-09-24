"""QThread wrappers. Nothing slow ever runs on the UI thread.

``Worker`` is a base class with the standard signal set and cancel/pause plumbing.
``FnWorker`` runs any callable. ``ScrapeWorker`` drives ``services.scraper.MapsScraper``.
"""
from __future__ import annotations

import threading
import traceback
from typing import Any, Callable

from PySide6.QtCore import QThread, Signal


class Cancelled(Exception):
    """Raised inside a worker body when cancel() was requested."""


class Worker(QThread):
    progress = Signal(int, int, str)   # done, total, phase
    log = Signal(str)
    result = Signal(object)
    error = Signal(str)
    # QThread.finished is emitted after run() returns (success, error or cancel)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._cancel = threading.Event()
        self._running = threading.Event()
        self._running.set()

    # ---- control (UI thread) ----
    def cancel(self) -> None:
        self._cancel.set()
        self._running.set()

    def pause(self) -> None:
        self._running.clear()

    def resume(self) -> None:
        self._running.set()

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    @property
    def paused(self) -> bool:
        return not self._running.is_set()

    # ---- helpers (worker thread) ----
    def checkpoint(self) -> None:
        """Block while paused; raise Cancelled if cancelled."""
        while not self._running.is_set() and not self._cancel.is_set():
            self._running.wait(0.1)
        if self._cancel.is_set():
            raise Cancelled()

    def work(self) -> Any:  # override
        raise NotImplementedError

    def run(self) -> None:
        try:
            out = self.work()
        except Cancelled:
            self.result.emit({"cancelled": True})
        except Exception as exc:  # surfaced to the UI as a toast / inline error
            self.log.emit(traceback.format_exc())
            self.error.emit(str(exc) or exc.__class__.__name__)
        else:
            self.result.emit(out)


class FnWorker(Worker):
    """Run ``fn(*args, **kwargs)`` off the UI thread.

    If ``pass_worker`` is true the worker is passed as keyword ``worker`` so the body can
    call ``worker.checkpoint()`` / ``worker.progress.emit(...)``.
    """

    def __init__(self, fn: Callable[..., Any], *args: Any, pass_worker: bool = False, parent=None,
                 **kwargs: Any) -> None:
        super().__init__(parent)
        self._fn, self._args, self._kwargs = fn, args, kwargs
        self._pass_worker = pass_worker

    def work(self) -> Any:
        if self._pass_worker:
            return self._fn(*self._args, worker=self, **self._kwargs)
        return self._fn(*self._args, **self._kwargs)


def scraper_available() -> tuple[bool, str]:
    try:
        import importlib

        importlib.import_module("leadgen.services.scraper")
    except ImportError as exc:
        return False, str(exc)
    return True, ""


class ScrapeWorker(Worker):
    lead = Signal(int, str, bool)  # lead_id, name, is_new

    def __init__(self, repo, niches: list[str], cities: list[str], *, headless: bool = True,
                 max_per_query: int | None = None, min_rating: float | None = None,
                 skip_no_phone: bool = False, default_cc: str = "91", score_threshold: float = 4.0,
                 delay: tuple[float, float] = (2.0, 4.0), scraper_factory: Callable[..., Any] | None = None,
                 project_id: int | None = None, parent=None) -> None:
        super().__init__(parent)
        self.repo = repo
        self.niches, self.cities = list(niches), list(cities)
        self.opts = {"max_per_query": max_per_query, "min_rating": min_rating, "skip_no_phone": skip_no_phone}
        self.ctor = {"headless": headless, "delay": delay, "default_cc": default_cc,
                     "score_threshold": score_threshold}
        if project_id is not None:
            self.ctor["project_id"] = int(project_id)   # searches save into this project
        self._factory = scraper_factory
        self._scraper = None
        self._lock = threading.Lock()

    def _make(self):
        if self._factory is not None:
            return self._factory
        from .services.scraper import MapsScraper
        return MapsScraper

    def cancel(self) -> None:
        super().cancel()
        with self._lock:
            if self._scraper is not None:
                self._scraper.cancel()

    def pause(self) -> None:
        super().pause()
        with self._lock:
            if self._scraper is not None:
                self._scraper.pause()

    def resume(self) -> None:
        super().resume()
        with self._lock:
            if self._scraper is not None:
                self._scraper.resume()

    def work(self) -> Any:
        cls = self._make()
        scraper = cls(
            self.repo, **self.ctor,
            on_log=self.log.emit,
            on_progress=lambda d, t, ph: self.progress.emit(int(d), int(t), str(ph)),
            on_lead=lambda i, n, new: self.lead.emit(int(i), str(n), bool(new)),
        )
        with self._lock:
            self._scraper = scraper
            if self._cancel.is_set():
                scraper.cancel()
            elif not self._running.is_set():
                scraper.pause()
        return scraper.run(self.niches, self.cities, **self.opts)
