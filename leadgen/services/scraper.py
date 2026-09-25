"""Google Maps scraping engine (no Qt). Ported from the SoClose GoogleMapScraper logic."""
from __future__ import annotations

import os
import random
import re
import threading
import time
from pathlib import Path
from typing import Callable
from urllib.parse import quote, urlsplit

from bs4 import BeautifulSoup

from . import usage_meter
from .phone import normalize_phone
from .scoring import score_lead

PAGE_LOAD_TIMEOUT = 15.0
SCROLL_PAUSE = 1.5
MAX_SCROLL_STALLS = 8
MAX_SCROLL_ITERATIONS = 400

_BLOCK_MARKERS = ("recaptcha", "unusual traffic", "/sorry/", "our systems have detected")
BLOCK_MESSAGE = (
    "Google blocked the scraper (unusual-traffic / CAPTCHA / consent page). "
    "Wait a while, switch network, or try again later with lower volume. Leads found so far were saved."
)


class BlockedError(Exception):
    pass


class _Cancelled(Exception):
    pass


class _PlanLimit(Exception):
    """A plan limit (leads per day / month, searches per day) is used up: stop cleanly, keep what was saved."""

    def __init__(self, name: str) -> None:
        super().__init__(name)
        self.name = name


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------

def build_query_url(niche: str, city: str) -> str:
    query = f"{niche.strip()} in {city.strip()}"
    return "https://www.google.com/maps/search/" + quote(query, safe="")


_ICON_RE = re.compile("[-]")


def _clean(text: str | None) -> str | None:
    """Strip Maps icon-font glyphs (private-use chars) that prefix phone/address text."""
    if text is None:
        return None
    return _ICON_RE.sub("", text).strip() or None


def _with_hl(url: str) -> str:
    if "hl=" in url:
        return url
    return url + ("&" if "?" in url else "?") + "hl=en"


_GOOGLE_HOST = re.compile(r"^(?:www\.|maps\.)?google\.[a-z]{2,3}(?:\.[a-z]{2})?$")


def is_maps_place_link(href: str) -> bool:
    """Only Google Maps listing links are ever opened in the automated browser: the page is third-party content, so
    an anchor pointing anywhere else must not steer the driver to an arbitrary site."""
    if "/maps/place/" not in href:
        return False
    if href.startswith("/") and not href.startswith("//"):
        return True
    p = urlsplit(href)
    return p.scheme == "https" and bool(_GOOGLE_HOST.match((p.hostname or "").lower()))


def parse_feed_links(html: str) -> list[str]:
    soup = BeautifulSoup(html or "", "html.parser")
    seen: dict[str, None] = {}
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if is_maps_place_link(href):
            seen.setdefault(href, None)
    return list(seen)


def parse_place_html(html: str) -> dict:
    data: dict = {"name": None, "address": None, "website": None, "phone": None,
                  "schedule": None, "rating": None, "reviews": None}
    soup = BeautifulSoup(html or "", "html.parser")

    h1 = soup.find("h1")
    if h1:
        data["name"] = h1.get_text(strip=True) or None

    container = soup.find("div", class_="F7nice")
    if container:
        el = container.find(attrs={"aria-label": re.compile(r"stars?", re.I)})
        if el:
            m = re.search(r"(\d+(?:[.,]\d+)?)", el["aria-label"])
            if m:
                data["rating"] = float(m.group(1).replace(",", "."))
        el = container.find(attrs={"aria-label": re.compile(r"review", re.I)})
        if el:
            m = re.search(r"([\d,\.]+)", el["aria-label"])
            if m:
                digits = re.sub(r"\D", "", m.group(1))
                if digits:
                    data["reviews"] = int(digits)

    for div in soup.find_all("div", attrs={"aria-label": True}):
        label = div["aria-label"]
        if "Information for" in label:
            btn = div.find("button", attrs={"data-item-id": "address"})
            if btn:
                data["address"] = _clean(btn.get_text(strip=True))
            a_tag = div.find("a", attrs={"data-item-id": "authority"})
            if a_tag and a_tag.get("href"):
                data["website"] = a_tag["href"]
            for button in div.find_all("button", attrs={"aria-label": True}):
                if "Phone" in button["aria-label"]:
                    data["phone"] = _clean(button.get_text(strip=True))
                    break
        elif "opening hours" in label.lower() or "open hours" in label.lower():
            first = label.split(".")[0]
            if first:
                data["schedule"] = first.replace(",", " ->")
    return data


