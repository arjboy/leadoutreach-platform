"""SSRF guard for fetching URLs that come from untrusted data (websites scraped from Google Maps or imported files).

What it stops: non-http(s) schemes, URLs with embedded credentials, and any connection to a loopback, private,
link-local (incl. the 169.254.169.254 cloud-metadata address), multicast, reserved or otherwise non-public address,
whether the URL names it directly (127.0.0.1, [::1], 0x7f000001, 2130706433, localhost) or a DNS name resolves to it.
The address check happens at CONNECT time on the address actually used (see ``guarded_create_connection``), so a DNS
answer that changes between a pre-check and the connection (DNS rebinding) or a redirect to an internal host is
refused too. Response size and total time are capped.

What it does not do: it does not make an untrusted site safe to render, and it ignores system proxy settings for
these requests (a proxy would be the peer address the guard sees).
"""
from __future__ import annotations

import ipaddress
import socket
import time
from typing import Any
from urllib.parse import urljoin, urlsplit

MAX_BYTES = 2 * 1024 * 1024
MAX_SECONDS = 20.0
MAX_REDIRECTS = 3
ALLOWED_SCHEMES = ("http", "https")


class UnsafeURL(ValueError):
    """The URL points somewhere LeadGen must not fetch."""


def is_public_ip(ip: str | ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    try:
        a = ipaddress.ip_address(ip) if isinstance(ip, str) else ip
    except ValueError:
        return False
    if isinstance(a, ipaddress.IPv6Address):
        if a.ipv4_mapped is not None:                       # ::ffff:127.0.0.1
            return is_public_ip(a.ipv4_mapped)
        if a.sixtofour is not None and not is_public_ip(a.sixtofour):
            return False
        if a.teredo is not None:
            return False
    return bool(a.is_global) and not (a.is_multicast or a.is_loopback or a.is_link_local or a.is_private
                                      or a.is_reserved or a.is_unspecified)


def _literal_ip(host: str) -> str | None:
    """The IP a host string denotes when it is an address literal, incl. the obfuscated forms browsers/inet_aton accept
    (decimal 2130706433, hex 0x7f000001, octal, short 127.1). None for a normal DNS name."""
    h = host.strip("[]")
    try:
        return str(ipaddress.ip_address(h))
    except ValueError:
        pass
    try:
        return socket.inet_ntoa(socket.inet_aton(h))
    except (OSError, ValueError):
        return None


def check_url(url: str) -> tuple[str, str, int]:
    """Static (no DNS) validation. Returns (scheme, host, port) or raises UnsafeURL."""
    try:
        parts = urlsplit((url or "").strip())
        port = parts.port
    except ValueError as e:
        raise UnsafeURL("malformed URL") from e
    scheme = parts.scheme.lower()
    if scheme not in ALLOWED_SCHEMES:
        raise UnsafeURL(f"scheme '{scheme}' is not allowed")
    if parts.username is not None or parts.password is not None:
        raise UnsafeURL("URLs with credentials are not allowed")
    host = (parts.hostname or "").strip().rstrip(".").lower()
    if not host:
        raise UnsafeURL("URL has no host")
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal", ".lan", ".home.arpa")):
        raise UnsafeURL("local host names are not allowed")
    lit = _literal_ip(host)
    if lit is not None and not is_public_ip(lit):
        raise UnsafeURL("private or local addresses are not allowed")
    return scheme, host, port or (443 if scheme == "https" else 80)


def resolve_public(host: str, port: int) -> list[tuple]:
    """getaddrinfo results for host, requiring EVERY address to be public (one private answer refuses the host)."""
    lit = _literal_ip(host)
    if lit is not None:
        if not is_public_ip(lit):
            raise UnsafeURL("private or local addresses are not allowed")
        infos = socket.getaddrinfo(lit, port, type=socket.SOCK_STREAM)
    else:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not infos:
        raise UnsafeURL("host did not resolve")
    for info in infos:
        if not is_public_ip(info[4][0]):
            raise UnsafeURL("host resolves to a private or local address")
    return infos


def guarded_create_connection(address: tuple[str, int], timeout: Any = None, source_address: Any = None,
                              socket_options: Any = None) -> socket.socket:
    """socket.create_connection that refuses non-public peers. Drop-in for urllib3's connection factory."""
    host, port = address
    infos = resolve_public(host.strip("[]"), port)
    last: Exception | None = None
    for af, st, proto, _canon, sa in infos:
        sock = None
        try:
            sock = socket.socket(af, st, proto)
            for opt in socket_options or ():
                sock.setsockopt(*opt)
            if timeout is not None and timeout is not socket._GLOBAL_DEFAULT_TIMEOUT:
                sock.settimeout(timeout)
            if source_address:
                sock.bind(source_address)
            sock.connect(sa)
            return sock
        except OSError as e:
            last = e
            if sock is not None:
                sock.close()
    raise last or OSError("could not connect")


def make_session():
    """requests.Session whose every connection goes through ``guarded_create_connection``."""
    import requests
    from requests.adapters import HTTPAdapter
    from urllib3.connection import HTTPConnection, HTTPSConnection
    from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool
    from urllib3.exceptions import NewConnectionError

    def guarded_new_conn(self):
        try:
            return guarded_create_connection((self._dns_host, self.port), self.timeout, self.source_address,
                                             self.socket_options)
        except UnsafeURL as e:
            raise NewConnectionError(self, f"blocked: {e}") from e
        except OSError as e:
            raise NewConnectionError(self, f"could not connect: {e}") from e

    class _Http(HTTPConnection):
        _new_conn = guarded_new_conn

    class _Https(HTTPSConnection):
        _new_conn = guarded_new_conn

    class _HttpPool(HTTPConnectionPool):
        ConnectionCls = _Http

    class _HttpsPool(HTTPSConnectionPool):
        ConnectionCls = _Https

    class _Adapter(HTTPAdapter):
        def init_poolmanager(self, *a, **kw):
            super().init_poolmanager(*a, **kw)
            self.poolmanager.pool_classes_by_scheme = {"http": _HttpPool, "https": _HttpsPool}

    s = requests.Session()
    s.trust_env = False                 # ignore HTTP(S)_PROXY / .netrc for untrusted URLs
    s.max_redirects = MAX_REDIRECTS
    s.mount("http://", _Adapter())
    s.mount("https://", _Adapter())
    return s


class Page:
    """Minimal response: status, lower-cased headers and text (capped)."""

    def __init__(self, status_code: int, headers: dict, text: str, url: str) -> None:
        self.status_code, self.headers, self.text, self.url = status_code, headers, text, url


def safe_get(session, url: str, timeout: float = 8.0, headers: dict | None = None,
             max_bytes: int = MAX_BYTES, max_seconds: float = MAX_SECONDS) -> Page:
    """GET with per-hop URL validation, manual redirects, a size cap and an overall deadline.

    ``session`` must be a real requests session built by ``make_session`` for the connect-time guard; any other
    object with ``get(url, timeout=, headers=)`` (a test double) only gets the static checks."""
    deadline = time.monotonic() + max_seconds
    cur = url
    real = hasattr(session, "adapters") and hasattr(session, "max_redirects")
    for _hop in range(MAX_REDIRECTS + 1):
        check_url(cur)
        if not real:
            r = session.get(cur, timeout=timeout, headers=headers)
            return Page(r.status_code, {k.lower(): v for k, v in dict(r.headers).items()}, r.text, cur)
        r = session.get(cur, timeout=timeout, headers=headers, stream=True, allow_redirects=False)
        try:
            if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                cur = urljoin(cur, r.headers["location"])
                continue
            buf = bytearray()
            for chunk in r.iter_content(65536):
                buf += chunk
                if len(buf) > max_bytes:
                    del buf[max_bytes:]
                    break
                if time.monotonic() > deadline:
                    break
            enc = r.encoding or "utf-8"
            try:
                text = bytes(buf).decode(enc, errors="replace")
            except LookupError:
                text = bytes(buf).decode("utf-8", errors="replace")
            return Page(r.status_code, {k.lower(): v for k, v in dict(r.headers).items()}, text, cur)
        finally:
            r.close()
    raise UnsafeURL("too many redirects")
