"""Plain-language wording for every machine reason the outreach engine can record (queue error codes / skip reasons /
pause codes). Pure Python; shared by the queue table, the status panel, the pre-flight dialog and the send-log export."""
from __future__ import annotations

REASONS: dict[str, str] = {
    # skips (never sent)
    "opted_out": "Lead opted out", "suppressed": "On the do-not-contact list", "lead_deleted": "Lead was deleted",
    "bad_lead": "Marked as a bad contact", "lead_closed": "Lead already replied or closed",
    "no_phone": "No phone number", "no_email": "No email address", "empty_body": "Message is empty",
    "duplicate": "Duplicate of another message",
    "recently_contacted": "Contacted in the last 24 hours",
    "contact_history": "Already contacted within the contact-history window",
    "cancelled": "Cancelled", "claimed_elsewhere": "Already being sent",
    # failures (definitely not sent)
    "invalid_number": "Not a WhatsApp number", "not_on_whatsapp": "Not on WhatsApp",
    "invalid_email": "Invalid email address", "recipient": "Recipient address rejected (bounce)",
    "rate_limited": "The provider is limiting this account",
    "quota": "Sending limit reached at the provider",
    "logged_out": "Account was logged out", "not_connected": "Account not connected",
    "auth": "Sign-in expired or refused", "network": "Network problem", "tls": "Secure connection problem",
    "send_failed": "Could not send", "send_button_missing": "WhatsApp send button not found",
    "chat_open_timeout": "Chat did not open in time",
    # uncertain (may have been delivered)
    "timeout": "Not confirmed - it may or may not have been delivered",
    "unexpected_error": "Unexpected error - it may or may not have been sent",
    "interrupted": "Interrupted while sending - it may or may not have been delivered",
    "pending_delivery": "Sent, delivery not confirmed yet", "not_confirmed": "Could not confirm the send",
}

# what the user can do about a failure (shown next to the last-failures list)
ADVICE: dict[str, str] = {
    "rate_limited": "Stop for a while and lower the daily volume.",
    "quota": "Wait until the limit resets or use another account.",
    "logged_out": "Link the account again, then retry.",
    "not_connected": "Reconnect the account, then retry.",
    "auth": "Sign in to the account again, then retry.",
    "timeout": "Check the chat / Sent folder, then mark it as sent or retry.",
    "interrupted": "Check the chat / Sent folder, then mark it as sent or retry.",
    "unexpected_error": "Check the chat / Sent folder, then mark it as sent or retry.",
    "invalid_number": "Fix or remove the phone number.", "not_on_whatsapp": "Try email instead.",
    "invalid_email": "Fix or remove the email address.", "recipient": "Check the address; do not retry unchanged.",
    "network": "Check your internet connection, then retry.",
}

UNCERTAIN_CODES = frozenset({"timeout", "unexpected_error", "interrupted"})


def reason_text(code: str | None, raw: str | None = "") -> str:
    """Words for a queue row: prefer the code's wording, else the recorded text, else the code itself."""
    c = (code or "").strip()
    r = (raw or "").strip()
    if c in REASONS and (c not in ("send_failed",) or not r):
        return REASONS[c]
    if r in REASONS:
        return REASONS[r]
    if r:
        return r
    return REASONS.get(c, c.replace("_", " ").capitalize()) if c else ""


def advice_for(code: str | None, raw: str | None = "") -> str:
    c = (code or "").strip() or (raw or "").strip()
    return ADVICE.get(c, "")
