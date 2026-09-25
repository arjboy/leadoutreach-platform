"""Plain-language license errors."""
from __future__ import annotations

from .. import branding

MESSAGES = {
    "bad_key_format": "That license key doesn't look right. Check it for typos (keys look like LOUT-XXXX-XXXX-XXXX-XXXX-XXXX).",
    "key_not_found": "That license key was not recognised. Check it for typos or contact support.",
    "key_already_used": "This license key has already been used on another computer. Each key works on one computer only.",
    "revoked": "This license has been revoked. Please contact support.",
    "expired": "Your license has expired. Please enter a new key to keep using LeadGen.",
    "machine_mismatch": "This license is registered to a different computer. Please activate again or contact support.",
    "no_transfers_left": "This license has no transfers left, so it can't be moved to another computer. Please contact support.",
    "rate_limited": "Too many attempts. Please wait a few minutes and try again.",
    "network": "Could not reach the license server. Check your internet connection and try again.",
    "clock_tampered": "Your computer's clock looks wrong (it moved backwards). Fix the date and time, then reconnect to the internet.",
    "not_activated": "LeadGen is not activated yet. Enter your license key to begin.",
    "tampered": "The stored license is damaged or was modified. Please activate again.",
    "offline_expired": "LeadGen needs to check your license online. Connect to the internet and try again.",
    "integrity": "LeadGen's files were modified. Please reinstall the app.",
    "server_error": "The license server had a problem. Please try again later.",
    "bad_token": "The license data is not valid. Please activate again.",
    "update_required": f"This version of {branding.APP_NAME} is no longer supported. Please update the app to activate a "
                       "license.",
    "bad_request": "The license request was not understood. Please update LeadGen and try again.",
}


class LicenseError(Exception):
    def __init__(self, code: str, message: str | None = None):
        self.code = code
        self.message = message or MESSAGES.get(code, "License problem: " + code)
        super().__init__(self.message)


def message_for(code: str) -> str:
    return MESSAGES.get(code, "License problem: " + code)
