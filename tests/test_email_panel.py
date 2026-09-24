import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")
from PySide6.QtWidgets import QApplication, QPushButton

from leadgen.services import email_auth
from leadgen.ui.widgets.email_accounts_panel import EmailAccountsPanel

from .test_email_auth import mem_keyring  # noqa: F401


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_panel_constructs_and_lists(qapp, repo, mem_keyring):
    p = EmailAccountsPanel(repo=repo)
    assert not p.empty.isHidden() and not p.test_mail_btn.isEnabled()
    assert p.preset.count() >= 5 and p.smtp_host.text() == "smtp.gmail.com" and p.smtp_port.value() == 465
    email_auth.smtp_add_account("a@x.com", "h", 465, "ssl", "a@x.com", "pw", verify=False, repo=repo)
    p.refresh()
    assert p.empty.isHidden() and p.test_mail_btn.isEnabled()
    assert p.findChild(QPushButton, "removeAccount") is not None


def test_panel_client_missing_shows_steps(qapp, repo, mem_keyring):
    p = EmailAccountsPanel(repo=repo)
    p._google_fail(str(email_auth.OAuthClientMissing()))
    assert not p.steps_btn.isHidden()
    p.steps_btn.setChecked(True)
    assert not p.steps.isHidden() and "Desktop app" in p.steps.toPlainText()
