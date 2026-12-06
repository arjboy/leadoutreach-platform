"""Privacy audit: every outbound network client in the source must be on the allow-list AND described in
docs/PRIVACY.md. A new, undisclosed call fails this test (add a row to docs/PRIVACY.md and to ALLOWED below)."""
import os
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "leadgen"
PRIVACY_RAW = (ROOT / "docs" / "PRIVACY.md").read_text(encoding="utf-8")
PRIVACY = re.sub(r"\s*\n>?\s*", " ", PRIVACY_RAW)      # unwrap the line-wrapped promise for phrase checks
SKIP_PARTS = {"node_modules", "__pycache__", "licensing"}       # licensing/ is audited separately (dormant)

# name -> regex that finds a network client in Python source
PY_PATTERNS = {
    "requests": r"^\s*(?:import|from)\s+requests\b|\brequests\.(?:get|post|put|delete|Session|request)\b",
    "urllib.request": r"urllib\.request|\burlopen\s*\(",
    "http.client": r"^\s*(?:import|from)\s+http\.client\b|\bHTTPS?Connection\b",
    "socket": r"^\s*(?:import|from)\s+socket\b|\bsocket\.(?:socket|create_connection)\b",
    "smtp": r"^\s*(?:import|from)\s+(?:smtplib|imaplib|poplib|ftplib|telnetlib)\b|\bSMTP(?:_SSL)?\s*\(",
    "selenium": r"^\s*(?:from|import)\s+selenium\b|\bwebdriver\.",
    "google-clients": r"googleapiclient|google_auth_oauthlib|google\.auth|google\.oauth2|run_local_server",
    "other-http": r"^\s*(?:import|from)\s+(?:httpx|aiohttp|urllib3|pycurl|websockets?|xmlrpc|paramiko)\b",
    "qt-network": r"QNetworkAccessManager|QNetworkRequest|QTcpSocket|QUdpSocket|QSslSocket|QtNetwork|QWebEngine",
    "qt-websocket": r"QtWebSockets|QWebSocket",
    "browser-launch": r"\bwebbrowser\.|QDesktopServices\.openUrl\(\s*QUrl\(\s*(?!.*fromLocalFile)",
}
JS_PATTERNS = {
    "node-outbound": r"\bfetch\s*\(|from\s+'node:https'|require\(['\"]https['\"]\)|\bXMLHttpRequest\b|\bWebSocket\b"
                     r"|\bdgram\b|net\.connect|https?\.request|https?\.get|from\s+'node:net'|from\s+'node:tls'",
    "baileys-version-lookup": r"fetchLatestBaileysVersion\s*\(",
    "baileys-socket": r"\bmakeWASocket\s*\(",
    "node-listen": r"\.listen\s*\(",
}

# pattern -> {relative file -> what PRIVACY.md calls it}. Every file must be named in PRIVACY.md.
ALLOWED_PY = {
    "requests": {"leadgen/services/email_auth.py": "5", "leadgen/services/netguard.py": "7",
                 "leadgen/services/ai_providers.py": "10"},
    "urllib.request": {},
    "http.client": {"leadgen/services/wa_baileys.py": "loopback", "leadgen/services/netguard.py": "7"},
    "socket": {"leadgen/services/email_auth.py": "6", "leadgen/services/email_sender.py": "6",
               "leadgen/services/netguard.py": "7"},
    "smtp": {"leadgen/services/email_auth.py": "6", "leadgen/services/email_sender.py": "6"},
    "selenium": {"leadgen/services/scraper.py": "1"},
    "google-clients": {"leadgen/services/email_auth.py": "5", "leadgen/services/email_sender.py": "5"},
    "other-http": {"leadgen/services/netguard.py": "7"},
    "qt-network": {"leadgen/services/live_announcements.py": "9"},      # QNetworkRequest: the handshake header
    "qt-websocket": {"leadgen/services/live_announcements.py": "9"},
    "browser-launch": {"leadgen/ui/pages/lead_detail.py": "8", "leadgen/ui/announcements.py": "8"},
}
ALLOWED_JS = {
    "node-outbound": {"leadgen/wa_engine/bridge.js": "4"},   # fetch(web.whatsapp.com/sw.js): version fallback only
    "baileys-version-lookup": {"leadgen/wa_engine/bridge.js": "4"},
    "baileys-socket": {"leadgen/wa_engine/bridge.js": "3"},
    "node-listen": {"leadgen/wa_engine/bridge.js": "loopback"},
}
# hosts that may appear in source (as strings): what they are for
ALLOWED_HOSTS = {
    "www.google.com": "Maps search URL / Chrome install hint (row 1)",
    "oauth2.googleapis.com": "Google token endpoint (row 5)",
    "www.googleapis.com": "Gmail scope names + userinfo (row 5)",
    "127.0.0.1": "loopback sidecar (local only)",
    "web.whatsapp.com": "WhatsApp Web version lookup, only when WhatsApp rejects the pinned version (row 4)",
    "maps.google.com": "sample data generator (devtools, never fetched)",
    "www.instagram.com": "profile link built from a handle (row 8, never fetched)",
    "wa.me": "click-to-chat link built for the user's browser (row 8)",
    "www.w3.org": "XML namespace in SVG markup, not a request",
    "api.openai.com": "BYOK AI provider default endpoint (row 10, Settings > AI Providers)",
    "api.anthropic.com": "BYOK AI provider default endpoint (row 10, Settings > AI Providers)",
    "generativelanguage.googleapis.com": "BYOK AI provider default endpoint (row 10, Settings > AI Providers)",
    "openrouter.ai": "BYOK AI provider default endpoint (row 10, Settings > AI Providers)",
    "leadoutreach.app": "OpenRouter HTTP-Referer header value only, never fetched (row 10)",
    "localhost": "BYOK custom/local provider endpoint, e.g. Ollama/LM Studio (row 10)",
}
_VENDORS = (r"sentry|posthog|mixpanel|segment|amplitude|google-analytics|googletagmanager|crashlytics|bugsnag|"
            r"datadog|newrelic|rollbar|appinsights|plausible|hotjar|opentelemetry")
