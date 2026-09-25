"""Offscreen tests for the in-app activation page (wizard step 0 + lock screen). No network: a fake backend, plus the
real LicenseBackend against the in-process reference server for the happy path."""
import time

import pytest
from PySide6.QtCore import QCoreApplication, QEventLoop, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from leadgen import branding, usage_setting
from leadgen.licensing.errors import MESSAGES
from leadgen.licensing.keyformat import ALPHABET, PREFIX, checksum, normalize_key
from leadgen.ui import app as ui_app
from leadgen.ui.app import create_app
from leadgen.ui.context import AppContext
from leadgen.ui.pages import activation as act
from leadgen.ui.pages.activation import PRIVACY_LINE, ActivationPage, ActivationResult, format_key, success_text
from leadgen.ui.pages.wizard import STEPS, Wizard


def _key(seed="ABCDEFGHJKMNPQRS"):
    body = seed[:16]
    c = checksum(body)
    return "-".join([PREFIX, *[body[i:i + 4] for i in range(0, 16, 4)], c])


GOOD = _key()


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
    raise AssertionError("condition not met in time")


class FakeBackend:
    def __init__(self, result=None):
        self.result = result or ActivationResult(True, "ok", "", "year", 364.0)
        self.calls = []

    def validate(self, text):
        return normalize_key(text) is not None

    def activate(self, key, share):
        self.calls.append((key, share))
        return self.result

    def recheck(self):
        self.calls.append(("recheck",))
        return self.result


@pytest.fixture
def qapp():
    return create_app([])


@pytest.fixture
def ctx(qapp, repo):
    c = AppContext(repo)
    yield c
    c.wait_all(3000)


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(act, "SUCCESS_DELAY_MS", 0)
    yield
    for w in QApplication.topLevelWidgets():          # no shown page may outlive its test (stale paints crash Qt)
        w.close()
        w.deleteLater()
    pump(20)


def test_good_key_is_valid_for_the_client_checksum():
    assert normalize_key(GOOD) == GOOD and set(GOOD.replace("-", "")) <= set(ALPHABET) | set("LGEN") | set("LOUT")


# ---- formatting / paste / validation -------------------------------------------------------------
def test_format_key_uppercases_dashes_and_cleans_pastes():
    assert format_key("lgen") == "LGEN"
    assert format_key("lgenabcd") == "LGEN-ABCD"
    assert format_key("  lgen-abcd efgh\r\n") == "LGEN-ABCD-EFGH"
    assert format_key(GOOD.lower().replace("-", " \n")) == GOOD
    assert format_key(GOOD.replace("LGEN-", "")) == GOOD                    # pasted without the prefix
    assert len(format_key("x" * 80)) == 29


def test_typing_and_pasting_states(qapp, ctx):
    p = ActivationPage(ctx, FakeBackend())
    p.show()
    assert p.key_state() == "empty" and not p.activate_btn.isEnabled()
    QTest.keyClicks(p.key, "lgenab")
    assert p.key.text() == "LGEN-AB" and p.key_state() == "partial" and not p.activate_btn.isEnabled()
    p.key.setText(GOOD.lower().replace("-", " "))                         # paste: spaces + lowercase
    assert p.key.text() == GOOD and p.key_state() == "complete" and p.activate_btn.isEnabled()
    p.key.setText("")
    assert p.key_state() == "empty" and p.status.text() == ""


def test_field_never_reveals_whether_a_key_is_well_formed(qapp, ctx):
    """No green tick / red border / message while typing: identical look for a valid-checksum and a wrong-checksum key."""
    p = ActivationPage(ctx, FakeBackend())
    p.show()
    bad = GOOD[:-1] + ("0" if GOOD[-1] != "0" else "1")
    seen = []
    for text in (GOOD, bad):
        p.key.setText(text)
        seen.append((p.key.property("state"), p.key.styleSheet(), p.status.text(), p.activate_btn.isEnabled(),
                     [a.isVisible() for a in p.key.actions()]))
    assert seen[0] == seen[1]
    assert seen[0][0] in (None, "") and seen[0][2] == "" and seen[0][3] is True


def test_wrong_keys_get_one_uniform_message_and_a_lockout(qapp, ctx):
    from leadgen.ui.pages.activation import ERROR_TEXT

    assert ERROR_TEXT["bad_key_format"] == ERROR_TEXT["key_not_found"]
    assert "6 hours" not in PRIVACY_LINE and "every" not in PRIVACY_LINE
    be = FakeBackend()
    be.result = ActivationResult(False, "key_not_found", "")
    p = ActivationPage(ctx, be)
    p.show()
    for _ in range(ActivationPage.FAIL_LIMIT):
        p.key.setText(GOOD)
        assert p.activate_btn.isEnabled()
        p.submit()
        wait_for(lambda: not p._busy)
    assert "Too many attempts" in p.status.text() and not p.activate_btn.isEnabled()
    calls = len(be.calls)
    p.submit()                                                              # ignored while locked
    assert len(be.calls) == calls
    ctx.set_setting("activation.lock_until", "0")                          # lock expired
    p._tick_lock()
    assert p.activate_btn.isEnabled()


