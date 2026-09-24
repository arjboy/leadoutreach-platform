"""A stdlib HTTP test double that mimics the wa_engine bridge endpoints (no Node, no network)."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

from leadgen.services.wa_baileys import WaEngine

TOKEN = "test-token"


class FakeBridge:
    def __init__(self, token: str = TOKEN) -> None:
        self.token = token
        self.accounts: dict[str, dict] = {}
        self.requests: list[tuple[str, str, dict]] = []
        self.not_on_whatsapp: set[str] = set()
        self.check_error: str | None = None
        self.send_answer: dict | None = None     # override the /send answer
        self.send_delay = 0.0
        self.sent: list[dict] = []
        self.receipts: dict[str, str] = {}
        self.inbox: list[dict] = []
        bridge = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a) -> None:  # noqa: D401
                pass

            def _reply(self, status: int, obj: dict) -> None:
                data = json.dumps(obj).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _handle(self, method: str) -> None:
                if self.headers.get("Authorization") != f"Bearer {bridge.token}":
                    return self._reply(401, {"ok": False, "error": "unauthorized"})
                u = urlparse(self.path)
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}") if n else {}
                bridge.requests.append((method, u.path, body))
                self._reply(*bridge.route(method, u.path, parse_qs(u.query), body))

            def do_GET(self) -> None:  # noqa: N802
                self._handle("GET")

            def do_POST(self) -> None:  # noqa: N802
                self._handle("POST")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def engine(self) -> WaEngine:
        return WaEngine.attach(self.port, self.token)

    def acct(self, aid: str) -> dict:
        return self.accounts.setdefault(aid, {"id": aid, "state": "logged_out", "qr": None, "phone": "", "name": "",
                                              "detail": "", "pairCode": None, "hasAuth": False})

    def set_state(self, aid: str, state: str, **kw) -> None:
        a = self.acct(aid)
        a.update(state=state, **kw)

    def route(self, method: str, path: str, q: dict, body: dict) -> tuple[int, dict]:
        if path == "/health":
            return 200, {"ok": True, "pid": 1, "rss": 1}
        if path == "/accounts":
            return 200, {"ok": True, "accounts": list(self.accounts.values())}
        parts = path.strip("/").split("/")
        if len(parts) < 3 or parts[0] != "accounts":
            return 404, {"ok": False, "error": "not_found"}
        aid, action = parts[1], parts[2]
        a = self.acct(aid)
        if action == "connect":
            a.update(state="qr", qr="2@fake-qr-string,abc,def", hasAuth=True, versionOutdated=False)
            return 200, {"ok": True, **a}
        if action == "status":
            return 200, {"ok": True, **a}
        if action in ("disconnect", "logout"):
            a.update(state="logged_out", qr=None, phone="", hasAuth=False)
            return 200, {"ok": True, **a}
        if action == "pair-code":
            a.update(state="pairing", pairCode="ABCD-EFGH")
            return 200, {"ok": True, "code": "ABCD-EFGH"}
        if action == "receipt":
            return 200, {"ok": True, "messageId": parts[3], "status": self.receipts.get(parts[3], "sent")}
        if action == "inbox":
            since = int((q.get("since") or ["0"])[0])
            return 200, {"ok": True, "items": [i for i in self.inbox if i["seq"] > since], "next": len(self.inbox)}
        if a["state"] != "connected":
            return 409, {"ok": False, "error": "not_connected", "message": "WhatsApp is not connected."}
        if action == "check":
            if self.check_error:
                return 500, {"ok": False, "error": self.check_error}
            return 200, {"ok": True, "results": [
                {"number": x, "exists": x not in self.not_on_whatsapp, "jid": f"{x}@s.whatsapp.net"}
                for x in body.get("numbers", [])]}
        if action == "send":
            if self.send_delay:
                import time
                time.sleep(self.send_delay)
            if self.send_answer is not None:
                return 200, self.send_answer
            mid = f"MSG{len(self.sent) + 1}"
            self.sent.append({"to": body.get("to"), "text": body.get("text"), "typingMs": body.get("typingMs"),
                              "account": aid})
            return 200, {"ok": True, "messageId": mid, "ack": "sent"}
        return 404, {"ok": False, "error": "not_found"}
