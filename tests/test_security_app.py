"""Security audit regression tests, part 2: Qt rendering, links, email, licensing client/channel, privacy toggle."""
from __future__ import annotations

import pytest

from .test_f2_ui import ctx, pump, qapp, wait_for  # noqa: F401  (offscreen QApplication + AppContext fixtures)

EVIL = '<img src="file:///C:/Windows/win.ini"><h1>OWNED</h1><a href="http://evil">click</a>'


# ----------------------------------------------------------------------------- Qt rich text + links (SEC-03/04)
def test_label_helper_renders_untrusted_text_literally(qapp):
    from PySide6.QtCore import Qt
    from leadgen.ui.widgets.base import ElidedLabel, label
    lb = label(EVIL)
    assert lb.textFormat() == Qt.TextFormat.PlainText and lb.text() == EVIL
    assert label("<b>ours</b>", rich=True).textFormat() == Qt.TextFormat.RichText
    el = ElidedLabel(EVIL)
    assert el.textFormat() == Qt.TextFormat.PlainText and "<" + chr(0x200B) in el.toolTip()


def test_plain_tip_defuses_tags_but_keeps_the_text():
    from leadgen.ui.widgets.base import plain_tip
    assert "<img" not in plain_tip("<img src=x>")
    assert plain_tip("a < b").replace(chr(0x200B), "") == "a < b"


def test_leads_table_tooltip_for_a_hostile_name_is_not_rich(qapp, ctx):
    from PySide6.QtCore import Qt
    from leadgen.ui.pages import leads_model
    ctx.repo.upsert_lead({"name": EVIL, "phone": "9820000001", "phone_norm": "919820000001", "address": EVIL})
    m = leads_model.LeadsModel(ctx)
    m.refresh()
    wait_for(lambda: m.rowCount() == 1)
    assert m.rowCount() == 1
    keys = [c.key for c in leads_model.COLUMNS]
    tip = m.data(m.index(0, keys.index("name")), Qt.ItemDataRole.ToolTipRole)
    assert tip and "<img" not in tip and "<h1" not in tip


@pytest.mark.parametrize("bad", ["file:///C:/Windows/System32/calc.exe", "ms-msdt:/id PCWDiagnostic", "search-ms:query=x",
                                 "javascript:alert(1)", "smb://attacker/share", "//attacker/share", "data:text/html,x",
                                 "vbscript:x", "http://user:pw@host/", "http://a b/", "\\\\attacker\\share\\x.exe"])
def test_safe_web_url_refuses_protocol_handlers(bad):
    from leadgen.ui import fmt
    assert fmt.safe_web_url(bad) is None


@pytest.mark.parametrize("url,out", [("example.com", "https://example.com"), ("http://a.com/x?y=1", "http://a.com/x?y=1"),
                                     ("HTTPS://A.com", "HTTPS://A.com"), ("example.com:8080/p", "https://example.com:8080/p")])
def test_safe_web_url_allows_http_and_bare_hosts(url, out):
    from leadgen.ui import fmt
    assert fmt.safe_web_url(url) == out


def test_safe_mailto_refuses_parameter_smuggling():
    from leadgen.ui import fmt
    assert fmt.safe_mailto("a@b.com") == "mailto:a@b.com"
    for bad in ("a@b.com?attach=C:/x", "a@b.com&cc=x@y.z", "a@b.com%0Abcc:x", "a b@c.com", "nope", None):
        assert fmt.safe_mailto(bad) is None


# ----------------------------------------------------------------------------- email (SEC-06)
def test_plain_smtp_is_refused_for_remote_hosts_but_allowed_locally():
    from leadgen.services import email_auth
    with pytest.raises(email_auth.EmailAuthError):
        email_auth.open_smtp("smtp.example.com", 25, "none", timeout=1)
    ok, err = email_auth.smtp_test_connection("mail.example.com", 25, "none", "u", "p", timeout=1)
    assert not ok and "Unencrypted" in err
    ok, err = email_auth.smtp_test_connection("127.0.0.1", 1, "none", "u", "p", timeout=1)   # policy allows loopback
    assert not ok and "Unencrypted" not in err


