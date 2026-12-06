"""WhatsApp engine manager (no Qt): spawns/monitors the Baileys sidecar and talks to it over local HTTP.

The sidecar (``leadgen/wa_engine/bridge.js``) is ONE Node process managing N WhatsApp sockets, one per account
id. It listens on 127.0.0.1 on a random port and requires a bearer token generated per launch (passed by
environment). It exits by itself when our stdin pipe closes, and we also kill its process tree on exit, so it can
never be left running when LeadGen is closed.

Everything here is plain Python + stdlib (urllib/http.client, subprocess, threading) so it is testable against a
fake HTTP bridge without Qt: see ``WaEngine.attach``.
"""
from __future__ import annotations

import atexit
import http.client
import io
import json
import logging
import os
import random
import secrets
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

from .. import paths

log = logging.getLogger(__name__)

NODE_HINT = ("Install Node.js 20 or newer from nodejs.org (or use the portable LeadGen build, which already "
             "includes it), then reopen LeadGen.")

# machine code -> plain-language text (shown to the user / stored as the queue item's error)
ERROR_TEXT = {
    "not_connected": "WhatsApp is not connected. Open Settings > WhatsApp and connect an account.",
    "not_on_whatsapp": "That number is not on WhatsApp.",
    "timeout": "WhatsApp did not answer in time. The message may or may not have been delivered - check the chat.",
    "rate_limited": "WhatsApp is limiting this account right now. Stop sending for a while and lower your daily volume.",
    "logged_out": "This WhatsApp account was logged out. Link it again with a QR code in Settings > WhatsApp.",
    "engine_missing": "The WhatsApp engine could not start. " + NODE_HINT,
    "engine_error": "The WhatsApp engine is not responding. It will be restarted automatically; try again.",
    "send_failed": "WhatsApp could not send this message.",
    "bad_number": "That is not a valid phone number.",
    "empty_message": "Type a message first.",
    "no_phone": "This lead has no phone number.",
    "cancelled": "Cancelled.",
    "account_cap": "This WhatsApp account reached its daily limit.",
    "no_account": "No WhatsApp account is set up yet. Add one in Settings > WhatsApp.",
}
# errors that mean "the channel itself is down", not "this one message failed": the runner should pause
CHANNEL_DOWN = frozenset({"not_connected", "logged_out", "engine_missing", "engine_error", "no_account"})

STATES = ("starting", "qr", "pairing", "connecting", "connected", "logged_out", "error")


def human(code: str | None) -> str:
    return ERROR_TEXT.get(code or "", code or "Something went wrong.")


class EngineError(Exception):
    """A failure talking to / starting the engine. ``code`` is a key of ERROR_TEXT (or a bridge error code)."""

    def __init__(self, code: str, message: str = "", status: int = 0) -> None:
        super().__init__(message or human(code))
        self.code = code
        self.status = status


class EngineMissing(EngineError):
    def __init__(self, message: str) -> None:
        super().__init__("engine_missing", message)


