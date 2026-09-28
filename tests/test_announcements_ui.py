"""Offscreen tests: notification bell, live push, update banner + mandatory lockout, the live switch. Fakes only:
no network, no licensing package, no real websocket."""
import threading
import time
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, QEventLoop, QObject, Signal
from PySide6.QtWidgets import QApplication

from leadgen.services import live_announcements as la
from leadgen.ui import announcements as am
from leadgen.ui.app import build, create_app
from leadgen.ui.context import AppContext


def pump(ms=30):
    end = time.monotonic() + ms / 1000
    while time.monotonic() < end:
        QCoreApplication.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 10)
        time.sleep(0.002)


def wait_for(cond, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        pump(20)
        if cond():
            return True
    raise AssertionError("condition not met")


def ann(i, level="info", url=None, title=None):
    return {"id": f"a{i}", "title": title or f"Title {i}", "body": f"Body {i}", "level": level, "url": url,
            "starts_at": time.time() - 3600}


def upd(latest="9.0.0", mandatory=False, url="https://example.com/dl", notes="New things", state=None,
        seconds_left=None, enforce_after=None):
    return SimpleNamespace(version=latest, download_url=url, notes=notes,
                           is_update_available=True, is_mandatory=mandatory,
                           state=state or ("blocked" if mandatory else "available"),
                           seconds_left=seconds_left, enforce_after=enforce_after)


class FakeBackend:
    def __init__(self, items=(), update=None):
        self.items, self.update = list(items), update
        self.dismissed, self.refresh_calls, self.threads = [], 0, []
        self.refresh_items = None
        self.cfg = ("https://lic.example.com", lambda: "tok")
        self.last_refresh = None

    def announcements(self):
        self.threads.append(threading.current_thread())
        return [a for a in self.items if a["id"] not in self.dismissed]

    def refresh(self):
        self.threads.append(threading.current_thread())
        now = time.monotonic()                      # mimic the client's 30 s rate limit: cached list, no call
        if self.last_refresh is None or now - self.last_refresh >= 30:
            self.last_refresh = now
            self.refresh_calls += 1
            if self.refresh_items is not None:
                self.items = list(self.refresh_items)
        return self.announcements()

    def dismiss(self, i):
        self.dismissed.append(i)

    def update_info(self):
        return self.update

    def live_config(self):
        return self.cfg


class FakeLive(QObject):
    announcementReceived = Signal(dict)
    refreshRequested = Signal()
    stateChanged = Signal(str)

    def __init__(self, *a):
        super().__init__()
        self.args, self.started, self.stopped = a, 0, 0

    def start(self):
        self.started += 1

    def stop(self):
        self.stopped += 1


@pytest.fixture
def ctx(repo):
    create_app([])
    c = AppContext(repo)
    yield c
    c.wait_all(3000)
    for w in QApplication.topLevelWidgets():
        w.close()
        w.deleteLater()
    pump(20)


def center(ctx, backend, lives=None, tray=None):
    def factory(*a):
        lv = FakeLive(*a)
        if lives is not None:
            lives.append(lv)
        return lv
    c = am.AnnouncementCenter(ctx, backend, live_factory=factory,
                              tray_notify=(lambda t, b: tray.append((t, b))) if tray is not None else None)
    ctx.announcements = c
    return c


def window(ctx):
    from leadgen.ui.main_window import MainWindow
    w = MainWindow(ctx)
    w.resize(1300, 800)
    w.show()
    pump(80)                     # let the window activation settle (a popup opened earlier would be closed by it)
    return w


def test_bell_badge_list_dismiss_mark_all(ctx):
    be = FakeBackend([ann(1, "critical"), ann(2, "warning", url="https://x.example/p"), ann(3)])
    c = center(ctx, be)
    w = window(ctx)
    c.start()
    wait_for(lambda: len(c.items) == 3 and not c.busy)
    bell = w.topbar.bell
    assert bell.isVisible() and bell.badge.isVisible() and bell.badge.text() == "3"
    panel = bell.open_panel()
    wait_for(lambda: not c.busy)
    assert panel.isVisible() and len(panel.rows) == 3
    assert [r.level for r in panel.rows] == ["critical", "warning", "info"]
    assert panel.rows[0].link_btn is None and panel.rows[1].link_btn is not None
    panel.rows[0].dismiss_btn.click()
    assert be.dismissed == ["a1"] and len(panel.rows) == 2 and bell.badge.text() == "2"
    panel.mark_all.click()
    assert not bell.badge.isVisible() and c.unread_count == 0 and not panel.mark_all.isEnabled()
    for r in list(panel.rows):
        r.dismiss_btn.click()
    assert panel.empty.isVisibleTo(panel) and not panel.scroll.isVisibleTo(panel)


def test_refresh_on_open_is_off_ui_thread_and_rate_limited(ctx):
    be = FakeBackend([ann(1)])
    c = center(ctx, be)
    w = window(ctx)
    be.refresh_items = [ann(1), ann(2)]
    bell = w.topbar.bell
    bell.open_panel()
    assert c.busy                                   # loading state while the worker runs
    assert bell.panel.loading.isVisibleTo(bell.panel)
    wait_for(lambda: not c.busy)
    assert be.refresh_calls == 1 and len(c.items) == 2
    assert all(t is not threading.main_thread() for t in be.threads)
    bell.open_panel()                                # closes
    bell.open_panel()                                # re-opens within 30 s: the client returns the cache
    wait_for(lambda: not c.busy)
    assert be.refresh_calls == 1


def test_live_message_toast_badge_and_critical_tray(ctx):
    lives, tray = [], []
    be = FakeBackend([])
    c = center(ctx, be, lives, tray)
    w = window(ctx)
    c.start()
    wait_for(lambda: not c.busy)
    assert len(lives) == 1 and lives[0].started == 1
    lives[0].announcementReceived.emit(ann(7, "info"))
    assert c.unread_count == 1 and w.topbar.bell.badge.text() == "1"
    assert ctx.toasts.history[-1][0] == "info" and "Title 7" in ctx.toasts.history[-1][1] and not tray
    lives[0].announcementReceived.emit(ann(8, "critical", title="Stop sending"))
    assert ctx.toasts.history[-1][0] == "danger" and tray == [("Stop sending", "Body 8")]
    lives[0].announcementReceived.emit(ann(8, "critical"))       # duplicate id: ignored
    assert c.unread_count == 2 and len(tray) == 1
    lives[0].refreshRequested.emit()                              # "refresh": one online check
    wait_for(lambda: be.refresh_calls == 1)


def test_stop_live_on_relock_and_shutdown(ctx):
    lives = []
    c = center(ctx, FakeBackend([ann(1)]), lives)
    c.start()
    wait_for(lambda: not c.busy)
    c.relock()
    assert lives[0].stopped == 1 and c.live is None and c.items == []
    c.unlocked()
    wait_for(lambda: len(lives) == 2)
    c.shutdown()
    assert lives[1].stopped == 1 and c.live is None
    c.start_live()
    assert len(lives) == 2                                        # closed: never restarts


def test_dev_channel_is_inert(ctx):
    lives = []
    c = center(ctx, None, lives)
    w = window(ctx)
    c.start()
    pump(50)
    assert not lives and not c.enabled and not w.topbar.bell.isVisible() and not w.update_banner.isVisible()


def test_switch_toggles_the_connection(ctx):
    from leadgen.ui.widgets.live_toggle import LiveAnnouncementsToggle
    lives = []
    c = center(ctx, FakeBackend([]), lives)
    t = LiveAnnouncementsToggle(ctx)
    assert t.box.isChecked() and la.is_enabled(ctx.repo)            # default on
    c.start()
    wait_for(lambda: len(lives) == 1)
    t.box.setChecked(False)
    assert ctx.repo.get_setting("live_announcements") == "0" and lives[0].stopped == 1 and c.live is None
    t.box.setChecked(True)
    assert len(lives) == 2 and lives[1].started == 1
    assert LiveAnnouncementsToggle(ctx).box.isChecked()


def test_setting_off_means_no_live_and_no_tray(ctx):
    lives, tray = [], []
    ctx.set_setting("live_announcements", "0")
    c = center(ctx, FakeBackend([]), lives, tray)
    c.start()
    wait_for(lambda: not c.busy)
    assert not lives and not tray


def test_update_banner_and_dismiss(ctx, monkeypatch):
    opened = []
    monkeypatch.setattr(am, "_qt_open", lambda u: opened.append(u) or True)
    c = center(ctx, FakeBackend([], upd()))
    w = window(ctx)
    c.start()
    wait_for(lambda: w.update_banner.isVisible())
    b = w.update_banner
    assert "9.0.0 is available" in b.text.text() and b.notes_btn.isVisibleTo(b)
    b.download_btn.click()
    assert opened == ["https://example.com/dl"]
    b.close_btn.click()
    assert not b.isVisible()
    c.reload_async()
    wait_for(lambda: not c.busy)
    assert not b.isVisible()                                         # stays dismissed for this version
    c._update = upd("9.1.0")
    c.updateChanged.emit()
    assert b.isVisible()                                             # a newer one shows again


def test_update_countdown_banner_cannot_be_dismissed_then_locks_out(ctx):
    import time as _t

    from leadgen.ui.main_window import UpdateLockWindow

    left = 3 * 86400 + 4 * 3600
    c = center(ctx, FakeBackend([], upd(state="countdown", seconds_left=left,
                                       enforce_after=_t.time() + left)))
    w = window(ctx)
    c.start()
    wait_for(lambda: w.update_banner.isVisible())
    b = w.update_banner
    assert "is required" in b.text.text() and "3d 4h" in b.text.text() and "update now" in b.text.text()
    assert b.close_btn.isHidden()                                     # a required-update countdown can't be dismissed
    assert b.property("notice") == "warning"
    got = []
    c.mandatoryUpdate.connect(got.append)
    c._update = upd(state="blocked", mandatory=True)                  # enforce_after passed
    c.updateChanged.emit()
    c._apply([], c._update)
    wait_for(lambda: bool(got))
    assert c.update_banner_info() is None                             # the lockout takes over, not the banner
    win = UpdateLockWindow(ctx, got[0])
    win.show()
    assert "no longer supported" in win.page.banner_text.text()


def test_banner_hides_download_for_non_http_url(ctx):
    c = center(ctx, FakeBackend([], upd(url="file:///c:/evil.exe")))
    w = window(ctx)
    c.start()
    wait_for(lambda: w.update_banner.isVisible())
    assert not w.update_banner.download_btn.isVisibleTo(w.update_banner)


def test_links_open_http_only(ctx, monkeypatch):
    opened = []
    monkeypatch.setattr(am, "_qt_open", lambda u: opened.append(u) or True)
    assert am.open_url("https://a.example/x") and am.open_url("http://a.example")
    for bad in ("file:///c:/x", "javascript:alert(1)", "smb://h/s", "ms-msdt:x", "", None, "ftp://h"):
        assert not am.open_url(bad)
    assert opened == ["https://a.example/x", "http://a.example"]
    c = center(ctx, FakeBackend([ann(1, url="file:///c:/x"), ann(2, url="https://ok.example")]))
    w = window(ctx)
    c.start()
    wait_for(lambda: len(c.items) == 2)
    panel = w.topbar.bell.open_panel()
    links = [r.link_btn for r in panel.rows]
    assert sum(1 for x in links if x is not None) == 1                # the file: link gets no button
    [x for x in links if x][0].click()
    assert opened[-1] == "https://ok.example"


def test_mandatory_update_lockout(ctx):
    from leadgen.ui.main_window import UpdateLockWindow
    got = []
    c = center(ctx, FakeBackend([], upd(mandatory=True)))
    c.mandatoryUpdate.connect(got.append)
    c.start()
    wait_for(lambda: bool(got))
    assert c.update_banner_info() is None                             # the banner is not used for a lockout
    win = UpdateLockWindow(ctx, got[0])
    win.show()
    p = win.page
    assert "no longer supported" in p.banner_text.text() and p.download_btn.isVisibleTo(p)
    quits = []
    win.quitRequested.connect(lambda: quits.append(1))
    p.quit_btn.click()
    assert quits == [1]
    c.reload_async()
    wait_for(lambda: not c.busy)
    assert len(got) == 1                                              # signalled once


def test_lock_page_download_is_http_only(ctx):
    from leadgen.ui.pages.update_lock import UpdateLockPage
    p = UpdateLockPage(upd(mandatory=True, url="file:///x"))
    assert p.download_btn.isHidden()


def test_build_wires_center_dev(repo):
    create_app([])
    repo.set_setting("first_run_done", "1")
    ctx, st = build(repo, show=False)                                  # dev/no backend: inert
    assert not ctx.announcements.enabled
    if st["window"] is not None:
        assert not st["window"].topbar.bell.isVisible()
        st["window"].close()
    ctx.announcements.shutdown()
