"""Dev-only: notification bell / update banner / lockout / live switch screenshots (fake backend, offscreen).
    python -m leadgen.ui.screenshots_announce docs/screens"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QObject, QPoint, Signal
from PySide6.QtGui import QPainter

from . import theme
from .screenshots import grab, pump


class FakeBackend:
    def __init__(self, items=(), update=None):
        self.items, self.update = list(items), update

    def announcements(self):
        return list(self.items)

    def refresh(self):
        return list(self.items)

    def dismiss(self, i):
        self.items = [a for a in self.items if a["id"] != i]

    def update_info(self):
        return self.update

    def live_config(self):
        return None


def _a(i, level, title, body, url=None, ago=3600):
    return {"id": f"s{i}", "title": title, "body": body, "level": level, "url": url, "starts_at": time.time() - ago}


ITEMS = [
    _a(1, "critical", "Pause WhatsApp sending today",
       "WhatsApp is rolling out a change that can restrict new numbers. Keep volume low until we ship a fix.",
       "https://127.0.0.1/status", 600),
    _a(2, "warning", "Google Maps layout changed",
       "Some searches return fewer results. A fix is included in the next update.", None, 7200),
    _a(3, "info", "New: follow-up templates",
       "Schedule a polite follow-up three days after the first message from the Outreach page.",
       "https://127.0.0.1/whats-new", 86400 * 2),
]
UPD = SimpleNamespace(version="1.2.0", download_url="https://127.0.0.1/download",
                      notes="Faster search, follow-up templates, bug fixes.", is_update_available=True,
                      is_mandatory=False)
MAND = SimpleNamespace(version="2.0.0", download_url="https://127.0.0.1/download", notes="",
                       is_update_available=True, is_mandatory=True)


def _window(ctx, items, update=None):
    from .announcements import AnnouncementCenter
    from .main_window import MainWindow
    c = AnnouncementCenter(ctx, FakeBackend(items, update))
    ctx.announcements = c
    w = MainWindow(ctx)
    w.resize(1280, 760)
    w.navigate("dashboard")
    w.show()
    pump(120)
    c.reload_async()
    end = time.monotonic() + 5
    while c.busy or not ctx._workers == set():
        pump(30)
        if time.monotonic() > end:
            break
    pump(200)
    return w, c


def _with_panel(w, path: Path) -> Path:
    panel = w.topbar.bell.open_panel()
    pump(250)
    base = w.grab()
    top = w.mapToGlobal(QPoint(0, 0))
    p = QPainter(base)
    p.drawPixmap(panel.pos() - top, panel.grab())
    p.end()
    base.save(str(path))
    panel.hide()
    return path


def run(out_dir: str) -> list[Path]:
    from ..db.repo import Repo
    from .app import create_app
    from .context import AppContext
    out = Path(out_dir)
    os.environ["LEADGEN_DATA_DIR"] = tempfile.mkdtemp()
    app = create_app([])
    shots: list[Path] = []
    for mode in ("dark", "light"):
        theme.manager().set_mode(mode)
        ctx = AppContext(Repo())
        w, c = _window(ctx, ITEMS)
        shots.append(grab(w, out / f"{mode}-bell-badged.png"))
        shots.append(_with_panel(w, out / f"{mode}-bell-open-several.png"))
        c.mark_all_read()
        pump(100)
        shots.append(grab(w, out / f"{mode}-bell-closed.png"))
        for a in list(c.items):
            c.dismiss(a["id"])
        shots.append(_with_panel(w, out / f"{mode}-bell-open-empty.png"))
        w.close()
        ctx.repo.set_setting("update.dismissed_version", "")
        w, c = _window(ctx, [], UPD)
        shots.append(grab(w, out / f"{mode}-update-banner.png"))
        w.close()
        from .main_window import UpdateLockWindow
        lw = UpdateLockWindow(ctx, MAND)
        lw.resize(1100, 700)
        lw.show()
        pump(150)
        shots.append(grab(lw, out / f"{mode}-update-lockout.png"))
        lw.close()
        w, c = _window(ctx, [])
        w.navigate("settings")
        pump(200)
        page = w.current_page()
        page.show_section("general")
        pump(200)
        from PySide6.QtWidgets import QScrollArea
        for sa in page.findChildren(QScrollArea):
            sa.verticalScrollBar().setValue(sa.verticalScrollBar().maximum())
        pump(150)
        shots.append(grab(w, out / f"{mode}-settings-live-switch.png"))
        w.close()
        ctx.wait_all(1000)
    return shots


if __name__ == "__main__":
    for p in run(sys.argv[1] if len(sys.argv) > 1 else "docs/screens"):
        print(p)