def _account():
    from leadgen.services.email_auth import Account
    return Account(id="a1", provider="smtp", email="me@example.com")


def test_crlf_in_a_merged_subject_cannot_inject_headers():
    from leadgen.services import email_sender
    sent = {}

    def fake_sender(account, to, subject, body, html, unsub):
        sent["subject"] = subject
        msg = email_sender.build_message(account, to, subject, body)   # raises on a newline
        sent["headers"] = list(msg.keys())
        return True, None

    es = email_sender.EmailSender(account=_account(), sender=fake_sender)
    es._suppressed = lambda addr: False
    lead = {"email": "x@example.com", "name": "Evil\r\nBcc: victim@example.org"}
    ok, err = es.send_fn({"subject": "Hello {name}", "body": "hi"}, lead)
    assert ok, err
    assert "\r" not in sent["subject"] and "\n" not in sent["subject"]
    assert "Bcc" not in sent["headers"]


def test_build_message_still_refuses_newlines_in_recipient_and_subject():
    from leadgen.services import email_sender
    with pytest.raises(ValueError):
        email_sender.build_message(_account(), "a@b.com\r\nBcc: x@y.z", "s", "b")
    with pytest.raises(ValueError):
        email_sender.build_message(_account(), "a@b.com", "s\nBcc: x@y.z", "b")


# ----------------------------------------------------------------------------- licensing client / channel (SEC-07)
def test_license_server_url_must_be_https_except_loopback():
    from leadgen.licensing import client
    from leadgen.licensing.errors import LicenseError
    client.check_server_url("https://license.example.com")
    client.check_server_url("http://127.0.0.1:8787")
    for bad in ("http://license.example.com", "ftp://x", "file:///x", "//x", ""):
        with pytest.raises(LicenseError):
            client.check_server_url(bad)


def test_server_supplied_links_are_reduced_to_http_urls(tmp_path):
    from leadgen.licensing import updates
    from leadgen.licensing.store import LicenseStore, MemoryMirror
    store = LicenseStore(tmp_path / "lic", mirror=MemoryMirror())
    updates.store_response_extras(store, {
        "announcements": [{"id": "a1", "title": "t" * 500, "body": "b", "level": "info", "url": "file:///C:/x"},
                          {"id": "a2", "title": "ok", "body": "b", "level": "info", "url": "https://ok.example/x"}],
        "release": {"latest_version": "1.0.1", "download_url": "smb://evil/x", "notes": "n"}}, 1.0)
    m = store.meta()
    assert m["announcements"][0]["url"] is None and len(m["announcements"][0]["title"]) == 200
    assert m["announcements"][1]["url"] == "https://ok.example/x"
    assert m["release"]["download_url"] is None


def test_frozen_build_ignores_the_channel_environment(monkeypatch):
    import sys
    from leadgen.ui import app
    monkeypatch.setenv("LEADGEN_CHANNEL", "dev")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"C:\Program Files\LeadGen\LeadGen.exe")
    assert app.channel() == "release"
    monkeypatch.setattr(sys, "executable", r"C:\x\LeadGen-DEV.exe")
    assert app.channel() == "dev"
    monkeypatch.delenv("LEADGEN_CHANNEL")
    assert app.channel() == "dev"          # the exe name alone decides in a shipped build


@pytest.mark.parametrize("value", ["", "release", "RELEASE", "prod", "development", "dev ", "0", "false", "Dev"])
def test_only_dev_spelling_selects_the_dev_channel_in_source_runs(monkeypatch, value):
    from leadgen.ui import app
    monkeypatch.setenv("LEADGEN_CHANNEL", value)
    assert (app.channel() == "dev") == (value.strip().lower() == "dev")


