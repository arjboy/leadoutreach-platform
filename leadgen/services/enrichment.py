"""Website enrichment: find contact emails / Instagram handles. Robots.txt-respecting, polite."""
from __future__ import annotations

import html as _html
import random
import re
import time
from urllib import robotparser
from urllib.parse import unquote, urljoin, urlsplit

from bs4 import BeautifulSoup

from .. import entitlements as ents
from . import netguard

USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")
CONTACT_PATHS = ("", "/contact", "/contact-us")

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}")
_SYNTAX_RE = re.compile(r"^[a-z0-9._%+\-]+@[a-z0-9\-]+(\.[a-z0-9\-]+)*\.[a-z]{2,}$")
_BAD_TLDS = {"png", "jpg", "jpeg", "gif", "webp", "svg", "ico", "bmp", "tiff", "css", "js", "woff", "woff2",
             "ttf", "eot", "otf", "pdf", "mp4", "mp3", "zip", "map", "json", "xml", "html", "php"}
_PLACEHOLDER_DOMAINS = ("example.com", "example.org", "domain.com", "yourdomain.com", "email.com",
                        "sentry.io", "sentry.wixpress.com", "wixpress.com", "sentry-next.wixpress.com",
                        "godaddy.com", "test.com", "mysite.com", "yoursite.com")
_PLACEHOLDER_LOCALS = ("your", "name", "email", "yourname", "user", "username", "test", "example", "john.doe",
                       "you", "someone", "sample")
_IG_RE = re.compile(r"https?://(?:www\.)?instagram\.com/([A-Za-z0-9._]{1,30})/?(?:[?#][^\s\"'<>]*)?", re.I)
_IG_RESERVED = {"p", "reel", "reels", "explore", "accounts", "stories", "tv", "direct", "about", "legal",
                "developer", "privacy", "web", "sharer", "share", "embed", "instagram", "login"}


def is_valid_email_syntax(email: str) -> bool:
    e = (email or "").strip().lower()
    if len(e) > 254 or not _SYNTAX_RE.match(e):
        return False
    local, _, domain = e.partition("@")
    if len(local) > 64 or ".." in e or local.startswith(".") or local.endswith("."):
        return False
    return not any(lbl.startswith("-") or lbl.endswith("-") for lbl in domain.split("."))


def _plausible(email: str) -> bool:
    if not is_valid_email_syntax(email):
        return False
    local, _, domain = email.partition("@")
    if domain.rsplit(".", 1)[-1] in _BAD_TLDS:
        return False
    if any(domain == d or domain.endswith("." + d) for d in _PLACEHOLDER_DOMAINS):
        return False
    if local in _PLACEHOLDER_LOCALS or re.fullmatch(r"[0-9a-f]{24,}", local):
        return False
    if re.search(r"@\d+x\.", email):  # retina image names like logo@2x.png
        return False
    return True


def _root(host: str) -> str:
    host = host.lower().split(":")[0]
    if host.startswith("www."):
        host = host[4:]
    return host


def extract_emails_from_html(html: str) -> list[str]:
    found: list[str] = []
    soup = BeautifulSoup(html or "", "html.parser")
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href.lower().startswith("mailto:"):
            addr = unquote(href[7:].split("?")[0])
            for part in re.split(r"[,;]", addr):
                found.append(part.strip())
    text = _html.unescape(html or "")
    found.extend(_EMAIL_RE.findall(text))
    out: list[str] = []
    for e in found:
        e = e.strip().strip(".,;:").lower()
        if e and e not in out and _plausible(e):
            out.append(e)
    return out


def extract_instagram(html: str) -> str | None:
    for m in _IG_RE.finditer(_html.unescape(html or "")):
        handle = m.group(1).rstrip(".")
        if handle.lower() in _IG_RESERVED:
            continue
        return f"https://www.instagram.com/{handle}/"
    return None


def _normalize_site(url: str) -> str:
    url = (url or "").strip()
    if not url:
        return ""
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    return url


def _make_session():
    """A session that can only reach public internet hosts (SSRF guard: see services/netguard.py)."""
    s = netguard.make_session()
    s.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "en-US,en;q=0.9"})
    return s