def test_enter_activates_and_esc_does_nothing(qapp, ctx):
    be = FakeBackend()
    p = ActivationPage(ctx, be)
    p.show()
    p.key.setText(GOOD)
    QTest.keyClick(p.key, Qt.Key.Key_Escape)
    assert p.isVisible() and not be.calls
    QTest.keyClick(p.key, Qt.Key.Key_Return)
    wait_for(lambda: be.calls)
    assert be.calls[0][0] == GOOD


def test_loading_state_then_success_text_and_advance(qapp, ctx):
    be = FakeBackend(ActivationResult(True, "ok", "", "year", 364.0))
    p = ActivationPage(ctx, be)
    p.show()
    got = []
    p.activated.connect(got.append)
    p.key.setText(GOOD)
    p.activate_btn.click()
    assert p._busy and p.activate_btn.text() == "Activating…" and not p.activate_btn.isEnabled()
    assert p.spinner.isVisibleTo(p)
    wait_for(lambda: got)
    assert "You're all set" in p.status.text() and "Year plan, 364 days left" in p.status.text()
    assert success_text(ActivationResult(True, plan="lifetime", days_left=None)) == \
        "You're all set — lifetime license."


@pytest.mark.parametrize("code", sorted(MESSAGES))
def test_every_licensing_error_code_maps_to_an_inline_message(qapp, ctx, code):
    p = ActivationPage(ctx, FakeBackend(ActivationResult(False, code, MESSAGES[code])))
    p.show()
    p.key.setText(GOOD)
    p.activate_btn.click()
    wait_for(lambda: not p._busy)
    assert p.status.text() and p.status.text() != "Contacting the license server…"
    assert "LGEN-XXXX" not in p.status.text()
    assert code in act.ERROR_TEXT, f"add friendly text for {code}"
    assert p.status.text() == act.ERROR_TEXT[code]
    assert p.retry_btn.isVisibleTo(p) == (code in act.RETRY_CODES)
    assert not p._done and p.key.isEnabled()


def test_network_retry_runs_activation_again(qapp, ctx):
    be = FakeBackend(ActivationResult(False, "network", ""))
    p = ActivationPage(ctx, be)
    p.show()
    p.key.setText(GOOD)
    p.submit()
    wait_for(lambda: not p._busy)
    assert p.retry_btn.isVisibleTo(p)
    be.result = ActivationResult(True, "ok", "", "lifetime", None)
    got = []
    p.activated.connect(got.append)
    p.retry_btn.click()
    wait_for(lambda: got)
    assert len(be.calls) == 2


def test_usage_switch_default_and_persists(qapp, ctx, repo):
    p = ActivationPage(ctx, FakeBackend())
    assert p.usage.box.isChecked() == usage_setting.DEFAULT
    assert p.usage.box.text() == "Share anonymous usage data to help improve the app"
    assert not p.usage.help.isVisibleTo(p) and p.usage.more.text() == "What's shared?"
    p.usage.more.click()
    assert p.usage.help.isVisibleTo(p) and "never lead names" in p.usage.help.text().lower()
    p.usage.box.setChecked(False)
    assert repo.get_setting(usage_setting.SETTING_KEY) == "0"
    be = p.backend
    p.key.setText(GOOD)
    p.submit()
    wait_for(lambda: be.calls)
    assert be.calls[0] == (GOOD, False)                                    # the switch value is what gets sent


def test_no_qdialog_and_app_name_comes_from_branding(qapp, ctx, monkeypatch):
    import inspect
    import leadgen.ui.main_window as mw
    assert not any(issubclass(c, QDialog) for c in (act.ActivationPage, mw.LockedWindow, Wizard))
    assert "QDialog" not in inspect.getsource(act) and "QMessageBox" not in inspect.getsource(ui_app)
    monkeypatch.setattr(branding, "APP_NAME", "Renamed")
    p = ActivationPage(ctx, FakeBackend())
    assert p.heading.text() == "Activate Renamed" and p.name_label.accessibleName() == "Renamed"


