import base64
import email as emaillib
import smtplib
import socket
import ssl
import sys
import types

import pytest

from leadgen.services import email_auth, email_sender
from leadgen.services.email_sender import EmailSender, build_message, classify_error, send_email

from .test_email_auth import add, mem_keyring, smtp_server  # noqa: F401

ACC = email_auth.Account(id="smtp:me@example.com", provider="smtp", email="me@example.com", display_name="Me Co")


def test_build_message_headers_and_unsubscribe():
    m = build_message(ACC, "to@x.com", "Hi", "Hello there", reply_to="r@x.com")
    assert m["From"] == "Me Co <me@example.com>" and m["To"] == "to@x.com"
    assert m["Message-ID"] and m["Date"] and m["Reply-To"] == "r@x.com"
    assert m["List-Unsubscribe"] == "<mailto:me@example.com?subject=unsubscribe>"
    assert m.get_content_type() == "multipart/alternative"
    plain = m.get_body(("plain",)).get_content()
    html = m.get_body(("html",)).get_content()
    assert "Hello there" in plain and "unsubscribe" in plain.lower()
    assert "Hello there" in html
    m2 = build_message(ACC, "to@x.com", "Hi", "b", body_html="<p>x</p>")
    assert "<p>x</p>" in m2.get_body(("html",)).get_content()
    assert "unsubscribe" in m2.get_body(("html",)).get_content().lower()


def test_build_message_rejects_header_injection():
    with pytest.raises(ValueError):
        build_message(ACC, "a@x.com", "Hi\nBcc: evil@x.com", "b")


def test_send_via_local_smtp_server(mem_keyring, smtp_server, repo):
    acc = add(smtp_server, repo)
    ok, err = send_email(acc, "lead@biz.com", "Hello", "Body text")
    assert ok and err is None
    env = smtp_server.handler_obj.messages[0]
    assert env.rcpt_tos == ["lead@biz.com"]
    msg = emaillib.message_from_bytes(env.content)
    assert msg["Subject"] == "Hello" and msg["List-Unsubscribe"]


def test_send_bounce_and_bad_password(mem_keyring, smtp_server, repo):
    acc = add(smtp_server, repo)
    ok, err = send_email(acc, "bounce@biz.com", "Hello", "Body")
    assert not ok and "rejected" in err.lower()
    email_auth.set_secret(acc.id, "wrong")
    ok, err = send_email(acc, "lead@biz.com", "Hello", "Body")
    assert not ok and "app password" in err.lower()


def test_send_invalid_address():
    assert send_email(ACC, "not-an-email", "s", "b") == (False, "Recipient address is not a valid email.")


def _http_error(status, content=b""):
    E = type("HttpError", (Exception,), {})
    e = E("boom")
    e.resp = types.SimpleNamespace(status=status)
    e.content = content
    return e


@pytest.mark.parametrize("exc,cat", [
    (smtplib.SMTPAuthenticationError(535, b"bad"), "auth"),
    (smtplib.SMTPRecipientsRefused({"a@b.c": (550, b"x")}), "recipient"),
    (smtplib.SMTPResponseException(550, b"no such user"), "recipient"),
    (smtplib.SMTPResponseException(452, b"too many"), "quota"),
    (smtplib.SMTPServerDisconnected("x"), "network"),
    (socket.timeout(), "network"),
    (socket.gaierror(), "network"),
    (ssl.SSLError("x"), "tls"),
    (email_auth.NeedsReauth("again"), "auth"),
    (_http_error(401), "auth"),
    (_http_error(429), "quota"),
    (_http_error(403, b'{"error": {"errors": [{"reason": "userRateLimitExceeded"}]}}'), "quota"),
    (_http_error(400, b'{"message": "Invalid To header"}'), "recipient"),
    (_http_error(503), "network"),
    (RuntimeError("weird"), "other"),
])
def test_classify_error(exc, cat):
    c, msg = classify_error(exc)
    assert c == cat and msg and len(msg) < 200