def _load_robots(session, base: str, timeout: float):
    """Return a callable url->bool. Fetch failures / missing robots.txt mean allowed; 401/403 mean disallowed."""
    rp = robotparser.RobotFileParser()
    try:
        r = netguard.safe_get(session, urljoin(base, "/robots.txt"), timeout=timeout)
        if r.status_code in (401, 403):
            return lambda url: False
        if r.status_code >= 400:
            return lambda url: True
        rp.parse(r.text.splitlines())
    except Exception:
        return lambda url: True
    return lambda url: rp.can_fetch(USER_AGENT, url)


def _fetch_pages(website_url: str, timeout: float, session) -> list[str]:
    site = _normalize_site(website_url)
    if not site:
        return []
    try:
        netguard.check_url(site)          # scraped/imported URLs are untrusted: no localhost, private IPs, odd schemes
    except netguard.UnsafeURL:
        return []
    session = session or _make_session()
    parts = urlsplit(site)
    base = f"{parts.scheme}://{parts.netloc}"
    allowed = _load_robots(session, base, timeout)
    pages: list[str] = []
    for path in CONTACT_PATHS:
        url = site if path == "" else base + path
        try:
            if not allowed(url):
                continue
            r = netguard.safe_get(session, url, timeout=timeout, headers={"User-Agent": USER_AGENT})
            if r.status_code == 200 and "html" in (r.headers.get("content-type", "text/html").lower()):
                pages.append(r.text)
        except Exception:
            continue
    return pages


def _rank(emails: list[str], domain: str) -> list[str]:
    def same(e: str) -> bool:
        d = _root(e.split("@", 1)[1])
        return bool(domain) and (d == domain or d.endswith("." + domain) or domain.endswith("." + d))

    return [e for _, e in sorted(((0 if same(e) else 1, i), e) for i, e in enumerate(emails))]


def _emails_from_pages(pages: list[str], domain: str) -> list[str]:
    emails: list[str] = []
    for html in pages:
        for e in extract_emails_from_html(html):
            if e not in emails:
                emails.append(e)
    return _rank(emails, domain)


def find_emails(website_url: str, timeout: float = 8.0, session=None) -> list[str]:
    pages = _fetch_pages(website_url, timeout, session)
    domain = _root(urlsplit(_normalize_site(website_url)).netloc)
    return _emails_from_pages(pages, domain)


def enrich_leads(repo, lead_ids, on_progress=None, cancel_event=None, session=None,
                 delay: tuple[float, float] = (1.0, 2.5), timeout: float = 8.0) -> dict:
    ents.require_feature("enrichment")
    stats = {"processed": 0, "emails_found": 0, "instagram_found": 0, "skipped": 0, "cancelled": False}
    ids = list(lead_ids)
    session = session or _make_session()
    total = len(ids)
    for i, lid in enumerate(ids, 1):
        if cancel_event is not None and cancel_event.is_set():
            stats["cancelled"] = True
            break
        row = repo.get_lead(int(lid))
        if row is None or not (row["website"] or "").strip() or (row["email"] or "").strip():
            stats["skipped"] += 1
            if on_progress:
                on_progress(i, total, row["name"] if row else "")
            continue
        upd: dict = {}
        try:
            pages = _fetch_pages(row["website"], timeout, session)
            domain = _root(urlsplit(_normalize_site(row["website"])).netloc)
            emails = _emails_from_pages(pages, domain)
            if emails:
                upd["email"] = emails[0]
                stats["emails_found"] += 1
            if not (row["instagram"] or "").strip():
                for h in pages:
                    ig = extract_instagram(h)
                    if ig:
                        upd["instagram"] = ig
                        stats["instagram_found"] += 1
                        break
            if upd:
                repo.update_lead(int(lid), upd)
        except Exception:
            stats["skipped"] += 1
        stats["processed"] += 1
        if on_progress:
            on_progress(i, total, row["name"])
        if i < total and delay[1] > 0:
            time.sleep(random.uniform(*delay))
    return stats
