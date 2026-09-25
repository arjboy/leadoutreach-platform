"""Email sending: MIME building, Gmail API / SMTP transport, error classification, queue adapter."""
from __future__ import annotations

import base64
import html as _html
import logging
import re
import smtplib
import socket
import ssl
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from typing import Any, Callable

from . import email_auth
from .email_auth import Account
from .outreach import SendError

log = logging.getLogger(__name__)

# Channel defaults; the outreach runner applies these.
DEFAULT_DAILY_LIMIT = 40
DEFAULT_DELAY_RANGE = (20, 60)  # seconds, random between sends

DEFAULT_UNSUBSCRIBE_TEXT = (
    'If you do not want to hear from us again, just reply with "unsubscribe" and we will not contact you again.'
)
_EMAIL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
                       r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$")


def is_valid_email(addr: str | None) -> bool:
    a = (addr or "").strip()
    return bool(a) and len(a) <= 254 and "\n" not in a and "\r" not in a and bool(_EMAIL_RE.match(a))


def _plain_to_html(text: str) -> str:
    return "<div>" + _html.escape(text).replace("\r\n", "\n").replace("\n", "<br>\n") + "</div>"


def build_message(account: Account, to: str, subject: str, body_text: str, body_html: str | None = None,
                  unsubscribe_text: str | None = DEFAULT_UNSUBSCRIBE_TEXT,
                  reply_to: str | None = None) -> EmailMessage:
    for v in (to, subject, reply_to or ""):
        if "\n" in v or "\r" in v:
            raise ValueError("header injection attempt: newline in header value")
    msg = EmailMessage()
    from_addr = account.email
    if account.display_name:
        from email.utils import formataddr
        from_addr = formataddr((account.display_name, account.email))
    msg["From"] = from_addr
    msg["To"] = to
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    domain = account.email.split("@")[-1] or "localhost"
    msg["Message-ID"] = make_msgid(domain=domain)
    if reply_to:
        msg["Reply-To"] = reply_to
    if account.email:
        msg["List-Unsubscribe"] = f"<mailto:{account.email}?subject=unsubscribe>"
    text = body_text or ""
    html_part = body_html
    if unsubscribe_text:
        text = f"{text.rstrip()}\n\n--\n{unsubscribe_text}\n"
        if html_part is not None:
            html_part = f'{html_part}<hr><p style="color:#888;font-size:12px">{_html.escape(unsubscribe_text)}</p>'
    if html_part is None:
        html_part = _plain_to_html(text)
    msg.set_content(text)
    msg.add_alternative(html_part, subtype="html")
    return msg


# ---------------------------------------------------------------------------
# error classification
# ---------------------------------------------------------------------------
def classify_error(exc: BaseException) -> tuple[str, str]:
    """Return (category, short user-readable message). Category: auth|quota|recipient|network|tls|other."""
    if isinstance(exc, email_auth.NeedsReauth):
        return "auth", str(exc)
    if isinstance(exc, email_auth.EmailAuthError):
        return "other", str(exc)
    # Gmail API
    resp = getattr(exc, "resp", None)
    status = getattr(resp, "status", None)
    if status is not None and type(exc).__name__ == "HttpError":
        content = ""
        try:
            content = (exc.content or b"").decode("utf-8", "ignore").lower()
        except Exception:  # noqa: BLE001
            pass
        if status in (401,):
            return "auth", "Google login expired or was revoked. Sign in with Google again."
        if status == 403 and any(k in content for k in ("ratelimit", "quota", "userratelimit", "dailylimit")):
            return "quota", "Gmail sending limit reached. Try again later."
        if status == 403:
            return "auth", "Gmail refused the request (permission). Sign in with Google again."
        if status == 429:
            return "quota", "Gmail rate limit reached. Try again later."
        if status == 400 and any(k in content for k in ("invalid to", "recipient", "invalid_argument")):
            return "recipient", "Recipient address was rejected as invalid."
        if 500 <= int(status) < 600:
            return "network", "Gmail is temporarily unavailable. Try again later."
        return "other", f"Gmail API error ({status})."
    # SMTP
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return "auth", email_auth.friendly_smtp_error(exc)
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        return "recipient", "Recipient address was rejected by the server (invalid or bounced)."
    if isinstance(exc, smtplib.SMTPSenderRefused):
        return "auth", "The server refused the sender address. Check the account settings."
    if isinstance(exc, smtplib.SMTPResponseException):
        code = exc.smtp_code
        if code in (421, 450, 451, 452, 454) or code == 552 or "quota" in str(exc.smtp_error).lower():
            return "quota", "The mail server is limiting sending (rate or quota). Try again later."
        if code in (550, 551, 553, 554):
            return "recipient", "The server rejected the message or recipient (bounce)."
        return "other", f"Mail server error {code}."
    if isinstance(exc, (ssl.SSLError, smtplib.SMTPNotSupportedError)):
        return "tls", email_auth.friendly_smtp_error(exc)
    if isinstance(exc, (socket.timeout, TimeoutError, smtplib.SMTPServerDisconnected, ConnectionError,
                        socket.gaierror, OSError)):
        return "network", email_auth.friendly_smtp_error(exc)
    return "other", f"Send failed ({type(exc).__name__})."


# ---------------------------------------------------------------------------
# transports
# ---------------------------------------------------------------------------
class MaybeSent(Exception):
    """The connection failed AFTER the message was handed to the server: it may have been delivered.
    The runner treats this as 'needs review' and never retries it automatically."""


_NET_ERRORS = (socket.timeout, TimeoutError, smtplib.SMTPServerDisconnected, ConnectionError)


