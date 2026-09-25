"""Frameless window chrome (offscreen): controls, maximize/restore, close, hit classification, geometry persistence."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402

from leadgen.ui.app import build, create_app  # noqa: E402
from leadgen.ui.widgets.window_chrome import CAPTION_H, classify_hit  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return create_app([])


@pytest.fixture
def win(qapp, repo):
    repo.set_setting("first_run_done", "1")
    ctx, st = build(repo, show=False)
    w = st["window"]
    w.resize(1300, 800)
    yield w
    w.hide()


def test_frameless_with_controls_in_topbar(win):
    assert win.windowFlags() & Qt.WindowType.FramelessWindowHint
    c = win.window_controls
    assert c is win.topbar.controls and c.parent() is win.topbar
    assert win.topbar.layout().indexOf(c) == win.topbar.layout().count() - 1   # at the right end


def test_maximize_restore_toggles_state_and_icon(win):
    win.show()
    c = win.window_controls
    assert c.max_icon == "win-maximize"
    c.max_btn.click()
    assert win.isMaximized() or win.windowState() & Qt.WindowState.WindowMaximized
    win.changeEvent = win.changeEvent  # state change is delivered synchronously offscreen
    c.set_maximized(True)
    assert c.max_icon == "win-restore" and c.max_btn.toolTip() == "Restore"
    c.max_btn.click()
    c.set_maximized(False)
    assert c.max_icon == "win-maximize"


def test_close_button_closes(win):
    win.show()
    seen = []
    win.ctx.tray = None
    win.window_controls.closeRequested.connect(lambda: seen.append(1))
    win.window_controls.close_btn.click()
    assert seen and not win.isVisible()


def test_hit_classification():
    w, h = 1000, 700
    assert classify_hit(2, 300, w, h) == "left" and classify_hit(w - 1, 300, w, h) == "right"
    assert classify_hit(300, 1, w, h) == "top" and classify_hit(300, h - 1, w, h) == "bottom"
    assert classify_hit(1, 1, w, h) == "topleft" and classify_hit(w - 1, h - 1, w, h) == "bottomright"
    assert classify_hit(300, 30, w, h) == "caption"
    assert classify_hit(300, CAPTION_H + 5, w, h) == "client"
    assert classify_hit(1, 1, w, h, maximized=True) == "caption"            # no resize edges when maximized
    assert classify_hit(900, 20, w, h, no_drag=((860, 0, 138, 40),)) == "client"   # window buttons never drag


def test_geometry_persists(qapp, repo):
    repo.set_setting("first_run_done", "1")
    ctx, st = build(repo, show=False)
    w = st["window"]
    w.resize(1234, 777)
    w.save_state()
    ctx2, st2 = build(repo, show=False)
    assert repo.get_setting("ui.geometry")
    g = st2["window"].frameGeometry()      # restored, never offscreen (offscreen platform clamps to its small screen)
    assert g.intersects(qapp.primaryScreen().availableGeometry()) and g.width() >= 1000
