import json
import logging
import socket
import ssl

import keyring
import pytest
from aiosmtpd.controller import Controller
from aiosmtpd.smtp import AuthResult, LoginPassword
from keyring.backend import KeyringBackend

from leadgen.services import email_auth
from leadgen.services.email_auth import EmailAuthError, NeedsReauth, OAuthClientMissing

SECRET = "s3cr3t-app-pass-XYZ"
TOKEN = "1//refresh-token-ABC123"


class MemKeyring(KeyringBackend):
    priority = 1

    def __init__(self):
        self.store = {}

    def set_password(self, service, username, password):
        self.store[(service, username)] = password

    def get_password(self, service, username):
        return self.store.get((service, username))

    def delete_password(self, service, username):
        self.store.pop((service, username), None)


class BrokenKeyring(KeyringBackend):
    priority = 1

    def set_password(self, *a):
        raise keyring.errors.NoKeyringError("no backend")

    def get_password(self, *a):
        raise keyring.errors.NoKeyringError("no backend")

    def delete_password(self, *a):
        raise keyring.errors.NoKeyringError("no backend")


@pytest.fixture
def mem_keyring():
    old = keyring.get_keyring()
    kr = MemKeyring()
    keyring.set_keyring(kr)
    email_auth._MEMORY_SECRETS.clear()
    yield kr
    keyring.set_keyring(old)
    email_auth._MEMORY_SECRETS.clear()


@pytest.fixture
def broken_keyring():
    old = keyring.get_keyring()
    keyring.set_keyring(BrokenKeyring())
    email_auth._MEMORY_SECRETS.clear()
    yield
    keyring.set_keyring(old)
    email_auth._MEMORY_SECRETS.clear()


class Handler:
    def __init__(self):
        self.messages = []

    async def handle_DATA(self, server, session, envelope):
        self.messages.append(envelope)
        return "250 OK"

    async def handle_RCPT(self, server, session, envelope, address, rcpt_options):
        if address.startswith("bounce@"):
            return "550 no such user"
        envelope.rcpt_tos.append(address)
        return "250 OK"


def _auth(server, session, envelope, mechanism, auth_data):
    ok = (isinstance(auth_data, LoginPassword) and auth_data.login == b"me@example.com"
          and auth_data.password == SECRET.encode())
    return AuthResult(success=ok, handled=False)


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


@pytest.fixture
def smtp_server():
    h = Handler()
    port = _free_port()
    ctl = Controller(h, hostname="127.0.0.1", port=port, authenticator=_auth, auth_required=True,
                     auth_require_tls=False)
    ctl.start()
    ctl.handler_obj = h
    ctl.port_ = port
    yield ctl
    ctl.stop()


def add(server, repo, pw=SECRET, **kw):
    return email_auth.smtp_add_account("me@example.com", "127.0.0.1", server.port_, "none", "me@example.com", pw,
                                       repo=repo, **kw)


def test_smtp_add_and_list(mem_keyring, smtp_server, repo):
    acc = add(smtp_server, repo)
    assert acc.provider == "smtp" and acc.is_default
    assert [a.email for a in email_auth.list_accounts(repo)] == ["me@example.com"]
    assert email_auth.get_secret(acc.id) == SECRET
    assert smtp_server.handler_obj.messages == []  # test connection never sends


def test_smtp_wrong_password_friendly(mem_keyring, smtp_server, repo):
    with pytest.raises(EmailAuthError) as ei:
        add(smtp_server, repo, pw="nope")
    assert "app password" in str(ei.value).lower()
    assert email_auth.list_accounts(repo) == []


def test_smtp_connection_refused_and_friendly_messages(mem_keyring):
    ok, err = email_auth.smtp_test_connection("127.0.0.1", _free_port(), "none", "u", "p", timeout=2)
    assert not ok and "port" in err.lower()
    assert "timed out" in email_auth.friendly_smtp_error(socket.timeout(), "h").lower()
    assert "secure" in email_auth.friendly_smtp_error(ssl.SSLError()).lower()