TELEMETRY_WORDS = re.compile(
    r"(?:^\s*(?:import|from)\s+(?:" + _VENDORS + r")\w*\b)|(?:require\(['\"](?:" + _VENDORS + r")\w*)"
    r"|(?:https?://[^\s'\"]*(?:" + _VENDORS + r"))|\btelemetry\b|phone[_ ]home|\bcrash[_ ]?report", re.I)


def _files(suffixes):
    for p in PKG.rglob("*"):
        if p.suffix in suffixes and not (set(p.relative_to(ROOT).parts) & SKIP_PARTS):
            yield p


def _rel(p):
    return p.relative_to(ROOT).as_posix()


def _scan(patterns, suffixes):
    found = {name: {} for name in patterns}
    for p in _files(suffixes):
        text = p.read_text(encoding="utf-8", errors="ignore")
        for name, rx in patterns.items():
            hits = [i for i, line in enumerate(text.splitlines(), 1) if re.search(rx, line)]
            if hits:
                found[name][_rel(p)] = hits
    return found


def test_no_undisclosed_python_network_clients():
    found = _scan(PY_PATTERNS, {".py"})
    bad = {(n, f): lines for n, files in found.items() for f, lines in files.items() if f not in ALLOWED_PY[n]}
    assert not bad, ("Undisclosed network client code. Add it to docs/PRIVACY.md and to ALLOWED_PY in this test: "
                     + repr(bad))


def test_no_undisclosed_node_network_clients():
    found = _scan(JS_PATTERNS, {".js", ".mjs"})
    bad = {(n, f): lines for n, files in found.items() for f, lines in files.items() if f not in ALLOWED_JS[n]}
    assert not bad, "Undisclosed node network code (docs/PRIVACY.md + ALLOWED_JS): " + repr(bad)


def test_allow_list_is_not_stale_and_every_entry_is_documented():
    py, js = _scan(PY_PATTERNS, {".py"}), _scan(JS_PATTERNS, {".js", ".mjs"})
    for table, found in ((ALLOWED_PY, py), (ALLOWED_JS, js)):
        for name, files in table.items():
            for f, row in files.items():
                assert f in found[name], f"{f} no longer has '{name}' code: remove it from the allow-list and PRIVACY.md"
                assert f in PRIVACY, f"{f} is allowed for '{name}' but is not named in docs/PRIVACY.md"


