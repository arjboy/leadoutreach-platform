"""Settings: General, Scoring, Compliance, Data, (WhatsApp/Email via registry), Advanced (dev), About."""
from __future__ import annotations

import os
import re
import sqlite3
from pathlib import Path
from typing import Any

from PySide6.QtCore import QTimer, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox, QDoubleSpinBox, QFileDialog, QSpinBox, QFrame, QHBoxLayout, QHeaderView, QLineEdit, QPlainTextEdit,
    QScrollArea, QStackedWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ... import branding
from ... import __version__, paths
from ...services.scoring import LOW_RATING, rescore_all
from .. import fmt, registry, theme
from ..widgets import Badge, Card, ConfirmDialog, EmptyState, Segmented, button, divider, label
from ..widgets.sidebar import NavButton
from .base import Page


def _field(title: str, help_text: str, w: QWidget) -> QWidget:
    box = QWidget()
    lay = QHBoxLayout(box)
    lay.setContentsMargins(0, 4, 0, 4)
    lay.setSpacing(24)
    col = QVBoxLayout()
    col.setSpacing(2)
    t = label(title)
    t.setStyleSheet("font-weight: 500;")
    col.addWidget(t)
    if help_text:
        col.addWidget(label(help_text, "small", wrap=True))
    col.addStretch(1)
    lay.addLayout(col, 1)
    w.setMinimumWidth(260)
    w.setMaximumWidth(340)
    lay.addWidget(w, 0, Qt.AlignmentFlag.AlignTop)
    return box


def score_preview(repo, threshold: float) -> dict[str, int]:
    no_site = "TRIM(COALESCE(website, '')) = ''"
    sql = (f"SELECT CASE WHEN {no_site} AND (rating IS NULL OR rating < ?) THEN 'High' "
           f"WHEN NOT ({no_site}) AND rating IS NOT NULL AND rating >= ? THEN 'Low' ELSE 'Medium' END s, "
           f"COUNT(*) FROM leads GROUP BY s")
    return {r[0]: r[1] for r in repo.db.conn().execute(sql, (threshold, LOW_RATING))}


def restore_backup(repo, path: str) -> Path:
    """Back up the current DB, then copy the chosen backup into it (in place, via the sqlite backup API)."""
    safety = repo.backup_db()
    src = sqlite3.connect(f"file:{Path(path).resolve().as_posix()}?mode=ro", uri=True)
    try:
        src.backup(repo.db.conn())
    finally:
        src.close()
    return safety


class Section(QWidget):
    def __init__(self, title: str, subtitle: str = "") -> None:
        super().__init__()
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(16)
        self.lay.addWidget(label(title, "h2"))
        if subtitle:
            self.lay.addWidget(label(subtitle, "muted", wrap=True))

    def finish(self) -> None:
        self.lay.addStretch(1)