def test_presets():
    p = email_auth.SMTP_PRESETS
    assert (p["gmail"]["host"], p["gmail"]["port"], p["gmail"]["security"]) == ("smtp.gmail.com", 465, "ssl")
    assert (p["outlook"]["host"], p["outlook"]["port"], p["outlook"]["security"]) == \
        ("smtp.office365.com", 587, "starttls")
    assert {"zoho", "yahoo"} <= set(p)


def test_default_and_remove(mem_keyring, repo):
    a = email_auth.smtp_add_account("a@x.com", "h", 465, "ssl", "a@x.com", "pw1", verify=False, repo=repo)
    b = email_auth.smtp_add_account("b@x.com", "h", 465, "ssl", "b@x.com", "pw2", verify=False, repo=repo)
    assert email_auth.get_default_account(repo).id == a.id
    email_auth.set_default_account(b.id, repo)
    assert email_auth.get_default_account(repo).id == b.id
    email_auth.remove_account(b.id, repo)
    assert email_auth.get_secret(b.id) is None
    assert email_auth.get_default_account(repo).id == a.id
    with pytest.raises(EmailAuthError):
        email_auth.set_default_account("smtp:ghost@x.com", repo)


def test_secrets_never_in_settings_or_logs(mem_keyring, repo, caplog):
    caplog.set_level(logging.DEBUG)
    email_auth.smtp_add_account("a@x.com", "h", 465, "ssl", "a@x.com", SECRET, verify=False, repo=repo)
    assert SECRET not in json.dumps(repo.all_settings())
    assert SECRET not in caplog.text
    assert mem_keyring.store[("LeadGen", "smtp:a@x.com")] == SECRET


def test_keyring_fallback_memory_only(broken_keyring, repo, caplog, data_dir):
    caplog.set_level(logging.DEBUG)
    acc = email_auth.smtp_add_account("a@x.com", "h", 465, "ssl", "a@x.com", SECRET, verify=False, repo=repo)
    assert email_auth.get_secret(acc.id) == SECRET  # session memory
    warn = email_auth.secure_storage_warning()
    assert warn and "memory" in warn
    assert SECRET not in json.dumps(repo.all_settings())
    assert SECRET not in caplog.text
    for p in data_dir.rglob("*"):  # nothing on disk contains the secret
        if p.is_file():
            assert SECRET.encode() not in p.read_bytes(), p
    email_auth.remove_account(acc.id, repo)
    assert email_auth.get_secret(acc.id) is None
    assert email_auth.secure_storage_warning() is None


# ---- Google ----
CLIENT = {"installed": {"client_id": "cid.apps.googleusercontent.com", "client_secret": "csec",
                        "token_uri": "https://oauth2.googleapis.com/token"}}


def test_client_missing(data_dir, monkeypatch):
    monkeypatch.setattr(email_auth, "oauth_client_paths", lambda: [data_dir / "nope.json"])
    with pytest.raises(OAuthClientMissing) as ei:
        email_auth.google_sign_in()
    assert "Desktop app" in str(ei.value) and "oauth_client.json" in str(ei.value)


def test_client_loaded_from_data_dir(data_dir):
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "oauth_client.json").write_text(json.dumps(CLIENT))
    assert email_auth.load_client_config()["installed"]["client_id"].startswith("cid")
    (data_dir / "oauth_client.json").write_text('{"web": {"client_id": "w", "client_secret": "s"}}')
    assert "installed" in email_auth.load_client_config()
    (data_dir / "oauth_client.json").write_text("{}")
    with pytest.raises(OAuthClientMissing):
        email_auth.load_client_config()


def test_scopes():
    assert "https://www.googleapis.com/auth/gmail.send" in email_auth.GOOGLE_SCOPES
    assert "openid" in email_auth.GOOGLE_SCOPES
    assert "https://www.googleapis.com/auth/userinfo.email" in email_auth.GOOGLE_SCOPES