def test_release_channel_fails_closed_with_an_empty_public_key(monkeypatch):
    from leadgen.licensing import pubkey
    from leadgen.ui import app
    monkeypatch.delenv("LEADGEN_CHANNEL", raising=False)
    monkeypatch.delenv("LEADGEN_LICENSE_PUBKEY", raising=False)
    assert pubkey.PUBLIC_KEY_B64 == "" and pubkey.public_key_b64() == ""
    assert app.channel() == "release"
    assert app.license_gate()        # refuses to run: no license, and no key that could ever verify one


def test_a_forged_token_never_verifies_with_an_empty_key():
    from leadgen.licensing import token
    from leadgen.licensing.errors import LicenseError
    with pytest.raises(LicenseError):
        token.parse_token("LGT1.e30.AAAA", "")


def test_release_build_script_refuses_placeholders():
    from pathlib import Path
    ps = (Path(__file__).resolve().parent.parent / "build" / "build_portable.ps1").read_text(encoding="utf-8")
    assert "PUBLIC_KEY_B64" in ps and "SERVER_URL" in ps and "invalid" in ps and "RELEASE BUILD REFUSED" in ps


# ----------------------------------------------------------------------------- privacy toggle + wording (owner decision 1)
def test_usage_counts_toggle_exists_defaults_on_and_really_switches_sharing(qapp, ctx):
    from leadgen.licensing import usage
    from leadgen.ui.pages.settings import GeneralSection
    tog = GeneralSection(ctx).usage
    assert tog.box.isChecked()                          # default ON (owner decision), disclosed next to the switch
    assert usage.is_sharing_enabled() is True
    tog.box.setChecked(False)
    assert ctx.repo.get_setting("share_usage_stats") == "0"
    assert usage.is_sharing_enabled() is False          # the licensing client reads the same setting
    tog.box.setChecked(True)
    assert ctx.repo.get_setting("share_usage_stats") == "1" and usage.is_sharing_enabled() is True


def test_toggle_state_is_restored_from_the_saved_setting(qapp, ctx):
    from leadgen.ui.widgets.usage_toggle import UsageSharingToggle
    ctx.repo.set_setting("share_usage_stats", "0")
    assert not UsageSharingToggle(ctx).box.isChecked()


def test_no_usage_counts_are_sent_when_switched_off(tmp_path, repo):
    from leadgen.licensing.client import LicenseClient
    from leadgen.licensing.store import LicenseStore, MemoryMirror
    from .licensing_support import fake_fp
    repo.set_setting("share_usage_stats", "0")
    seen = {}

    def http(url, body, timeout):
        seen["body"] = body
        return 500, {}

    store = LicenseStore(tmp_path / "lic", mirror=MemoryMirror())
    store.save_token("LGT1.x.y", 1.0)
    c = LicenseClient(store=store, server_url="https://lic.example", fingerprint=fake_fp(1), http=http, retries=1,
                      usage_provider=lambda: {"leads_total": 5})
    c.refresh_safe()
    assert "usage" not in seen["body"]


def test_the_promise_text_is_truthful_about_the_license_check_and_counts():
    from leadgen.ui.widgets import privacy_panel as pp
    for text in (pp.PROMISE_TEXT, pp.SHORT_TEXT):
        low = text.lower()
        assert "no servers" not in low and "no analytics" not in low and "no tracking" not in low, text
        assert "license check" in low and "usage counts" in low and "settings" in low
    assert "counts only, never lead or message content" in pp.PROMISE_TEXT


def test_activation_dialog_calls_back_and_shows_errors(qapp):
    from leadgen.ui.license_dialog import ActivationDialog
    calls = []

    def fn(key, share):
        calls.append((key, share))
        return "That license key was not recognised." if key == "bad" else None

    d = ActivationDialog("Not activated.", fn)
    d.key.setText("bad")
    d.submit()
    assert calls == [("bad", True)] and "not recognised" in d.error.text() and d.result() == 0
    d.share.setChecked(False)
    d.key.setText("LGEN-AAAA")
    d.submit()
    assert calls[-1] == ("LGEN-AAAA", False) and d.result() == 1