class GeneralSection(Section):
    def __init__(self, ctx) -> None:
        super().__init__("General", "How LeadOutreach addresses you and formats phone numbers.")
        self.ctx = ctx
        card = Card(padding=20, spacing=8)
        self.name = QLineEdit(ctx.setting("user_name", "") or "")
        self.name.setPlaceholderText("Your name")
        card.add(_field("Your name", "Shown in the top bar and used as {sender} in messages.", self.name))
        card.add(divider())
        self.signature = QPlainTextEdit(ctx.setting("signature", "") or "")
        self.signature.setPlaceholderText("Regards,\nYour name\nYour business")
        self.signature.setFixedHeight(96)
        card.add(_field("Signature", "Added to the end of emails.", self.signature))
        card.add(divider())
        self.cc = QLineEdit(ctx.country_code)
        self.cc.setMaxLength(4)
        self.cc.setPlaceholderText("91")
        card.add(_field("Default country code", "Used when a phone number has no country code. 91 is India.", self.cc))
        card.add(divider())
        self.theme = Segmented([("system", "Match Windows"), ("light", "Light"), ("dark", "Dark")],
                               theme.manager().mode)
        self.theme.changed.connect(self._set_theme)
        card.add(_field("Theme", "Match Windows follows your system setting automatically.", self.theme))
        card.add(divider())
        self.hist = QSpinBox()
        self.hist.setRange(0, 3650)
        self.hist.setSuffix(" days")
        self.hist.setSpecialValueText("off")
        self.hist.setValue(ctx.repo.contact_history_days())
        self.hist.valueChanged.connect(lambda v: ctx.set_setting("outreach.history_days", v))
        card.add(_field("Do not message the same person again within", "Counts every project and account. Checked "
                        "when queueing and again right before each send; you can override it when you add leads.",
                        self.hist))
        card.add(divider())
        from ..widgets.background_toggles import BackgroundToggles
        card.add(_field("Background", "Schedules only run while LeadOutreach is open. Both options are off until you "
                        "switch them on.", BackgroundToggles(ctx)))
        card.add(divider())
        from ..widgets.usage_toggle import UsageSharingToggle
        self.usage = UsageSharingToggle(ctx)
        card.add(_field("Privacy", "On by default. Your leads and messages never leave this computer.", self.usage))
        from ..widgets.live_toggle import LiveAnnouncementsToggle
        self.live = LiveAnnouncementsToggle(ctx)
        card.add(divider())
        card.add(_field("Announcements", "On by default. Only your license takes part; no lead or message data.",
                        self.live))
        self.lay.addWidget(card)
        self.finish()
        self._t = QTimer(self)
        self._t.setSingleShot(True)
        self._t.setInterval(500)
        self._t.timeout.connect(self.save)
        for w in (self.name, self.cc):
            w.textEdited.connect(lambda *_: self._t.start())
        self.signature.textChanged.connect(self._t.start)
        theme.on_change(lambda *_: self.theme.set_value(theme.manager().mode), self)

    def _set_theme(self, mode: str) -> None:
        win = self.ctx.window
        if win is not None:
            win.set_theme_mode(mode)
        else:
            theme.manager().set_mode(mode)
            self.ctx.set_setting("theme", mode)

    def save(self) -> None:
        self.ctx.set_setting("user_name", self.name.text().strip())
        self.ctx.set_setting("signature", self.signature.toPlainText())
        cc = re.sub(r"\D", "", self.cc.text())
        if cc:
            self.ctx.set_setting("default_country_code", cc)


class ScoringSection(Section):
    def __init__(self, ctx) -> None:
        super().__init__("Scoring", "Priority tells you who to contact first. High means no website and a rating "
                         "below the threshold: the businesses most likely to need your help.")
        self.ctx = ctx
        card = Card(padding=20, spacing=12)
        self.thr = QDoubleSpinBox()
        self.thr.setRange(1.0, 5.0)
        self.thr.setSingleStep(0.1)
        self.thr.setDecimals(1)
        try:
            self.thr.setValue(float(ctx.setting("score_threshold", "4.0") or 4.0))
        except ValueError:
            self.thr.setValue(4.0)
        card.add(_field("Rating threshold", "Leads without a website rated below this are High priority. "
                        f"Leads with a website rated {LOW_RATING} or more are Low.", self.thr))
        card.add(divider())
        prev = QHBoxLayout()
        prev.setSpacing(12)
        self.prev = {}
        for s in ("High", "Medium", "Low"):
            box = QFrame()
            box.setProperty("card", "flat")
            bl = QVBoxLayout(box)
            bl.setContentsMargins(14, 10, 14, 10)
            bl.setSpacing(2)
            v = label("–", "h2")
            v.setFont(theme.tabular(theme.font("h2")))
            bl.addWidget(v)
            bl.addWidget(Badge(s, "score"))
            self.prev[s] = v
            prev.addWidget(box, 1)
        card.add(label("With this threshold", "caption"))
        card.add(prev)
        row = QHBoxLayout()
        self.apply_note = label("", "small")
        row.addWidget(self.apply_note, 1)
        self.apply_btn = button("Rescore all leads", "refresh", "primary")
        self.apply_btn.clicked.connect(self.apply)
        row.addWidget(self.apply_btn)
        card.add(row)
        self.lay.addWidget(card)
        self.finish()
        self._t = QTimer(self)
        self._t.setSingleShot(True)
        self._t.setInterval(250)
        self._t.timeout.connect(self.preview)
        self.thr.valueChanged.connect(lambda *_: self._t.start())

    def showEvent(self, e) -> None:  # noqa: N802
        self.preview()
        super().showEvent(e)

    def preview(self) -> None:
        self.ctx.run(score_preview, self.ctx.repo, self.thr.value(), on_result=self._show_preview)

    def _show_preview(self, d: dict[str, int]) -> None:
        for s, lb in self.prev.items():
            lb.setText(f"{d.get(s, 0):,}")

    def apply(self) -> None:
        thr = self.thr.value()
        self.ctx.set_setting("score_threshold", thr)
        self.apply_btn.setEnabled(False)
        self.apply_note.setText("Rescoring…")

        def done(n: int) -> None:
            self.apply_btn.setEnabled(True)
            self.apply_note.setText(f"{n:,} leads changed priority.")
            self.ctx.leadsChanged.emit()
            self.ctx.toast(f"Rescored leads: {n:,} changed", "success")
        self.ctx.run(rescore_all, self.ctx.repo, thr, on_result=done)