# ---- wizard integration -----------------------------------------------------------------------
def test_wizard_release_starts_with_activation_then_advances(qapp, ctx):
    be = FakeBackend()
    w = Wizard(ctx, backend=be, gate=("not_activated", "x"))
    w.show()
    assert w.index == -1 and w.pages.currentWidget() is w.act_page
    assert w.step_label.text() == f"Step 1 of {len(STEPS) + 1}" and w.stepper.total == len(STEPS) + 1
    assert not w.next_btn.isVisible() and not w.back_btn.isVisible()
    assert not w.act_page.banner.isVisible()                               # first run: no scary banner
    w.act_page.key.setText(GOOD)
    w.act_page.submit()
    wait_for(lambda: w.index == 0)
    assert w.step_label.text() == f"Step 2 of {len(STEPS) + 1}" and w.next_btn.isVisible()
    w.next()
    assert w.index == 1 and w.name.isVisible() or w.pages.currentIndex() == 1
    assert not w.back_btn.isHidden()


def test_wizard_dev_channel_and_licensed_skip_activation(qapp, ctx):
    w = Wizard(ctx)                                                        # no backend: dev channel or licensed
    assert w.act_page is None and w.index == 0 and w.stepper.total == len(STEPS)
    assert w.step_label.text() == f"Step 1 of {len(STEPS)}"


def test_build_dev_channel_never_shows_activation(qapp, repo, monkeypatch):
    monkeypatch.setenv("LEADGEN_CHANNEL", "dev")
    assert ui_app.license_gate_detail() is None
    ctx, state = ui_app.build(repo, show=False)
    assert state["wizard"] is not None and state["wizard"].act_page is None
    state["wizard"].close()
    ctx.wait_all(3000)


def test_build_release_first_run_puts_activation_first(qapp, repo):
    ctx, state = ui_app.build(repo, show=False, license_gate=("not_activated", "x"), backend=FakeBackend())
    assert state["wizard"].act_page is not None and state["wizard"].index == -1
    state["wizard"].close()
    ctx.wait_all(3000)


# ---- lock screen ------------------------------------------------------------------------------
@pytest.mark.parametrize("code,text", [("expired", "Your license has expired"), ("revoked", "This license was revoked"),
                                       ("offline_expired", "Couldn't reach the license server"),
                                       ("network", "connect to the internet"), ("integrity", "files were modified")])
def test_locked_window_when_set_up_shows_reason_and_no_app_pages(qapp, repo, code, text):
    repo.set_setting("first_run_done", "1")
    unlocked = []
    ctx, state = ui_app.build(repo, show=False, license_gate=(code, MESSAGES[code]), backend=FakeBackend())
    win = state["window"]
    from leadgen.ui.main_window import LockedWindow, MainWindow
    assert isinstance(win, LockedWindow) and not isinstance(win, MainWindow) and state["wizard"] is None
    assert text in win.page.banner_text.text()
    assert not hasattr(win, "sidebar") and not hasattr(win, "pages") and not hasattr(win, "stack")
    assert getattr(ctx, "tray", None) is None
    assert win.page.form.isHidden() == (code == "integrity")
    win.close()
    ctx.wait_all(3000)


def test_locked_window_unlocks_into_main_window(qapp, repo):
    repo.set_setting("first_run_done", "1")
    ctx, state = ui_app.build(repo, show=False, license_gate=("expired", MESSAGES["expired"]), backend=FakeBackend())
    lock = state["window"]
    lock.page.key.setText(GOOD)
    lock.page.submit()
    wait_for(lambda: state["window"] is not lock)
    from leadgen.ui.main_window import MainWindow
    assert isinstance(state["window"], MainWindow)
    state["window"].close()
    ctx.wait_all(3000)


# ---- real backend against the in-process reference server ------------------------------------------
def test_real_backend_activates_against_reference_server(qapp, ctx, tmp_path, monkeypatch):
    from leadgen.licensing import client as client_mod, guard
    from .licensing_support import Env, fake_fp
    env = Env(tmp_path)
    c = env.client()
    guard.configure(client=c)
    try:
        monkeypatch.setenv("LEADGEN_CHANNEL", "release")
        be = ui_app.LicenseBackend()
        _id, raw = env.key("year")
        assert be.validate(raw) and not be.validate("LGEN-AAAA")
        r = be.activate(raw, True)
        assert r.ok and r.plan == "year" and r.days_left and r.days_left > 300
        r2 = ui_app.LicenseBackend().activate(raw, True)                    # same machine again is fine
        assert r2.ok
        other = env.client(fake_fp(2), name="other")
        client_mod.set_client(other)
        r3 = be.activate(raw, False)
        assert not r3.ok and r3.code == "key_already_used"
        r4 = be.activate("LGEN-0000-0000-0000-0000-0000", False)
        assert not r4.ok and r4.code == "bad_key_format"
    finally:
        client_mod.set_client(None)
        guard.configure()