def test_owner_email_appears_only_as_a_support_line():
    import subprocess
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    files = subprocess.run(["git", "ls-files"], cwd=root, capture_output=True, text=True).stdout.split("\n")
    hits = []
    for f in files:
        p = root / f
        if not f or not p.is_file() or p.suffix in (".png", ".ttf", ".ico", ".lock") or f.startswith("tests/"):
            continue
        for i, line in enumerate(p.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
            if "arth.j1911@gmail.com" in line and "support" not in line.lower():
                hits.append(f"{f}:{i}")
    assert not hits, hits


# ----------------------------------------------------------------------------- WhatsApp sidecar (SEC-08)
@pytest.fixture()
def real_bridge(tmp_path):
    """The real bridge.js (no WhatsApp connection is made by these requests)."""
    import json
    import os
    import shutil
    import subprocess
    from pathlib import Path
    node = shutil.which("node")
    root = Path(__file__).resolve().parent.parent / "leadgen" / "wa_engine"
    if not node or not (root / "node_modules").is_dir():
        pytest.skip("node / engine dependencies not available")
    auth_root = tmp_path / "wa_accounts"
    auth_root.mkdir()
    env = {**os.environ, "LEADGEN_WA_TOKEN": "t" * 40, "LEADGEN_WA_AUTH_ROOT": str(auth_root), "NODE_NO_WARNINGS": "1"}
    p = subprocess.Popen([node, str(root / "bridge.js")], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, cwd=str(root))
    try:
        info = json.loads(p.stdout.readline())
        yield info["port"], auth_root
    finally:
        p.kill()
        p.wait(timeout=10)


def _req(port, method, path, token="t" * 40, body=None, host=None):
    import http.client
    import json
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    h = {"Content-Type": "application/json"}
    if token is not None:
        h["Authorization"] = "Bearer " + token
    if host:
        h["Host"] = host
    c.request(method, path, body=json.dumps(body) if body is not None else None, headers=h)
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, (json.loads(data) if data else {})


def test_bridge_requires_the_bearer_token_and_a_loopback_host(real_bridge):
    port, _ = real_bridge
    assert _req(port, "GET", "/health")[0] == 200
    assert _req(port, "GET", "/health", token=None)[0] == 401
    assert _req(port, "GET", "/health", token="wrong" * 8)[0] == 401
    assert _req(port, "GET", "/health", token="t" * 39)[0] == 401
    assert _req(port, "GET", "/health", host="evil.example.com")[0] == 403      # DNS-rebinding style Host


def test_bridge_refuses_an_auth_dir_outside_the_accounts_folder(real_bridge, tmp_path):
    port, auth_root = real_bridge
    outside = tmp_path / "precious"
    outside.mkdir()
    (outside / "keep.txt").write_text("x")
    for bad in (str(outside), str(auth_root.parent), str(auth_root), str(auth_root / ".." / "precious")):
        st, body = _req(port, "POST", "/accounts/1/connect", body={"authDir": bad})
        assert st == 400 and body.get("error") == "bad_auth_dir", (bad, st, body)
    st, body = _req(port, "POST", "/accounts/2/logout", body={"authDir": str(outside)})
    assert st == 400
    assert (outside / "keep.txt").exists()                     # logout would have wiped it


def test_bridge_rejects_traversal_in_account_ids_and_unknown_routes(real_bridge):
    port, _ = real_bridge
    assert _req(port, "GET", "/accounts/..%2f..%2fx/status")[0] == 404
    assert _req(port, "GET", "/nope")[0] == 404
    assert _req(port, "DELETE", "/accounts/1/connect")[0] == 405