class ComplianceSection(Section):
    def __init__(self, ctx) -> None:
        super().__init__("Compliance", "People on the do-not-contact list are never messaged, whichever channel you "
                         "use. When someone replies stop or unsubscribe, add them here.")
        self.ctx = ctx
        card = Card(padding=20, spacing=12)
        add = QHBoxLayout()
        add.setSpacing(8)
        self.value = QLineEdit()
        self.value.setPlaceholderText("Phone number or email")
        self.reason = QLineEdit()
        self.reason.setPlaceholderText("Reason (optional)")
        self.add_btn = button("Add", "plus", "primary")
        self.add_btn.clicked.connect(self.add)
        self.value.returnPressed.connect(self.add)
        add.addWidget(self.value, 2)
        add.addWidget(self.reason, 2)
        add.addWidget(self.add_btn)
        card.add(add)
        self.stack = QStackedWidget()
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Phone", "Email", "Reason", "Added"])
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.table.verticalHeader().setDefaultSectionSize(40)
        self.table.setMinimumHeight(260)
        self.stack.addWidget(self.table)
        self.stack.addWidget(EmptyState("Nobody on the list", "Numbers and emails you add here are skipped by "
                                        "every outreach channel.", kind="shield", compact=True))
        card.add(self.stack, 1)
        foot = QHBoxLayout()
        self.count = label("", "small")
        foot.addWidget(self.count, 1)
        self.remove_btn = button("Remove selected", "trash", "ghost", "sm")
        self.remove_btn.clicked.connect(self.remove_selected)
        foot.addWidget(self.remove_btn)
        card.add(foot)
        self.lay.addWidget(card, 1)
        self.reload()

    def reload(self) -> None:
        rows = self.ctx.repo.list_suppression()
        self.table.setRowCount(len(rows))
        cc = self.ctx.country_code
        from ...services.phone import display_phone
        for i, r in enumerate(rows):
            vals = [display_phone(r["phone_norm"], cc), r["email"], r["reason"], fmt.short_date(r["added_at"])]
            for j, v in enumerate(vals):
                it = QTableWidgetItem(v or "")
                it.setData(Qt.ItemDataRole.UserRole, r["id"])
                self.table.setItem(i, j, it)
        for j, w in enumerate((170, 220, 0, 120)):
            if w:
                self.table.setColumnWidth(j, w)
        self.stack.setCurrentIndex(0 if rows else 1)
        self.count.setText(f"{len(rows):,} on the list" if rows else "")
        self.remove_btn.setVisible(bool(rows))

    def add(self) -> None:
        v = self.value.text().strip()
        if not v:
            return
        is_mail = "@" in v
        sid = self.ctx.repo.add_suppression(phone=None if is_mail else v, email=v if is_mail else None,
                                            reason=self.reason.text().strip() or "Added manually")
        if sid is None:
            self.ctx.toast("Already on the list, or not a valid phone or email", "warning")
            return
        self.value.clear()
        self.reason.clear()
        self.reload()
        self.ctx.toast("Added to the do-not-contact list", "success")

    def remove_selected(self) -> None:
        ids = sorted({self.table.item(i.row(), 0).data(Qt.ItemDataRole.UserRole)
                      for i in self.table.selectionModel().selectedRows()})
        if not ids:
            self.ctx.toast("Select a row first", "info")
            return
        if not ConfirmDialog.ask(self, f"Remove {len(ids)} entr{'ies' if len(ids) != 1 else 'y'}?",
                                 "Outreach will be able to contact them again.", "Remove", danger=True):
            return
        for i in ids:
            self.ctx.repo.remove_suppression(int(i))
        self.reload()
        self.ctx.toast(f"Removed {len(ids)} from the list")