def _send_gmail(account: Account, msg: EmailMessage) -> None:
    from googleapiclient.discovery import build
    creds = email_auth.get_credentials(account)
    svc = build("gmail", "v1", credentials=creds, cache_discovery=False)
    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
    req = svc.users().messages().send(userId="me", body={"raw": raw})
    try:
        req.execute()
    except _NET_ERRORS as e:          # request was written; the answer never came back
        raise MaybeSent(str(e)) from e


def _send_smtp(account: Account, msg: EmailMessage, timeout: float = 30.0) -> None:
    password = email_auth.get_secret(account.id)
    if password is None:
        raise email_auth.NeedsReauth(f"Password for {account.email} is not available. Re-add the account.")
    s = email_auth.open_smtp(account.smtp_host, account.smtp_port, account.smtp_security, timeout)
    try:
        s.login(account.smtp_username or account.email, password)
        try:
            s.send_message(msg)
        except _NET_ERRORS as e:      # dropped after DATA started: the server may have accepted the message
            raise MaybeSent(str(e)) from e
    finally:
        try:
            s.quit()
        except Exception:  # noqa: BLE001
            s.close()


def send_email(account: Account, to: str, subject: str, body_text: str, body_html: str | None = None,
               unsubscribe_text: str | None = DEFAULT_UNSUBSCRIBE_TEXT,
               reply_to: str | None = None) -> tuple[bool, str | None]:
    if not is_valid_email(to):
        return False, SendError("Recipient address is not a valid email.", "invalid_email")
    try:
        msg = build_message(account, to, subject, body_text, body_html, unsubscribe_text, reply_to)
        if account.provider == "google":
            _send_gmail(account, msg)
        elif account.provider == "smtp":
            _send_smtp(account, msg)
        else:
            return False, SendError("Unknown account type.", "unknown_account")
        return True, None
    except MaybeSent as e:
        log.warning("email send unconfirmed (%s)", type(e.__cause__ or e).__name__)
        return False, SendError("The connection dropped while sending, so it is not known whether the email was "
                                "delivered. Check your Sent folder before retrying.", "timeout", uncertain=True)
    except Exception as e:  # noqa: BLE001
        cat, text = classify_error(e)
        log.warning("email send failed: %s (%s)", cat, type(e).__name__)
        return False, SendError(text, {"auth": "auth", "quota": "quota", "recipient": "recipient"}.get(cat, cat))


# ---------------------------------------------------------------------------
# queue adapter
# ---------------------------------------------------------------------------
def _get(obj: Any, key: str, default: Any = "") -> Any:
    if obj is None:
        return default
    try:
        v = obj[key]
    except (KeyError, IndexError, TypeError):
        v = getattr(obj, key, default)
    return default if v is None else v


def _fallback_merge(text: str, lead: Any) -> str:
    def repl(m: re.Match) -> str:
        return str(_get(lead, m.group(1), m.group(0)) or "")
    return re.sub(r"\{(name|city|niche|phone|website|email)\}", repl, text or "")


def merge(text: str, lead: Any) -> str:
    try:
        from . import outreach  # lazily; may not exist yet
        fn = getattr(outreach, "merge_template", None)
        if fn is not None:
            out = fn(text, lead)
            if isinstance(out, str):
                return out
    except Exception:  # noqa: BLE001
        pass
    return _fallback_merge(text, lead)


class EmailSender:
    """Adapter for the outreach runner: ``send_fn(item, lead) -> (ok, error)``."""

    daily_limit = DEFAULT_DAILY_LIMIT
    delay_range = DEFAULT_DELAY_RANGE

    def __init__(self, account: Account | None = None, repo: Any = None,
                 sender: Callable[..., tuple[bool, str | None]] | None = None,
                 unsubscribe_text: str | None = DEFAULT_UNSUBSCRIBE_TEXT) -> None:
        self.account = account
        self.repo = repo
        self._sender = sender or send_email
        self.unsubscribe_text = unsubscribe_text

    def _account(self, item: Any = None) -> Account | None:
        """The runner names the account per message (rotation); otherwise the fixed / default account."""
        if self.account is not None:
            return self.account
        aid = str(_get(item, "account_id", "") or "")
        if aid:
            acc = email_auth.get_account(aid, self.repo)
            if acc is not None:
                return acc
        return email_auth.get_default_account(self.repo)

    def _suppressed(self, addr: str) -> bool:
        try:
            if self.repo is not None:
                return bool(self.repo.is_suppressed(email=addr))
            from ..db.repo import Repo
            r = Repo()
            try:
                return bool(r.is_suppressed(email=addr))
            finally:
                r.close()
        except Exception:  # noqa: BLE001
            log.exception("suppression check failed; refusing to send")
            return True  # fail closed

    def send_fn(self, item: Any, lead: Any) -> tuple[bool, str | None]:
        to = str(_get(lead, "email", "")).strip()
        if not is_valid_email(to):
            return False, SendError("Lead has no valid email address.", "invalid_email")
        if self._suppressed(to):
            return False, SendError("Address is on the do-not-contact list.", "suppressed")
        account = self._account(item)
        if account is None:
            return False, SendError("No email account connected.", "not_connected")
        if account.needs_reauth:
            return False, SendError(f"Sign in again for {account.email}.", "auth")
        # the subject is merged from lead data (scraped names): a CR/LF must never reach a header (see build_message)
        subject = " ".join(merge(str(_get(item, "subject", "")), lead).split()) or "(no subject)"
        body = merge(str(_get(item, "body", "")), lead)
        if not body.strip():
            return False, "Message body is empty."
        return self._sender(account, to, subject, body, None, self.unsubscribe_text)

    __call__ = send_fn
