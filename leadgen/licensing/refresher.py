"""Background heartbeat helper (plain thread; the UI wiring, e.g. a QTimer/callback, comes later)."""
from __future__ import annotations

import random
import threading

from .client import LicenseClient, LicenseStatus

RETRY_AFTER_FAILURE = 15 * 60


class BackgroundRefresher:
    """Calls client.refresh_safe() at start, then every client.check_interval() seconds (server-set, default 1 h,
    jittered +-10%; sooner after a network failure). `interval` overrides it (tests).

    on_status(status, error_code) is called from the worker thread; marshal to the UI thread yourself.
    """

    def __init__(self, client: LicenseClient, on_status=None, interval: float | None = None,
                 retry: float = RETRY_AFTER_FAILURE, jitter: float = 0.1):
        self.client, self.on_status = client, on_status
        self.interval, self.retry, self.jitter = interval, retry, jitter
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.last: tuple[LicenseStatus, str | None] | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="license-heartbeat", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout)

    def refresh_now(self) -> tuple[LicenseStatus, str | None]:
        res = self.client.refresh_safe()
        self.last = res
        if self.on_status:
            try:
                self.on_status(*res)
            except Exception:
                pass
        return res

    def _run(self) -> None:
        while not self._stop.is_set():
            _, err = self.refresh_now()
            base = self.interval if self.interval is not None else self.client.check_interval()
            wait = self.retry if err in ("network", "server_error", "rate_limited") else base
            wait *= 1 + random.uniform(-self.jitter, self.jitter)
            if self._stop.wait(wait):
                break