class DataSection(Section):
    def __init__(self, ctx) -> None:
        super().__init__("Data", "Everything LeadOutreach stores lives in one folder next to the app. Copy that folder "
                         "to move your workspace to another PC.")
        self.ctx = ctx
        card = Card(padding=20, spacing=8)
        folder = label(str(paths.data_dir()), "small", selectable=True)
        folder.setWordWrap(True)
        ob = button("Open folder", "folder")
        ob.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(paths.data_dir()))))
        card.add(_field("Data folder", str(paths.data_dir()), ob))
        card.add(divider())
        self.backup_btn = button("Back up now", "archive")
        self.backup_btn.clicked.connect(self.backup)
        self.backup_note = "Saves a copy of the database in the backups folder."
        card.add(_field("Backup", self.backup_note, self.backup_btn))
        card.add(divider())
        rb = button("Restore…", "rotate-ccw")
        rb.clicked.connect(self.restore_dialog)
        card.add(_field("Restore from backup", "Replaces your current data with a backup. A safety backup of "
                        "the current data is made first.", rb))
        self.lay.addWidget(card)
        self.last = label("", "faint")
        self.lay.addWidget(self.last)
        self.finish()

    def backup(self) -> None:
        self.backup_btn.setEnabled(False)

        def done(p: Path) -> None:
            self.backup_btn.setEnabled(True)
            self.last.setText(f"Last backup: {Path(p).name}")
            self.ctx.toast(f"Backup saved: {Path(p).name}", "success",
                           action=("Show file", lambda: QDesktopServices.openUrl(
                               QUrl.fromLocalFile(str(paths.backups_dir())))))
        self.ctx.run(self.ctx.repo.backup_db, on_result=done,
                     on_error=lambda m: (self.backup_btn.setEnabled(True),
                                         self.ctx.toast(f"Backup failed: {m}", "danger")))

    def restore_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Choose a backup", str(paths.backups_dir()),
                                              "LeadOutreach backup (*.db)")
        if not path:
            return
        if not ConfirmDialog.ask(self, "Restore this backup?", f"Your current data is replaced with "
                                 f"{Path(path).name}. A safety backup is saved first.", "Restore", danger=True,
                                 icon="rotate-ccw"):
            return
        self.restore(path)

    def restore(self, path: str) -> None:
        def done(safety: Path) -> None:
            self.ctx.leadsChanged.emit()
            self.ctx.toast(f"Restored {Path(path).name}. Previous data saved as {Path(safety).name}", "success",
                           timeout=8000)
        self.ctx.run(restore_backup, self.ctx.repo, path, on_result=done,
                     on_error=lambda m: self.ctx.toast(f"Restore failed: {m}", "danger"))