def test_gmail_api_path(mem_keyring, monkeypatch):
    captured = {}

    class Exec:
        def execute(self):
            return {"id": "1"}

    class Msgs:
        def send(self, userId, body):
            captured["user"], captured["body"] = userId, body
            return Exec()

    class Svc:
        def users(self):
            return types.SimpleNamespace(messages=lambda: Msgs())

    import googleapiclient.discovery as gd
    monkeypatch.setattr(gd, "build", lambda *a, **k: Svc())
    monkeypatch.setattr(email_auth, "get_credentials", lambda acc, repo=None: object())
    g = email_auth.Account(id="google:me@gmail.com", provider="google", email="me@gmail.com")
    ok, err = send_email(g, "lead@biz.com", "Yo", "Body")
    assert ok and captured["user"] == "me"
    raw = base64.urlsafe_b64decode(captured["body"]["raw"])
    assert emaillib.message_from_bytes(raw)["Subject"] == "Yo"


def test_gmail_revoked_reported(monkeypatch):
    def boom(acc, repo=None):
        raise email_auth.NeedsReauth("Google access revoked. Sign in with Google again.")
    monkeypatch.setattr(email_auth, "get_credentials", boom)
    g = email_auth.Account(id="google:me@gmail.com", provider="google", email="me@gmail.com")
    ok, err = send_email(g, "lead@biz.com", "Yo", "Body")
    assert not ok and "again" in err


# ---- adapter ----
class Recorder:
    def __init__(self, result=(True, None)):
        self.calls, self.result = [], result

    def __call__(self, *a):
        self.calls.append(a)
        return self.result


def test_adapter_merges_and_sends(repo):
    rec = Recorder()
    s = EmailSender(account=ACC, repo=repo, sender=rec)
    item = {"subject": "Hi {name}", "body": "Hello {name} of {city}"}
    lead = {"name": "Acme", "city": "Pune", "email": "boss@acme.com"}
    assert s.send_fn(item, lead) == (True, None)
    acc, to, subject, body, html, unsub = rec.calls[0]
    assert (to, subject, body) == ("boss@acme.com", "Hi Acme", "Hello Acme of Pune")


def test_adapter_uses_outreach_merge_if_present(repo, monkeypatch):
    import leadgen.services as pkg
    fake = types.ModuleType("leadgen.services.outreach")
    fake.merge_template = lambda text, lead: text.replace("{name}", "X-" + lead["name"])
    monkeypatch.setitem(sys.modules, "leadgen.services.outreach", fake)
    monkeypatch.setattr(pkg, "outreach", fake, raising=False)
    rec = Recorder()
    EmailSender(account=ACC, repo=repo, sender=rec).send_fn({"subject": "s", "body": "Hi {name}"},
                                                             {"name": "A", "email": "a@b.co"})
    assert rec.calls[0][3] == "Hi X-A"


def test_adapter_refuses_invalid_and_suppressed(repo):
    rec = Recorder()
    s = EmailSender(account=ACC, repo=repo, sender=rec)
    ok, err = s.send_fn({"subject": "s", "body": "b"}, {"name": "A", "email": "nope"})
    assert not ok and "valid email" in err
    ok, err = s.send_fn({"subject": "s", "body": "b"}, {"name": "A", "email": ""})
    assert not ok
    repo.add_suppression(email="Blocked@Biz.com", reason="asked")
    ok, err = s.send_fn({"subject": "s", "body": "b"}, {"name": "A", "email": "blocked@biz.com"})
    assert not ok and "do-not-contact" in err
    assert rec.calls == []


def test_adapter_no_account_and_reauth(repo, mem_keyring):
    s = EmailSender(repo=repo, sender=Recorder())
    ok, err = s.send_fn({"subject": "s", "body": "b"}, {"email": "a@b.co"})
    assert not ok and "account" in err
    g = email_auth.Account(id="google:z@g.com", provider="google", email="z@g.com", status="needs_reauth")
    ok, err = EmailSender(account=g, repo=repo, sender=Recorder()).send_fn({"subject": "s", "body": "b"},
                                                                          {"email": "a@b.co"})
    assert not ok and "Sign in again" in err


def test_channel_defaults():
    assert email_sender.DEFAULT_DAILY_LIMIT == 40 and email_sender.DEFAULT_DELAY_RANGE == (20, 60)
