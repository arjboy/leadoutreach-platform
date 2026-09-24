import re
from urllib.parse import quote

MIN_LEN = 8
MAX_LEN = 15
NATIONAL_LEN = 10


def normalize_phone(raw: object, default_country_code: str = "91") -> str:
    if raw is None:
        return ""
    digits = re.sub(r"\D", "", str(raw))
    digits = digits.lstrip("0")
    if not digits:
        return ""
    cc = re.sub(r"\D", "", default_country_code or "")
    if len(digits) == NATIONAL_LEN:
        digits = cc + digits
    if not (MIN_LEN <= len(digits) <= MAX_LEN):
        return ""
    return digits


def display_phone(phone_norm: str, default_country_code: str = "91") -> str:
    if not phone_norm:
        return ""
    cc = re.sub(r"\D", "", default_country_code or "")
    if cc and phone_norm.startswith(cc) and len(phone_norm) == len(cc) + NATIONAL_LEN:
        n = phone_norm[len(cc):]
        return f"+{cc} {n[:5]} {n[5:]}"
    return f"+{phone_norm}"


def wa_link(phone_norm: str, text: str = "") -> str:
    if not phone_norm:
        return ""
    url = f"https://wa.me/{phone_norm}"
    if text:
        url += f"?text={quote(text, safe='')}"
    return url