class AdvancedSection(Section):
    def __init__(self, ctx) -> None:
        super().__init__("Advanced", "Developer tools. Visible because LEADGEN_DEV=1 is set.")
        self.ctx = ctx
        card = Card(padding=20, spacing=8)
        self.btn = button("Import legacy DB…", "database")
        self.btn.clicked.connect(self.pick)
        card.add(_field("Import legacy lead-gen DB", "Copies leads and opt-outs from the old lead-gen SQLite file. "
                        "The old file is opened read-only.", self.btn))
        self.dest = QComboBox()
        self.dest.setMaximumWidth(340)
        card.add(_field("Destination project", "Imported leads go into this project. The default creates a project "
                        "called Legacy import.", self.dest))
        self.lay.addWidget(card)
        self._fill_dest()
        ctx.projectsChanged.connect(self._fill_dest)
        self.finish()

    def _fill_dest(self) -> None:
        cur = self.dest.currentData()
        self.dest.clear()
        self.dest.addItem("Legacy import (new project)", None)
        for pr in self.ctx.repo.list_projects():
            self.dest.addItem(pr["name"], int(pr["id"]))
        i = self.dest.findData(cur)
        self.dest.setCurrentIndex(max(0, i))

    def pick(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Legacy leads.db", str(Path.home()), "SQLite (*.db)")
        if path:
            self.run_import(path)

    def run_import(self, path: str, project_id: int | None = None) -> None:
        from ...services.importer import import_legacy_db
        project_id = project_id if project_id is not None else self.dest.currentData()
        self.btn.setEnabled(False)

        def done(c: dict[str, int]) -> None:
            self.btn.setEnabled(True)
            self.ctx.projects_changed()
            self.ctx.leadsChanged.emit()
            self.ctx.toast(f"Imported {c.get('added', 0):,} leads, {c.get('duplicate', 0):,} duplicates, "
                           f"{c.get('optouts', 0):,} opt-outs", "success", timeout=8000)
        self.ctx.run(import_legacy_db, path, self.ctx.repo, self.ctx.country_code, project_id=project_id,
                     on_result=done,
                     on_error=lambda m: (self.btn.setEnabled(True), self.ctx.toast(f"Import failed: {m}", "danger")))


class AboutSection(Section):
    def __init__(self, ctx) -> None:
        super().__init__("About")
        card = Card(padding=20, spacing=10)
        row = QHBoxLayout()
        from ..widgets.sidebar import Wordmark
        col = QVBoxLayout()
        col.setSpacing(4)
        col.addWidget(Wordmark(34))
        col.addWidget(label(f"Version {__version__}", "small"))
        row.addLayout(col, 1)
        card.add(row)
        card.add(label("Find local businesses, keep them organised, and reach out at a sensible pace. Your leads "
                       "and messages stay on this computer.", "muted", wrap=True))
        self.lay.addWidget(card)
        from ..widgets.privacy_panel import PrivacyPanel
        self.lay.addWidget(PrivacyPanel(ctx, collapsible=False))
        keys = Card("Keyboard shortcuts", padding=20, spacing=6)
        for k, d in (("Ctrl K", "Command palette"), ("Ctrl F", "Search"), ("Ctrl E", "Export"),
                     ("Ctrl 1 to 9", "Jump to a page"), ("Ctrl B", "Collapse the sidebar"),
                     ("Esc", "Close panels")):
            r = QHBoxLayout()
            r.addWidget(label(d), 1)
            r.addWidget(label(k, "kbd"))
            keys.add(r)
        self.lay.addWidget(keys)
        self.finish()


class _Placeholder(Section):
    def __init__(self, title: str) -> None:
        super().__init__(title)
        self.lay.addWidget(EmptyState(f"{title} arrives in a later update",
                                      "You'll connect your account here once sending is available.",
                                      kind="history", compact=True))
        self.finish()


def _license_factory(ctx):
    from .settings_license import LicenseSection
    return LicenseSection(ctx)


def _ai_providers_factory(ctx):
    from .settings_ai_providers import AIProvidersSection
    return AIProvidersSection(ctx)


def _register_core() -> None:
    reg = registry.register_settings_section
    reg("general", "General", "sliders", GeneralSection, 10)
    reg("scoring", "Scoring", "flame", ScoringSection, 20)
    reg("compliance", "Compliance", "shield", ComplianceSection, 30)
    reg("ai_providers", "AI Providers", "sparkles", _ai_providers_factory, 52)
    reg("license", "License", "lock", _license_factory, 55)
    reg("data", "Data", "database", DataSection, 60)
    if os.environ.get("LEADGEN_DEV") == "1":
        reg("advanced", "Advanced", "terminal", AdvancedSection, 90)
    else:
        registry._sections.pop("advanced", None)
    reg("about", "About", "info", AboutSection, 100)


class SettingsPage(Page):
    key = "settings"

    def __init__(self, ctx) -> None:
        super().__init__(ctx, "Settings", "")
        self.title_label.hide()
        _register_core()
        row = QHBoxLayout()
        row.setSpacing(32)
        nav = QVBoxLayout()
        nav.setSpacing(2)
        nav.addWidget(label("Settings", "h1"))
        nav.addSpacing(12)
        self.stack = QStackedWidget()
        self.buttons: dict[str, NavButton] = {}
        self.sections: dict[str, QWidget] = {}
        for sec in registry.settings_sections():
            b = NavButton(sec.key, sec.title, sec.icon, enabled=True)
            b.setFixedWidth(200)
            b.clicked.connect(lambda _=False, k=sec.key: self.show_section(k))
            nav.addWidget(b)
            self.buttons[sec.key] = b
            w = sec.factory(ctx) if sec.factory else _Placeholder(sec.title)
            if sec.factory is None:
                b.hint = "Soon"
            sa = QScrollArea()
            sa.setWidgetResizable(True)
            sa.setFrameShape(QFrame.Shape.NoFrame)
            w.setMaximumWidth(760)
            sa.setWidget(w)
            self.sections[sec.key] = w
            self.stack.addWidget(sa)
        nav.addStretch(1)
        row.addLayout(nav)
        row.addWidget(self.stack, 1)
        self.body.addLayout(row, 1)
        self.current = ""
        self.show_section(ctx.setting("ui.settings_section", "general") or "general")

    def show_section(self, key: str) -> None:
        if key not in self.sections:
            key = "general"
        self.current = key
        for k, b in self.buttons.items():
            b.set_active(k == key)
        self.stack.setCurrentWidget(self.sections[key].parentWidget().parentWidget())
        self.ctx.set_setting("ui.settings_section", key)

    def section(self, key: str) -> QWidget | None:
        return self.sections.get(key)

    def on_navigate(self, payload: dict[str, Any]) -> None:
        if payload.get("section"):
            self.show_section(payload["section"])
        if payload.get("action") == "backup":
            self.show_section("data")
            self.sections["data"].backup()


def create(ctx) -> SettingsPage:
    return SettingsPage(ctx)