class FakeCreds:
    token = "access"
    refresh_token = TOKEN


class FakeFlow:
    def __init__(self, creds=FakeCreds(), exc=None):
        self.creds, self.exc, self.kwargs = creds, exc, None

    def run_local_server(self, **kw):
        self.kwargs = kw
        if self.exc:
            raise self.exc
        return self.creds


def test_google_sign_in_flow(mem_keyring, data_dir, repo, monkeypatch):
    (data_dir / "oauth_client.json").write_text(json.dumps(CLIENT))
    monkeypatch.setattr(email_auth, "_fetch_userinfo", lambda c: {"email": "Me@Gmail.com", "name": "Me"})
    flow = FakeFlow()
    acc = email_auth.google_sign_in(open_browser=False, repo=repo, flow_factory=lambda cfg: flow)
    assert flow.kwargs["port"] == 0 and flow.kwargs["open_browser"] is False
    assert acc.id == "google:me@gmail.com" and acc.provider == "google"
    assert email_auth.get_secret(acc.id) == TOKEN
    assert TOKEN not in json.dumps(repo.all_settings())


def test_google_sign_in_errors(mem_keyring, data_dir, repo):
    (data_dir / "oauth_client.json").write_text(json.dumps(CLIENT))
    with pytest.raises(email_auth.SignInCancelled):
        email_auth.google_sign_in(repo=repo, flow_factory=lambda c: FakeFlow(creds=None))

    class NoRefresh:
        token, refresh_token = "a", None
    with pytest.raises(EmailAuthError):
        email_auth.google_sign_in(repo=repo, flow_factory=lambda c: FakeFlow(creds=NoRefresh()))
    with pytest.raises(EmailAuthError) as ei:
        email_auth.google_sign_in(repo=repo, flow_factory=lambda c: FakeFlow(exc=Exception("access_denied")))
    assert "test user" in str(ei.value)


def _google_account(repo):
    email_auth.set_secret("google:me@gmail.com", TOKEN)
    acc = email_auth.Account(id="google:me@gmail.com", provider="google", email="me@gmail.com")
    email_auth._upsert(acc, repo)
    return acc


def test_token_refresh_ok(mem_keyring, data_dir, repo, monkeypatch):
    (data_dir / "oauth_client.json").write_text(json.dumps(CLIENT))
    acc = _google_account(repo)
    seen = {}

    def fake_refresh(creds):
        seen["rt"], seen["cid"] = creds.refresh_token, creds.client_id
        creds.token = "fresh"
    monkeypatch.setattr(email_auth, "_refresh", fake_refresh)
    creds = email_auth.get_credentials(acc, repo)
    assert creds.token == "fresh" and seen == {"rt": TOKEN, "cid": CLIENT["installed"]["client_id"]}


def test_revoked_token_marks_needs_reauth(mem_keyring, data_dir, repo, monkeypatch):
    from google.auth.exceptions import RefreshError
    (data_dir / "oauth_client.json").write_text(json.dumps(CLIENT))
    acc = _google_account(repo)

    def boom(creds):
        raise RefreshError("invalid_grant: Token has been expired or revoked.")
    monkeypatch.setattr(email_auth, "_refresh", boom)
    with pytest.raises(NeedsReauth):
        email_auth.get_credentials(acc, repo)
    assert email_auth.get_account(acc.id, repo).status == "needs_reauth"
    assert acc.needs_reauth


def test_missing_token_needs_reauth(mem_keyring, data_dir, repo):
    (data_dir / "oauth_client.json").write_text(json.dumps(CLIENT))
    acc = email_auth.Account(id="google:z@gmail.com", provider="google", email="z@gmail.com")
    email_auth._upsert(acc, repo)
    with pytest.raises(NeedsReauth):
        email_auth.get_credentials(acc, repo)