def test_hard_coded_hosts_are_allow_listed():
    hosts = {}
    for p in _files({".py", ".js", ".mjs"}):
        for i, line in enumerate(p.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
            for m in re.finditer(r"https?://([A-Za-z0-9.\-]+)", line):
                hosts.setdefault(m.group(1), []).append(f"{_rel(p)}:{i}")
    unknown = {h: v for h, v in hosts.items() if h not in ALLOWED_HOSTS}
    assert not unknown, "Hard-coded host(s) not in docs/PRIVACY.md / ALLOWED_HOSTS: " + repr(unknown)


def test_no_telemetry_crash_reporting_or_update_check_code():
    hits = {}
    for p in _files({".py", ".js", ".mjs"}):
        for i, line in enumerate(p.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
            if TELEMETRY_WORDS.search(line) and "no telemetry" not in line.lower() and "SE_AVOID_STATS" not in line:
                hits.setdefault(_rel(p), []).append(f"{i}: {line.strip()[:90]}")
    assert not hits, "telemetry / crash-reporting vocabulary found: " + repr(hits)
    # no update check: nothing compares versions against a remote source
    for p in _files({".py"}):
        text = p.read_text(encoding="utf-8", errors="ignore")
        assert not re.search(r"check_for_update|latest_version|releases/latest|auto_?update", text, re.I), _rel(p)


def test_licensing_is_wired_only_through_the_startup_gate_and_disclosed():
    """The license client contacts a server (activation, ~6-hourly refresh, optional usage counters). The ONLY
    importer allowed is the release-channel startup gate in leadgen/ui/app.py, and docs/PRIVACY.md must say so."""
    importers = []
    for p in PKG.rglob("*.py"):
        parts = set(p.relative_to(ROOT).parts)
        if "licensing" in parts or "node_modules" in parts:
            continue
        text = p.read_text(encoding="utf-8", errors="ignore")
        if re.search(r"leadgen\.licensing|from\s+\.+\s*licensing|from\s+\.+licensing|import\s+licensing", text):
            importers.append(_rel(p))
    # keystore.py and ai_keystore.py only borrow the local DPAPI sealing helper (usage-counter key /
    # BYOK AI provider keys); neither one touches the network itself
    assert sorted(importers) == ["leadgen/ai_keystore.py", "leadgen/keystore.py", "leadgen/ui/app.py"], importers
    assert "leadgen/licensing" in PRIVACY and "release channel" in PRIVACY and "LEADGEN_CHANNEL=dev" in PRIVACY


def test_selenium_manager_statistics_are_switched_off():
    import leadgen  # noqa: F401
    assert os.environ.get("SE_AVOID_STATS") == "true"


def test_engine_is_bound_to_loopback_only_and_version_is_pinned():
    js = (PKG / "wa_engine" / "bridge.js").read_text(encoding="utf-8")
    assert "127.0.0.1" in js and "0.0.0.0" not in js
    listen_lines = [ln for ln in js.splitlines() if ".listen(" in ln]
    assert listen_lines and all("127.0.0.1" in ln for ln in listen_lines)
    assert (PKG / "wa_engine" / "wa_version.json").is_file()


def test_privacy_doc_contains_the_promise_and_every_network_row():
    for phrase in ("everything stays on this computer except the license check and anonymous usage data",
                   "counts only, never lead or message content",
                   "turn off usage data sharing in Settings",
                   "we never see, keep or sell your leads or messages",
                   "Windows Credential Manager", "never share or zip that folder",
                   "raw.githubusercontent.com", "SE_AVOID_STATS", "wa_version.json", "Google Maps",
                   "Gmail API", "SMTP", "WhatsApp servers", "Honest limits"):
        assert phrase in PRIVACY, phrase


@pytest.mark.parametrize("needle", ["Everything is stored locally", "Honest limits", "anonymous usage data", "turn off usage data sharing in Settings"])
def test_ui_text_matches_the_promise(needle):
    """The panel copy (added with the UI) must carry the same sentences as PRIVACY.md."""
    try:
        from leadgen.ui.widgets import privacy_panel
    except ImportError:
        pytest.skip("privacy panel not built yet")
    assert needle in privacy_panel.PROMISE_TEXT + privacy_panel.LIMITS_TITLE


def test_the_scanner_itself_detects_network_code():
    """Guards against a broken regex silently letting a new call through."""
    samples = {
        "requests": "import requests", "urllib.request": "urllib.request.urlopen(u)", "socket": "import socket",
        "http.client": "conn = http.client.HTTPSConnection(h)", "smtp": "s = smtplib.SMTP('h', 25)",
        "selenium": "from selenium import webdriver", "google-clients": "from googleapiclient.discovery import build",
        "other-http": "import httpx", "qt-network": "m = QNetworkAccessManager()", "qt-websocket": "from PySide6.QtWebSockets import QWebSocket",
        "browser-launch": "webbrowser.open(url)",
    }
    for name, code in samples.items():
        assert re.search(PY_PATTERNS[name], code), name
    js = {"node-outbound": "const r = await fetch(url)", "baileys-version-lookup": "await fetchLatestBaileysVersion()",
          "node-listen": "server.listen(0, '127.0.0.1')"}
    for name, code in js.items():
        assert re.search(JS_PATTERNS[name], code), name
    assert TELEMETRY_WORDS.search("import sentry_sdk") and TELEMETRY_WORDS.search("url = 'https://api.mixpanel.com/track'")
    assert not TELEMETRY_WORDS.search("QScrollBar::handle { }") and not TELEMETRY_WORDS.search('"sentry.io",  # junk')


def test_license_gate_skipped_in_dev_and_fails_closed_in_release(monkeypatch):
    from leadgen.ui import app
    monkeypatch.setenv("LEADGEN_CHANNEL", "dev")
    assert app.channel() == "dev" and app.license_gate() is None
    monkeypatch.setenv("LEADGEN_CHANNEL", "release")
    assert app.license_gate()                      # no valid license / empty public key -> refuses to run
    monkeypatch.delenv("LEADGEN_CHANNEL")
    assert app.channel() == "release" and app.license_gate()