# ----------------------------------------------------------------------------------------------- locating
def engine_root() -> Path:
    """Folder holding bridge.js + node_modules."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "engine" / "wa_engine"
    return Path(__file__).resolve().parent.parent / "wa_engine"


def find_node() -> Path:
    """<app>/engine/node/node.exe (frozen) -> leadgen/wa_engine/node/node.exe -> $LEADGEN_NODE -> node on PATH."""
    cands: list[Path] = []
    exe = "node.exe" if os.name == "nt" else "node"
    if getattr(sys, "frozen", False):
        cands.append(Path(sys.executable).resolve().parent / "engine" / "node" / exe)
    cands.append(Path(__file__).resolve().parent.parent / "wa_engine" / "node" / exe)
    env = os.environ.get("LEADGEN_NODE")
    if env:
        cands.append(Path(env))
    for c in cands:
        if c.is_file():
            return c
    found = shutil.which("node")
    if found:
        return Path(found)
    raise EngineMissing("Node.js was not found. " + NODE_HINT)


# ----------------------------------------------------------------------------------------------- process utils
def kill_tree(proc: subprocess.Popen | None) -> None:
    """Terminate ``proc`` and everything it started. Never raises."""
    if proc is None or proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run([os.path.join(os.environ.get("SystemRoot", r"C:/Windows"), "System32", "taskkill.exe"),
                            "/PID", str(proc.pid), "/T", "/F"], capture_output=True, timeout=10,
                           creationflags=0x08000000)
        else:
            proc.kill()
        proc.wait(timeout=5)
    except Exception:  # noqa: BLE001
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass


def _kill_on_close_job(proc: subprocess.Popen) -> Any:
    """Windows: put the child in a Job Object that kills it when our process dies (even on a hard crash)."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.OpenProcess.restype = wintypes.HANDLE
        job = k32.CreateJobObjectW(None, None)
        if not job:
            return None

        class _Basic(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class _IO(ctypes.Structure):
            _fields_ = [(n, ctypes.c_uint64) for n in ("a", "b", "c", "d", "e", "f")]

        class _Ext(ctypes.Structure):
            _fields_ = [("Basic", _Basic), ("IO", _IO), ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]

        info = _Ext()
        info.Basic.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
            return None
        h = k32.OpenProcess(0x1F0FFF, False, proc.pid)
        if not h or not k32.AssignProcessToJobObject(job, h):
            return None
        k32.CloseHandle(h)
        return job  # keep the handle alive for the life of the process object
    except Exception:  # noqa: BLE001
        return None


# ----------------------------------------------------------------------------------------------- QR
def qr_png(data: str, scale: int = 8, border: int = 2, dark: str = "#000000", light: str = "#ffffff") -> bytes:
    """Crisp QR code PNG bytes for a raw WhatsApp QR string (pure python via ``segno``)."""
    import segno

    buf = io.BytesIO()
    segno.make(data, error="l").save(buf, kind="png", scale=scale, border=border, dark=dark, light=light)
    return buf.getvalue()


def qr_png_fit(data: str, target_px: int = 288, border: int = 2) -> bytes:
    """QR PNG whose modules are a whole number of pixels (crisp, never blurry) and about ``target_px`` wide."""
    import segno

    q = segno.make(data, error="l")
    modules = q.symbol_size(border=border)[0]
    buf = io.BytesIO()
    q.save(buf, kind="png", scale=max(1, target_px // modules), border=border)
    return buf.getvalue()


def qr_svg(data: str, scale: int = 6) -> str:
    import segno

    buf = io.BytesIO()
    segno.make(data, error="l").save(buf, kind="svg", scale=scale, border=2, xmldecl=False)
    return buf.getvalue().decode("utf-8")


# ----------------------------------------------------------------------------------------------- engine
class WaEngine:
    """Owns the sidecar process (or an attachment to an existing endpoint, for tests) and the HTTP client."""

    def __init__(self, node_path: str | Path | None = None, script: str | Path | None = None,
                 log_path: str | Path | None = None, startup_timeout: float = 25.0,
                 env: dict[str, str] | None = None) -> None:
        self._node_path = Path(node_path) if node_path else None
        self._script = Path(script) if script else None
        self._log_path = Path(log_path) if log_path else None
        self.startup_timeout = startup_timeout
        self._extra_env = dict(env or {})
        self._lock = threading.RLock()
        self._proc: subprocess.Popen | None = None
        self._job: Any = None
        self.port = 0
        self.token = ""
        self._external = False
        self._restarts = 0
        self._last_start = 0.0
        self._stopping = False
        atexit.register(self.stop)

    # ---- construction for tests / external endpoints
    @classmethod
    def attach(cls, port: int, token: str) -> "WaEngine":
        e = cls()
        e.port, e.token, e._external = int(port), token, True
        return e

    # ---- lifecycle
    def is_running(self) -> bool:
        if self._external:
            return True
        return self._proc is not None and self._proc.poll() is None and self.port > 0

    @property
    def pid(self) -> int:
        return self._proc.pid if self._proc is not None else 0

    def _resolve(self) -> tuple[Path, Path]:
        node = self._node_path or find_node()
        script = self._script or (engine_root() / "bridge.js")
        if not script.is_file():
            raise EngineMissing(f"The WhatsApp engine files are missing ({script}).")
        if self._script is None and not (script.parent / "node_modules").is_dir():
            raise EngineMissing("The WhatsApp engine is not installed (missing node_modules). "
                                "Run `npm ci --omit=dev` in leadgen/wa_engine, or use the portable build.")
        return node, script

    def start(self) -> None:
        """Spawn the sidecar if it is not running. Raises EngineMissing / EngineError."""
        with self._lock:
            if self.is_running():
                return
            self._stopping = False
            node, script = self._resolve()
            self.token = secrets.token_urlsafe(32)
            env = {**os.environ, "LEADGEN_WA_AUTH_ROOT": str(paths.wa_accounts_dir()), **self._extra_env,
                   "LEADGEN_WA_TOKEN": self.token, "NODE_NO_WARNINGS": "1"}
            flags = 0x08000000 | 0x00000200 if os.name == "nt" else 0  # no console window, own process group
            try:
                proc = subprocess.Popen([str(node), str(script)], cwd=str(script.parent), env=env,
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                        creationflags=flags)
            except OSError as e:
                raise EngineMissing(f"Could not start Node.js ({e}). {NODE_HINT}") from e
            self._proc = proc
            self._job = _kill_on_close_job(proc)
            self._start_log_thread(proc)
            port = self._await_port(proc)
            self.port = port
            self._last_start = time.monotonic()
            log.info("WhatsApp engine started (pid %s, port %s)", proc.pid, port)

    def _start_log_thread(self, proc: subprocess.Popen) -> None:
        path = self._log_path or (paths.logs_dir() / "wa_engine.log")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists() and path.stat().st_size > 2_000_000:
                path.replace(path.with_suffix(".log.1"))
        except OSError:
            pass

        def pump() -> None:
            try:
                with open(path, "ab") as fh:
                    for line in iter(proc.stderr.readline, b""):
                        fh.write(line)
                        fh.flush()
            except Exception:  # noqa: BLE001
                pass

        threading.Thread(target=pump, name="wa-engine-log", daemon=True).start()

    def _await_port(self, proc: subprocess.Popen) -> int:
        result: list[Any] = []
        done = threading.Event()

        def read() -> None:
            try:
                line = proc.stdout.readline()
                result.append(line)
            finally:
                done.set()
            try:  # keep draining so the pipe never fills
                for _ in iter(proc.stdout.readline, b""):
                    pass
            except Exception:  # noqa: BLE001
                pass

        threading.Thread(target=read, name="wa-engine-out", daemon=True).start()
        if not done.wait(self.startup_timeout) or not result or not result[0]:
            kill_tree(proc)
            self._proc = None
            raise EngineError("engine_error", "The WhatsApp engine did not start in time (see data/logs/wa_engine.log).")
        try:
            msg = json.loads(result[0].decode("utf-8", "replace"))
            if msg.get("event") != "listening":
                raise ValueError(msg)
            return int(msg["port"])
        except (ValueError, KeyError, TypeError) as e:
            kill_tree(proc)
            self._proc = None
            raise EngineError("engine_error", f"The WhatsApp engine sent an unexpected startup message: {e}") from e

    def ensure_running(self) -> None:
        """Start (or restart, with a small backoff) the sidecar."""
        if self.is_running():
            return
        with self._lock:
            if self.is_running():
                return
            if self._proc is not None:      # it died
                self._restarts += 1
                wait = min(10.0, 0.5 * self._restarts) - (time.monotonic() - self._last_start)
                if wait > 0 and self._restarts > 1:
                    time.sleep(min(wait, 5.0))
                self._proc = None
            self.start()

    def stop(self, grace: float = 2.0) -> None:
        """Ask the sidecar to exit (close stdin), then kill the tree. Idempotent; safe at interpreter exit."""
        with self._lock:
            self._stopping = True
            proc, self._proc = self._proc, None
            self.port = 0 if not self._external else self.port
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            proc.wait(timeout=grace)
        except Exception:  # noqa: BLE001
            pass
        kill_tree(proc)

    # ---- HTTP
    def request(self, method: str, path: str, body: dict | None = None, timeout: float = 15.0,
                autostart: bool = True) -> dict:
        if autostart and not self._external:
            self.ensure_running()
        if not self.port:
            raise EngineError("engine_error", "The WhatsApp engine is not running.")
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Authorization": f"Bearer {self.token}", "Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            conn.request(method, path, body=data, headers=headers)
            resp = conn.getresponse()
            raw = resp.read()
        except TimeoutError as e:
            raise EngineError("timeout") from e
        except OSError as e:
            if "timed out" in str(e).lower():
                raise EngineError("timeout") from e
            raise EngineError("engine_error", f"Cannot reach the WhatsApp engine ({e}).") from e
        finally:
            conn.close()
        try:
            payload = json.loads(raw.decode("utf-8")) if raw else {}
        except ValueError as e:
            raise EngineError("engine_error", "The WhatsApp engine sent an unreadable answer.") from e
        if resp.status >= 400:
            code = str(payload.get("error") or "engine_error")
            raise EngineError(code, str(payload.get("message") or human(code)), resp.status)
        return payload

    # ---- endpoints
    def health(self, timeout: float = 5.0) -> dict:
        return self.request("GET", "/health", timeout=timeout, autostart=False)

    def list_accounts(self) -> list[dict]:
        return self.request("GET", "/accounts", timeout=8, autostart=False).get("accounts", [])

    def connect(self, account_id: int | str, auth_dir: str | Path, fetch_version: bool = False,
                version_fallback: bool = False) -> dict:
        """Start / resume an account's socket.

        PRIVACY: the engine presents its PINNED WhatsApp Web version and only looks up a newer one (web.whatsapp.com) when WhatsApp rejects it.
        ``fetch_version`` = the user explicitly allowed ONE lookup of the current version number now;
        ``version_fallback`` = the user opted in to doing that automatically if WhatsApp rejects the pinned one."""
        body: dict[str, Any] = {"authDir": str(auth_dir)}
        if fetch_version:
            body["fetchVersion"] = True
        if version_fallback:
            body["versionFallback"] = "auto"
        return self.request("POST", f"/accounts/{account_id}/connect", body, timeout=15)

    def status(self, account_id: int | str) -> dict:
        return self.request("GET", f"/accounts/{account_id}/status", timeout=8)

    def pair_code(self, account_id: int | str, phone: str) -> str:
        return str(self.request("POST", f"/accounts/{account_id}/pair-code", {"phone": phone}, timeout=45)["code"])

    def logout(self, account_id: int | str, auth_dir: str | Path | None = None) -> dict:
        body = {"authDir": str(auth_dir)} if auth_dir else {}
        return self.request("POST", f"/accounts/{account_id}/logout", body, timeout=20)

    def disconnect(self, account_id: int | str) -> dict:
        return self.request("POST", f"/accounts/{account_id}/disconnect", {}, timeout=10)

    def check(self, account_id: int | str, numbers: Sequence[str], timeout: float = 25.0) -> list[dict]:
        return self.request("POST", f"/accounts/{account_id}/check", {"numbers": list(numbers)},
                            timeout=timeout).get("results", [])

    def send(self, account_id: int | str, to: str, text: str, typing_ms: int = 0, timeout: float = 75.0) -> dict:
        """POST /send. Returns the bridge's answer dict ({ok, messageId, ack} or {ok: False, error})."""
        return self.request("POST", f"/accounts/{account_id}/send",
                            {"to": to, "text": text, "typingMs": int(typing_ms)}, timeout=timeout)

    def receipt(self, account_id: int | str, message_id: str) -> dict:
        return self.request("GET", f"/accounts/{account_id}/receipt/{message_id}", timeout=8)

    def inbox(self, account_id: int | str, since: int = 0) -> dict:
        return self.request("GET", f"/accounts/{account_id}/inbox?since={int(since)}", timeout=8)


# ----------------------------------------------------------------------------------------------- number check
def verify_numbers(engine: WaEngine, account_id: int | str, phones: Iterable[str], batch: int = 50,
                   progress: Callable[[int, int], None] | None = None) -> dict[str, bool | None]:
    """Which numbers are on WhatsApp? {phone_norm: True/False, or None if the check itself failed}.

    Runs in batches through a connected account (``POST /check``). Safe to call from a worker thread.
    """
    nums = [p for p in dict.fromkeys(str(p) for p in phones) if p]
    out: dict[str, bool | None] = {}
    for i in range(0, len(nums), max(1, batch)):
        chunk = nums[i:i + batch]
        try:
            res = engine.check(account_id, chunk)
            seen = {r.get("number"): bool(r.get("exists")) for r in res}
            for n in chunk:
                out[n] = seen.get(n)
        except EngineError as e:
            if e.code in ("not_connected", "engine_missing"):
                raise
            for n in chunk:
                out[n] = None
        if progress:
            progress(min(i + batch, len(nums)), len(nums))
    return out


# ----------------------------------------------------------------------------------------------- sending
@dataclass
class SendResult:
    ok: bool
    error: str | None = None           # machine code (key of ERROR_TEXT) when not ok
    message_id: str = ""
    ack: str = ""
    account_id: int | str = ""
    steps: list[str] = field(default_factory=list)
    timings: dict[str, int] = field(default_factory=dict)   # check_ms / typing_ms / send_ms (send+ack) / total_ms

    @property
    def text(self) -> str | None:
        return None if self.ok else human(self.error)


TYPING_MODES = ("off", "fast", "natural")
TYPING_MODE_KEY = "wa.typing_mode"
DEFAULT_TYPING_MODE = "natural"      # campaigns / scheduled runs; test messages use "off" unless asked otherwise
TYPING_MODE_TEXT = {
    "off": "Off - instant send (fastest; least human-like)",
    "fast": "Fast - about 1 second of typing",
    "natural": "Natural - typing time follows message length (safest for bulk)",
}


def normalize_typing_mode(mode: str | None) -> str:
    m = (mode or "").strip().lower()
    return m if m in TYPING_MODES else DEFAULT_TYPING_MODE


def typing_delay_ms(text: str, rng: random.Random | None = None, lo: int = 700, hi: int = 8000,
                    mode: str = "natural") -> int:
    """'typing...' time shown before a message is sent.

    off: 0 (instant). fast: 0.6-1.5 s whatever the length. natural: a short think + ~35-60 ms per character,
    randomized and bounded to ``lo``..``hi`` (the original behaviour)."""
    r = rng or random
    mode = normalize_typing_mode(mode)
    if mode == "off":
        return 0
    if mode == "fast":
        return int(r.uniform(600, 1500))
    ms = r.uniform(400, 1100) + len(text or "") * r.uniform(35, 60)
    return int(max(lo, min(hi, ms)))


def send_flow(engine: WaEngine, account_id: int | str, phone: str, text: str, *,
              rng: random.Random | None = None, check_first: bool = True, connect_grace_s: float = 0.0,
              cancel: threading.Event | None = None, on_step: Callable[[str], None] | None = None,
              max_typing_ms: int = 8000, send_timeout: float = 75.0,
              sleep: Callable[[float], None] = time.sleep, typing_mode: str = DEFAULT_TYPING_MODE) -> SendResult:
    """The whole outbound flow for one message: connected? -> on WhatsApp? -> type -> send -> ack.

    Never raises for expected failures; returns SendResult with a machine ``error`` code.
    """
    res = SendResult(False)
    t_start = time.monotonic()

    def ms_since(t: float) -> int:
        return int((time.monotonic() - t) * 1000)

    def step(name: str) -> None:
        res.steps.append(name)
        if on_step:
            try:
                on_step(name)
            except Exception:  # noqa: BLE001
                pass

    def cancelled() -> bool:
        return bool(cancel and cancel.is_set())

    if not phone:
        res.error = "no_phone"
        return res
    if not (text or "").strip():
        res.error = "empty_message"
        return res
    try:
        st = engine.status(account_id)
        deadline = time.monotonic() + connect_grace_s
        while st.get("state") in ("starting", "connecting") and time.monotonic() < deadline and not cancelled():
            sleep(0.25)
            st = engine.status(account_id)
        state = st.get("state")
        if state != "connected":
            res.error = "logged_out" if state == "logged_out" else "not_connected"
            return res
        if cancelled():
            res.error = "cancelled"
            return res
        if check_first:
            step("check")
            t_check = time.monotonic()
            try:
                found = engine.check(account_id, [phone])
                if found and not found[0].get("exists"):
                    res.error = "not_on_whatsapp"
                    return res
                if not found:
                    res.error = "not_on_whatsapp"
                    return res
            except EngineError as e:
                if e.code == "not_connected":
                    res.error = "not_connected"
                    return res
                log.info("number check failed (%s); sending anyway", e.code)   # a failed check must not block sends
            finally:
                res.timings["check_ms"] = ms_since(t_check)
        if cancelled():
            res.error = "cancelled"
            return res
        step("typing")
        typing = min(max_typing_ms, typing_delay_ms(text, rng, mode=typing_mode))
        step("sending")
        t_send = time.monotonic()
        try:
            ans = engine.send(account_id, phone, text, typing_ms=typing, timeout=send_timeout + typing / 1000.0)
        finally:
            total_send = ms_since(t_send)
            res.timings["typing_ms"] = typing
            res.timings["send_ms"] = max(0, total_send - typing)     # network + server ack, without the typing pause
        res.message_id = str(ans.get("messageId") or "")
        res.ack = str(ans.get("ack") or "")
        if ans.get("ok"):
            res.ok = True
            step("sent")
        else:
            res.error = str(ans.get("error") or "send_failed")
        return res
    except EngineMissing:
        res.error = "engine_missing"
    except EngineError as e:
        res.error = e.code if e.code in ERROR_TEXT else ("not_connected" if e.code == "not_connected" else "send_failed")
        if e.code == "bad_number":
            res.error = "bad_number"
    finally:
        res.timings["total_ms"] = ms_since(t_start)
    return res


def wait_delivery(engine: WaEngine, account_id: int | str, message_id: str, timeout: float = 8.0,
                  poll: float = 0.5, cancel: threading.Event | None = None) -> str:
    """Poll the receipt until delivered/read (or timeout). Returns the last status seen."""
    end = time.monotonic() + timeout
    last = "sent"
    while time.monotonic() < end and not (cancel and cancel.is_set()):
        try:
            last = engine.receipt(account_id, message_id).get("status", last)
        except EngineError:
            break
        if last in ("delivered", "read", "error"):
            break
        time.sleep(poll)
    return last
