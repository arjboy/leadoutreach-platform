"""Self-contained panel to connect, test and manage email sending accounts."""
from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QSpinBox,
    QVBoxLayout, QWidget,
)

from ...services import email_auth, email_sender

try:  # the theme module belongs to the UI shell; fall back to plain colours if absent
    from .. import theme as _theme
except Exception:  # noqa: BLE001
    _theme = None


def _col(key: str, fallback: str) -> str:
    try:
        return _theme.hex_(key) if _theme else fallback
    except Exception:  # noqa: BLE001
        return fallback


class _Job(QThread):
    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, fn: Callable[[], Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._fn = fn

    def run(self) -> None:
        try:
            self.succeeded.emit(self._fn())
        except email_auth.EmailAuthError as e:
            self.failed.emit(str(e))
        except Exception as e:  # noqa: BLE001
            self.failed.emit(f"Unexpected error ({type(e).__name__}).")


class _AccountRow(QFrame):
    remove_clicked = Signal(str)
    default_clicked = Signal(str)

    def __init__(self, acc: email_auth.Account, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("accountRow")
        self.setStyleSheet(f"#accountRow {{ border: 1px solid {_col('border', '#ccc')}; border-radius: 10px; }}")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        avatar = QLabel((acc.email[:1] or "?").upper())
        avatar.setFixedSize(32, 32)
        avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        avatar.setStyleSheet(f"background:{_col('accent_soft', '#fcf0d2')}; color:{_col('accent_text', '#96640a')};"
                             "border-radius:16px; font-weight:600;")
        lay.addWidget(avatar)
        col = QVBoxLayout()
        col.setSpacing(2)
        name = QLabel(acc.email)
        name.setStyleSheet("font-weight:600;")
        prov = "Google" if acc.provider == "google" else "SMTP"
        badge = QLabel(prov)
        badge.setStyleSheet(f"color:{_col('info', '#2f6fdb')}; background:{_col('info_soft', '#e4edfc')};"
                            "border-radius:8px; padding:1px 8px; font-size:11px;")
        if acc.needs_reauth:
            status_text, role = "Needs sign-in", "warning"
        else:
            status_text, role = "Connected", "success"
        status = QLabel(status_text)
        status.setObjectName("accountStatus")
        status.setStyleSheet(f"color:{_col(role, '#1e9a61')}; font-size:12px;")
        top = QHBoxLayout()
        top.addWidget(name)
        top.addWidget(badge)
        top.addStretch(1)
        col.addLayout(top)
        col.addWidget(status)
        lay.addLayout(col, 1)
        star = QPushButton("★" if acc.is_default else "☆")
        star.setObjectName("defaultStar")
        star.setToolTip("Default sending account" if acc.is_default else "Make default")
        star.setFlat(True)
        star.setCursor(Qt.CursorShape.PointingHandCursor)
        star.clicked.connect(lambda: self.default_clicked.emit(acc.id))
        rm = QPushButton("Remove")
        rm.setObjectName("removeAccount")
        rm.setFlat(True)
        rm.setCursor(Qt.CursorShape.PointingHandCursor)
        rm.clicked.connect(lambda: self.remove_clicked.emit(acc.id))
        lay.addWidget(star)
        lay.addWidget(rm)


class EmailAccountsPanel(QWidget):
    accounts_changed = Signal()

    def __init__(self, repo: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._repo = repo
        self._jobs: list[_Job] = []
        self._cancelled: set[_Job] = set()
        self._build()
        self.refresh()

    # ---- UI construction ----
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        title = QLabel("Email accounts")
        title.setStyleSheet("font-size:16px; font-weight:600;")
        root.addWidget(title)

        self.warning = QLabel()
        self.warning.setWordWrap(True)
        self.warning.setStyleSheet(f"color:{_col('warning', '#d26526')}; background:{_col('warning_soft', '#fcebdf')};"
                                   "border-radius:8px; padding:8px;")
        self.warning.hide()
        root.addWidget(self.warning)

        self.list_layout = QVBoxLayout()
        self.list_layout.setSpacing(8)
        root.addLayout(self.list_layout)
        self.empty = QLabel("No email account connected yet. Sign in with Google or add an SMTP account below.")
        self.empty.setWordWrap(True)
        self.empty.setStyleSheet(f"color:{_col('text_muted', '#666')};")
        root.addWidget(self.empty)

        # Google
        grow = QHBoxLayout()
        self.google_btn = QPushButton("Sign in with Google")
        self.google_btn.clicked.connect(self._start_google)
        self.spinner = QLabel("Waiting for the browser sign-in...")
        self.spinner.hide()
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.hide()
        self.cancel_btn.clicked.connect(self._cancel_google)
        grow.addWidget(self.google_btn)
        grow.addWidget(self.spinner)
        grow.addWidget(self.cancel_btn)
        grow.addStretch(1)
        root.addLayout(grow)

        self.google_error = QLabel()
        self.google_error.setWordWrap(True)
        self.google_error.setStyleSheet(f"color:{_col('danger', '#d63d4b')};")
        self.google_error.hide()
        root.addWidget(self.google_error)
        self.steps_btn = QPushButton("Show setup steps")
        self.steps_btn.setFlat(True)
        self.steps_btn.setCheckable(True)
        self.steps_btn.hide()
        self.steps_btn.toggled.connect(self._toggle_steps)
        root.addWidget(self.steps_btn, 0, Qt.AlignmentFlag.AlignLeft)
        self.steps = QPlainTextEdit()
        self.steps.setReadOnly(True)
        self.steps.setMaximumHeight(170)
        self.steps.hide()
        root.addWidget(self.steps)
        self.import_btn = QPushButton("Import OAuth client file...")
        self.import_btn.setObjectName("importClient")
        self.import_btn.clicked.connect(self._import_client)
        root.addWidget(self.import_btn, 0, Qt.AlignmentFlag.AlignLeft)

        # SMTP
        smtp_title = QLabel("Add SMTP account (works with no cloud setup)")
        smtp_title.setStyleSheet("font-weight:600;")
        root.addWidget(smtp_title)
        self.preset = QComboBox()
        for key, p in email_auth.SMTP_PRESETS.items():
            self.preset.addItem(p["label"], key)
        self.preset.currentIndexChanged.connect(self._apply_preset)
        self.smtp_email = QLineEdit()
        self.smtp_email.setPlaceholderText("you@example.com")
        self.smtp_user = QLineEdit()
        self.smtp_user.setPlaceholderText("Username (defaults to your email)")
        self.smtp_pass = QLineEdit()
        self.smtp_pass.setEchoMode(QLineEdit.EchoMode.Password)
        self.smtp_pass.setPlaceholderText("App password")
        self.smtp_host = QLineEdit()
        self.smtp_host.setPlaceholderText("smtp.example.com")
        self.smtp_port = QSpinBox()
        self.smtp_port.setRange(1, 65535)
        self.smtp_security = QComboBox()
        self.smtp_security.addItem("SSL/TLS", "ssl")
        self.smtp_security.addItem("STARTTLS", "starttls")
        hp = QHBoxLayout()
        hp.addWidget(self.smtp_host, 1)
        hp.addWidget(self.smtp_port)
        hp.addWidget(self.smtp_security)
        for w in (self.preset, self.smtp_email, self.smtp_user, self.smtp_pass):
            root.addWidget(w)
        root.addLayout(hp)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet(f"color:{_col('text_muted', '#666')}; font-size:12px;")
        root.addWidget(self.hint)
        brow = QHBoxLayout()
        self.test_btn = QPushButton("Test connection")
        self.test_btn.clicked.connect(self._test_smtp)
        self.add_btn = QPushButton("Add account")
        self.add_btn.clicked.connect(self._add_smtp)
        brow.addWidget(self.test_btn)
        brow.addWidget(self.add_btn)
        brow.addStretch(1)
        root.addLayout(brow)

        self.test_mail_btn = QPushButton("Send test email to myself")
        self.test_mail_btn.clicked.connect(self._send_test_mail)
        root.addWidget(self.test_mail_btn, 0, Qt.AlignmentFlag.AlignLeft)

        self.message = QLabel()
        self.message.setWordWrap(True)
        self.message.hide()
        root.addWidget(self.message)
        root.addStretch(1)
        self._apply_preset()

    # ---- helpers ----
    def _say(self, text: str, ok: bool = True) -> None:
        role, fallback = ("success", "#1e9a61") if ok else ("danger", "#d63d4b")
        self.message.setStyleSheet(f"color:{_col(role, fallback)};")
        self.message.setText(text)
        self.message.setVisible(bool(text))

    def _run(self, fn: Callable[[], Any], on_ok: Callable[[Any], None], on_fail: Callable[[str], None]) -> _Job:
        job = _Job(fn, self)
        self._jobs.append(job)

        def done(res: Any) -> None:
            if job in self._cancelled:
                self._cancelled.discard(job)
                self._discard_late_signin(res)
            else:
                on_ok(res)

        def fail(msg: str) -> None:
            if job in self._cancelled:
                self._cancelled.discard(job)
            else:
                on_fail(msg)

        job.succeeded.connect(done)
        job.failed.connect(fail)
        job.finished.connect(lambda: self._jobs.remove(job) if job in self._jobs else None)
        job.start()
        return job

    def _discard_late_signin(self, res: Any) -> None:
        if isinstance(res, email_auth.Account) and res.provider == "google":
            email_auth.remove_account(res.id, self._repo)
            self.refresh()

    def refresh(self) -> None:
        while self.list_layout.count():
            item = self.list_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        accounts = email_auth.list_accounts(self._repo)
        for a in accounts:
            row = _AccountRow(a)
            row.remove_clicked.connect(self._remove)
            row.default_clicked.connect(self._make_default)
            self.list_layout.addWidget(row)
        self.empty.setVisible(not accounts)
        self.test_mail_btn.setEnabled(bool(accounts))
        self.import_btn.setText("Advanced: replace OAuth client file..." if email_auth.client_available()
                                else "Import OAuth client file...")
        warn = email_auth.secure_storage_warning()
        self.warning.setText(warn or "")
        self.warning.setVisible(bool(warn))

    def _remove(self, acc_id: str) -> None:
        email_auth.remove_account(acc_id, self._repo)
        self.refresh()
        self.accounts_changed.emit()

    def _make_default(self, acc_id: str) -> None:
        email_auth.set_default_account(acc_id, self._repo)
        self.refresh()
        self.accounts_changed.emit()

    # ---- Google ----
    def _set_google_busy(self, busy: bool) -> None:
        self.google_btn.setEnabled(not busy)
        self.spinner.setVisible(busy)
        self.cancel_btn.setVisible(busy)

    def _start_google(self) -> None:
        self.google_error.hide()
        self.steps_btn.hide()
        self.steps.hide()
        self._say("")
        self._set_google_busy(True)
        repo_arg = None  # worker thread must not share the UI thread's sqlite connection
        self._google_job = self._run(lambda: email_auth.google_sign_in(open_browser=True, repo=repo_arg),
                                     self._google_ok, self._google_fail)

    def _cancel_google(self) -> None:
        job = getattr(self, "_google_job", None)
        if job is not None and job.isRunning():
            self._cancelled.add(job)
        self._set_google_busy(False)
        self._say("Google sign-in cancelled.", ok=False)

    def _google_ok(self, acc: email_auth.Account) -> None:
        self._set_google_busy(False)
        self._say(f"Connected {acc.email}.")
        self.refresh()
        self.accounts_changed.emit()

    def _google_fail(self, msg: str) -> None:
        self._set_google_busy(False)
        self.google_error.setText(msg.splitlines()[0] if msg else "Sign-in failed.")
        self.google_error.show()
        if msg.startswith(email_auth.OAuthClientMissing.SETUP_STEPS[:30]) or "OAuth client" in msg:
            self.steps.setPlainText(msg)
            self.steps_btn.setChecked(False)
            self.steps_btn.setText("Show setup steps")
            self.steps_btn.show()

    def _import_client(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Choose the OAuth client JSON", "", "JSON files (*.json)")
        if path:
            self._import_client_path(path)

    def _import_client_path(self, path: str) -> bool:
        try:
            email_auth.import_client_file(path)
        except email_auth.EmailAuthError as e:
            self._say(str(e), ok=False)
            return False
        self.google_error.hide()
        self.steps_btn.hide()
        self.steps.hide()
        self._say("OAuth client imported. You can now sign in with Google.")
        self.refresh()
        return True

    def _toggle_steps(self, on: bool) -> None:
        self.steps.setVisible(on)
        self.steps_btn.setText("Hide setup steps" if on else "Show setup steps")

    # ---- SMTP ----
    def _apply_preset(self) -> None:
        p = email_auth.SMTP_PRESETS[self.preset.currentData()]
        self.smtp_host.setText(p["host"])
        self.smtp_port.setValue(p["port"])
        self.smtp_security.setCurrentIndex(self.smtp_security.findData(p["security"]))
        self.hint.setText(p["hint"])

    def _smtp_args(self) -> tuple[str, str, int, str, str, str]:
        email = self.smtp_email.text().strip()
        return (email, self.smtp_host.text().strip(), self.smtp_port.value(), self.smtp_security.currentData(),
                self.smtp_user.text().strip() or email, self.smtp_pass.text())

    def _busy_smtp(self, busy: bool) -> None:
        for b in (self.test_btn, self.add_btn, self.test_mail_btn):
            b.setEnabled(not busy)

    def _test_smtp(self) -> None:
        _e, host, port, sec, user, pw = self._smtp_args()
        self._busy_smtp(True)
        self._say("Testing connection...")

        def fn() -> tuple[bool, str | None]:
            return email_auth.smtp_test_connection(host, port, sec, user, pw)

        def ok(res: tuple[bool, str | None]) -> None:
            self._busy_smtp(False)
            self.test_mail_btn.setEnabled(bool(email_auth.list_accounts(self._repo)))
            self._say("Connection works." if res[0] else (res[1] or "Connection failed."), ok=res[0])

        self._run(fn, ok, lambda m: (self._busy_smtp(False), self._say(m, ok=False)))

    def _add_smtp(self) -> None:
        email, host, port, sec, user, pw = self._smtp_args()
        self._busy_smtp(True)
        self._say("Connecting...")

        def fn() -> email_auth.Account:
            return email_auth.smtp_add_account(email, host, port, sec, user, pw)

        def ok(acc: email_auth.Account) -> None:
            self._busy_smtp(False)
            self.smtp_pass.clear()
            self._say(f"Added {acc.email}.")
            self.refresh()
            self.accounts_changed.emit()

        self._run(fn, ok, lambda m: (self._busy_smtp(False), self._say(m, ok=False)))

    def _send_test_mail(self) -> None:
        acc = email_auth.get_default_account(self._repo)
        if acc is None:
            self._say("Connect an account first.", ok=False)
            return
        self._busy_smtp(True)
        self._say(f"Sending a test email to {acc.email}...")

        def fn() -> tuple[bool, str | None]:
            return email_sender.send_email(
                acc, acc.email, "LeadOutreach test email",
                "This is a test email from LeadOutreach. Your email sending is set up correctly.",
                unsubscribe_text=None)

        def ok(res: tuple[bool, str | None]) -> None:
            self._busy_smtp(False)
            self.test_mail_btn.setEnabled(True)
            self._say(f"Test email sent to {acc.email}." if res[0] else (res[1] or "Send failed."), ok=res[0])
            self.refresh()

        self._run(fn, ok, lambda m: (self._busy_smtp(False), self._say(m, ok=False)))