def _is_block(html: str, url: str = "") -> bool:
    u = (url or "").lower()
    if "consent.google." in u or "google.com/sorry" in u:
        return True
    low = (html or "").lower()
    return any(m in low for m in _BLOCK_MARKERS)


# ---------------------------------------------------------------------------
# Chrome detection / driver
# ---------------------------------------------------------------------------

def _find_chrome() -> str | None:
    if os.name == "nt":
        try:
            import winreg
            for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                for sub in (r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe",
                            r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe"):
                    try:
                        with winreg.OpenKey(hive, sub) as k:
                            val, _ = winreg.QueryValueEx(k, "")
                            if val and Path(val).exists():
                                return val
                    except OSError:
                        continue
        except ImportError:
            pass
        roots = [os.environ.get(v) for v in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")]
        for r in filter(None, roots):
            for rel in (r"Google\Chrome\Application\chrome.exe", r"Chromium\Application\chrome.exe"):
                p = Path(r) / rel
                if p.exists():
                    return str(p)
        return None
    import shutil
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome"):
        w = shutil.which(name)
        if w:
            return w
    return None


def create_driver(headless: bool = True):
    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options

    opts = Options()
    opts.add_argument("--disable-blink-features=AutomationControlled")
    opts.add_argument("--lang=en")
    opts.add_argument("--no-first-run")
    opts.add_argument("--no-default-browser-check")
    opts.add_experimental_option("excludeSwitches", ["enable-logging", "enable-automation"])
    opts.add_experimental_option("useAutomationExtension", False)
    if headless:
        opts.add_argument("--headless=new")
        opts.add_argument("--window-size=1920,1080")
    driver = webdriver.Chrome(options=opts)  # Selenium Manager resolves chromedriver
    if not headless:
        try:
            driver.maximize_window()
        except Exception:
            pass
    driver.set_page_load_timeout(30)
    return driver


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------

class MapsScraper:
    def __init__(self, repo, *, headless: bool = True, delay: tuple[float, float] = (2.0, 4.0),
                 default_cc: str = "91", score_threshold: float = 4.0,
                 on_log: Callable[[str], None] | None = None,
                 on_progress: Callable[[int, int, str], None] | None = None,
                 on_lead: Callable[[int, str, bool], None] | None = None,
                 driver_factory: Callable[[], object] | None = None,
                 scroll_pause: float = SCROLL_PAUSE, page_timeout: float = PAGE_LOAD_TIMEOUT,
                 project_id: int | None = None) -> None:
        self.repo = repo
        self.project_id = project_id  # None = resolved (active/default project) when run() starts
        self.headless = headless
        self.delay = delay
        self.default_cc = default_cc
        self.score_threshold = score_threshold
        self.on_log = on_log
        self.on_progress = on_progress
        self.on_lead = on_lead
        self._driver_factory = driver_factory or (lambda: create_driver(headless))
        self._scroll_pause = scroll_pause
        self._page_timeout = page_timeout
        self._cancel = threading.Event()
        self._running = threading.Event()  # set = not paused
        self._running.set()

    # ---- control ----
    def cancel(self) -> None:
        self._cancel.set()
        self._running.set()

    def pause(self) -> None:
        self._running.clear()

    def resume(self) -> None:
        self._running.set()

    @staticmethod
    def check_chrome() -> tuple[bool, str]:
        path = _find_chrome()
        if path:
            return True, f"Chrome found: {path}"
        return False, ("Google Chrome was not found. Install Chrome from https://www.google.com/chrome/ "
                       "(scraping drives your local Chrome) and try again.")

    # ---- internals ----
    def _log(self, msg: str) -> None:
        if self.on_log:
            try:
                self.on_log(msg)
            except Exception:
                pass

    def _progress(self, done: int, total: int, text: str) -> None:
        if self.on_progress:
            try:
                self.on_progress(done, total, text)
            except Exception:
                pass

    def _checkpoint(self) -> None:
        while not self._running.is_set():
            if self._cancel.is_set():
                break
            self._running.wait(0.2)
        if self._cancel.is_set():
            raise _Cancelled()

    def _sleep(self, seconds: float) -> None:
        end = time.monotonic() + max(0.0, seconds)
        while True:
            self._checkpoint()
            left = end - time.monotonic()
            if left <= 0:
                return
            time.sleep(min(left, 0.25))

    def _rand_delay(self) -> None:
        lo, hi = self.delay
        self._sleep(random.uniform(lo, hi) if hi > lo else lo)

    def _wait_for(self, driver, pred: Callable[[str], bool]) -> str | None:
        """Poll page source until pred(html) or timeout. Raises BlockedError on block pages."""
        deadline = time.monotonic() + self._page_timeout
        while True:
            self._checkpoint()
            html = driver.page_source or ""
            if _is_block(html, getattr(driver, "current_url", "") or ""):
                raise BlockedError(BLOCK_MESSAGE)
            if pred(html):
                return html
            if time.monotonic() >= deadline:
                return None
            time.sleep(0.25)

    def _collect_links(self, driver, url: str, limit: int | None) -> list[str]:
        driver.get(_with_hl(url))
        html = self._wait_for(driver, lambda h: 'role="feed"' in h or "<h1" in h.lower())
        if html is None:
            self._log("Timed out waiting for search results.")
            return []
        if 'role="feed"' not in html:
            cur = getattr(driver, "current_url", "") or ""
            if is_maps_place_link(cur):  # single result opened directly
                return [cur]
            self._log("No results feed found for this search.")
            return []

        links: dict[str, None] = {}
        stalls = 0
        for _ in range(MAX_SCROLL_ITERATIONS):
            self._checkpoint()
            before = len(links)
            for href in parse_feed_links(driver.page_source):
                links.setdefault(href, None)
            if limit is not None and len(links) >= limit:
                break
            if len(links) == before:
                stalls += 1
                if stalls >= MAX_SCROLL_STALLS:
                    break
            else:
                stalls = 0
            if "you've reached the end of the list" in (driver.page_source or "").lower():
                break
            driver.execute_script(
                "var f=document.querySelector('div[role=\"feed\"]');if(f){f.scrollTop=f.scrollHeight;}")
            self._sleep(self._scroll_pause)
        out = list(links)
        return out[:limit] if limit is not None else out

    def _extract(self, driver, link: str) -> dict:
        driver.get(_with_hl(link))
        html = self._wait_for(driver, lambda h: "<h1" in h.lower())
        if html is None:
            raise TimeoutError("place page did not load")
        # h1 renders before rating/info panel: give them a short grace period (not an error if absent)
        settle = time.monotonic() + min(4.0, self._page_timeout)
        while time.monotonic() < settle:
            src = driver.page_source or ""
            if "Information for" in src and "F7nice" in src:
                break
            self._checkpoint()
            time.sleep(0.25)
        return parse_place_html(driver.page_source or html)

    def _extract_with_retry(self, driver, link: str) -> dict | None:
        for attempt in (1, 2):
            try:
                data = self._extract(driver, link)
                if data.get("name"):
                    return data
                raise ValueError("no name parsed")
            except (BlockedError, _Cancelled):
                raise
            except Exception as exc:
                if attempt == 2:
                    self._log(f"Failed to load place after retry: {exc}")
                    return None
                self._log(f"Retrying page ({exc})")
                self._rand_delay()
        return None

    # ---- main ----
    def run(self, niches: list[str], cities: list[str], *, max_per_query: int | None = None,
            min_rating: float | None = None, skip_no_phone: bool = False) -> dict:
        stats = {"queries": 0, "found": 0, "new": 0, "duplicates": 0, "skipped": 0,
                 "cancelled": False, "error": None, "limit_reached": None, "limit_message": ""}
        meter = usage_meter.meter_for(self.repo)
        pairs = [(n.strip(), c.strip()) for n in niches for c in cities if n.strip() and c.strip()]
        pid = self.project_id if self.project_id is not None else self.repo.resolve_project_id()
        driver = None
        try:
            try:
                driver = self._driver_factory()
            except Exception as exc:
                ok, msg = self.check_chrome()
                stats["error"] = msg if not ok else f"Could not start Chrome: {exc}"
                self._log(stats["error"])
                return stats

            for qi, (niche, city) in enumerate(pairs, 1):
                self._checkpoint()
                lim = meter.reached("searches") or meter.reached("leads_added")
                if lim:                                  # plan limit used up: nothing new may start
                    self._plan_stop(stats, meter, lim)
                    break
                meter.add("searches")
                stats["queries"] += 1
                phase = f"Query {qi}/{len(pairs)}: {niche} in {city}"
                self._log(phase)
                self._progress(0, 0, phase + " - searching")
                sid = self.repo.start_search(niche, city, pid)
                q_found = q_new = 0
                status = "done"
                try:
                    links = self._collect_links(driver, build_query_url(niche, city), max_per_query)
                    self._log(f"{len(links)} places found in results")
                    total = len(links)
                    for i, link in enumerate(links, 1):
                        self._checkpoint()
                        self._progress(i - 1, total, f"{phase} - place {i}/{total}")
                        if self.repo.place_url_exists(link, pid):
                            stats["duplicates"] += 1
                            continue
                        lim = meter.reached("leads_added")
                        if lim:                          # the previous place was finished and saved; stop before the next
                            raise _PlanLimit(lim)
                        try:
                            data = self._extract_with_retry(driver, link)
                        except BlockedError:
                            raise
                        if data is None:
                            stats["skipped"] += 1
                            self._rand_delay()
                            continue
                        stats["found"] += 1
                        q_found += 1
                        if skip_no_phone and not normalize_phone(data.get("phone"), self.default_cc):
                            stats["skipped"] += 1
                        elif min_rating is not None and data.get("rating") is not None \
                                and data["rating"] < min_rating:
                            stats["skipped"] += 1
                        else:
                            lead_id, is_new = self._save(data, link, niche, city, pid)
                            if is_new:
                                meter.add("leads_added")
                                stats["new"] += 1
                                q_new += 1
                            else:
                                stats["duplicates"] += 1
                            if self.on_lead:
                                try:
                                    self.on_lead(lead_id, data["name"], is_new)
                                except Exception:
                                    pass
                        self._progress(i, total, f"{phase} - place {i}/{total}")
                        self._rand_delay()
                except BlockedError as exc:
                    status = "blocked"
                    stats["error"] = str(exc)
                    self._log(stats["error"])
                    return stats
                except _Cancelled:
                    status = "cancelled"
                    stats["cancelled"] = True
                    return stats
                except _PlanLimit as pl:
                    status = "limit"
                    self._plan_stop(stats, meter, pl.name)
                    return stats
                except Exception as exc:  # one bad query must not kill the run
                    status = "error"
                    self._log(f"Query failed: {exc}")
                finally:
                    try:
                        self.repo.finish_search(sid, q_found, q_new, status)
                    except Exception:
                        pass
        except _Cancelled:
            stats["cancelled"] = True
        except Exception as exc:
            stats["error"] = f"Unexpected error: {exc}"
            self._log(stats["error"])
        finally:
            if driver is not None:
                try:
                    driver.quit()
                except Exception:
                    pass
        return stats

    def _plan_stop(self, stats: dict, meter, limit_name: str) -> None:
        stats["limit_reached"] = limit_name
        stats["limit_message"] = meter.message(limit_name)
        if stats["new"]:
            stats["limit_message"] += f" {stats['new']} new lead{'s' if stats['new'] != 1 else ''} saved before it stopped."
        self._log(stats["limit_message"])

    def _save(self, data: dict, link: str, niche: str, city: str,
              project_id: int | None = None) -> tuple[int, bool]:
        phone_norm = normalize_phone(data.get("phone"), self.default_cc)
        lead = {
            "place_url": link,
            "name": data.get("name") or "",
            "phone": data.get("phone") or "",
            "phone_norm": phone_norm,
            "website": data.get("website") or "",
            "address": data.get("address") or "",
            "rating": data.get("rating"),
            "reviews": data.get("reviews"),
            "city": city,
            "niche": niche,
            "source": "maps",
            "score": score_lead(data.get("rating"), data.get("website"), data.get("reviews"),
                                self.score_threshold),
        }
        return self.repo.upsert_lead(lead, project_id if project_id is not None else self.project_id)
