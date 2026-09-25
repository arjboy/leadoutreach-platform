import json
import logging
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")
from PySide6.QtWidgets import QApplication

from leadgen import paths
from leadgen.services import email_auth
from leadgen.ui.widgets.email_accounts_panel import EmailAccountsPanel

from .test_email_auth import mem_keyring  # noqa: F401

SECRET = "GOCSPX-super-secret-value"


def _client(kind="installed", **over):
    inner = {"client_id": "abc.apps.googleusercontent.com", "project_id": "p",
             "auth_uri": "https://accounts.google.com/o/oauth2/auth",
             "token_uri": "https://oauth2.googleapis.com/token", "client_secret": SECRET,
             "redirect_uris": ["http://localhost"]}
    inner.update(over)
    return {kind: inner}


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def no_bundled(monkeypatch, tmp_path):
    real = email_auth.oauth_client_paths
    monkeypatch.setattr(email_auth, "oauth_client_paths", lambda: real()[:1])


def _write(tmp_path, obj, name="c.json"):
    p = tmp_path / name
    p.write_text(obj if isinstance(obj, str) else json.dumps(obj), encoding="utf-8")
    return str(p)


def test_valid_file_accepted(qapp, repo, mem_keyring, tmp_path, caplog):
    p = EmailAccountsPanel(repo=repo)
    assert not email_auth.client_available()
    assert p.import_btn.text().startswith("Import")
    with caplog.at_level(logging.DEBUG):
        assert p._import_client_path(_write(tmp_path, _client()))
    assert (paths.data_dir() / "oauth_client.json").is_file()
    assert email_auth.client_available() and p.import_btn.text().startswith("Advanced")
    assert SECRET not in caplog.text and SECRET not in p.message.text()


@pytest.mark.parametrize("content,needle", [
    (_client("web"), "Desktop app"),
    ("this is not json {", "not valid JSON"),
    ('["x"]', "does not look like"),
    ({"other": {}}, "does not look like"),
    (_client(auth_uri=""), "auth_uri"),
    (_client(redirect_uris="http://localhost"), "redirect_uris"),
])
def test_rejected_with_plain_message(qapp, repo, mem_keyring, tmp_path, caplog, content, needle):
    p = EmailAccountsPanel(repo=repo)
    with caplog.at_level(logging.DEBUG):
        assert not p._import_client_path(_write(tmp_path, content))
    assert needle in p.message.text()
    assert not (paths.data_dir() / "oauth_client.json").exists()
    assert SECRET not in p.message.text() and SECRET not in caplog.text


def test_missing_file_rejected(qapp, repo, mem_keyring, tmp_path):
    p = EmailAccountsPanel(repo=repo)
    assert not p._import_client_path(str(tmp_path / "nope.json"))
    assert "could not be read" in p.message.text()


def test_secret_not_in_any_error():
    for bad in (json.dumps(_client("web")), json.dumps(_client(client_id=""))):
        with pytest.raises(email_auth.EmailAuthError) as e:
            email_auth.validate_client_json(bad)
        assert SECRET not in str(e.value)
