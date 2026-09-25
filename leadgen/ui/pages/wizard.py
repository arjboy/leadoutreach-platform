"""First-run wizard. Shown while settings key ``first_run_done`` is unset."""
from __future__ import annotations

import re

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QSizePolicy, QStackedWidget, QVBoxLayout,
    QWidget,
)

from ... import branding
from .. import icons, theme
from ..widgets import Illustration, button, label
from ..widgets.sidebar import LogoMark
from ..widgets.window_chrome import ChromeMixin
from .activation import ActivationPage

STEPS = ("Welcome", "About you", "Region", "First project", "Appearance", "Chrome", "Done")
DEFAULT_PROJECT = "My first project"


def first_run_needed(repo) -> bool:
    return not repo.get_setting("first_run_done")


def check_chrome() -> tuple[bool, str]:
    try:
        from ...services.scraper import MapsScraper
    except ImportError:
        return False, "The search engine isn't installed in this build yet. You can still import and manage leads."
    try:
        return MapsScraper.check_chrome()
    except Exception as exc:  # never let a probe crash the wizard
        return False, f"Could not check for Chrome: {exc}"


class _Stepper(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.current = 0
        self.total = len(STEPS)
        self.setFixedHeight(28)
        theme.on_change(lambda *_: self.update(), self)

    def set_current(self, i: int, total: int | None = None) -> None:
        self.current = i
        if total is not None:
            self.total = total
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        n = self.total
        gap = 6
        w = (self.width() - gap * (n - 1)) / n
        for i in range(n):
            r = QRectF(i * (w + gap), 12, w, 4)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.c("accent") if i <= self.current else theme.c("border"))
            p.drawRoundedRect(r, 2, 2)
        p.end()


class ThemeCard(QPushButton):
    """Clickable mini preview of a theme."""

    def __init__(self, key: str, title: str) -> None:
        super().__init__()
        self.key = key
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(172, 150)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._title = title
        self.setStyleSheet("QPushButton { background: transparent; border: none; }")
        theme.on_change(lambda *_: self.update(), self)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(172, 150)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(172, 150)

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        prev = QRectF(4, 4, self.width() - 8, 104)
        border = theme.c("accent") if self.isChecked() else theme.c("border")
        halves = ["light", "dark"] if self.key == "system" else [self.key]
        clip = QPainterPath()
        clip.addRoundedRect(prev, 10, 10)
        p.save()
        p.setClipPath(clip)
        for n, name in enumerate(halves):
            pal = theme.PALETTES[name]
            part = QRectF(prev.x() + n * prev.width() / len(halves), prev.y(), prev.width() / len(halves),
                          prev.height())
            from PySide6.QtGui import QColor
            p.fillRect(part, QColor(pal["bg"]))
            p.fillRect(QRectF(prev.x(), prev.y(), 38, prev.height()).intersected(part), QColor(pal["sidebar"]))
            for k in range(4):
                p.fillRect(QRectF(prev.x() + 8, prev.y() + 14 + k * 12, 22, 5).intersected(part),
                           QColor(pal["accent"] if k == 0 else pal["border_strong"]))
            card = QRectF(prev.x() + 48, prev.y() + 14, prev.width() - 58, 34).intersected(part)
            p.setPen(QPen(QColor(pal["border"]), 1))
            p.setBrush(QColor(pal["surface"]))
            p.drawRoundedRect(card, 5, 5)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(pal["accent"]))
            if part.contains(prev.x() + 56, prev.y() + 30):
                p.drawRoundedRect(QRectF(prev.x() + 56, prev.y() + 24, 30, 6), 3, 3)
            p.setBrush(QColor(pal["text_faint"]))
            p.drawRoundedRect(QRectF(prev.x() + 56, prev.y() + 36, 70, 4).intersected(part), 2, 2)
            card2 = QRectF(prev.x() + 48, prev.y() + 56, prev.width() - 58, 36).intersected(part)
            p.setPen(QPen(QColor(pal["border"]), 1))
            p.setBrush(QColor(pal["surface"]))
            p.drawRoundedRect(card2, 5, 5)
        p.restore()
        p.setPen(QPen(border, 2 if self.isChecked() else 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(prev, 10, 10)
        p.setFont(theme.font("body_strong"))
        p.setPen(theme.c("text"))
        p.drawText(QRectF(4, 116, self.width() - 8, 22), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   self._title)
        if self.isChecked():
            p.drawPixmap(int(self.width() - 22), 119, icons.pixmap("check-circle", "accent_text", 16))
        p.end()


class Wizard(ChromeMixin, QWidget):
    done = Signal()
    quitRequested = Signal()

    def __init__(self, ctx, backend=None, gate: tuple[str, str] | None = None) -> None:
        """``backend`` (release channel, not licensed yet) adds the activation page as step 0, before Welcome."""
        super().__init__()
        self.ctx = ctx
        self.backend, self.gate = backend, gate
        self.offset = 1 if backend is not None else 0
        self.setObjectName("AppRoot")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setWindowTitle(f"Welcome to {branding.APP_NAME}")
        self.resize(980, 640)
        self.setMinimumSize(860, 580)
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # left brand panel
        side = QFrame()
        side.setObjectName("Sidebar")
        side.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        side.setFixedWidth(320)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(32, 32, 32, 32)
        sl.setSpacing(12)
        brand = QHBoxLayout()
        brand.setSpacing(10)
        brand.addWidget(LogoMark(30))
        wm = label(branding.APP_NAME, "h3")
        wm.setStyleSheet("font-size: 16px; font-weight: 700;")
        brand.addWidget(wm)
        brand.addStretch(1)
        sl.addLayout(brand)
        sl.addStretch(1)
        art = Illustration("map")
        sl.addWidget(art, 0, Qt.AlignmentFlag.AlignHCenter)
        sl.addSpacing(8)
        tl = label("Local businesses, found and followed up.", "h2", wrap=True)
        sl.addWidget(tl)
        sl.addWidget(label("Search Google Maps by niche and city, keep every lead in one place, and see who "
                           "to contact first.", "muted", wrap=True))
        sl.addStretch(2)
        sl.addWidget(label("Your leads and messages stay in the data folder next to the app. Only the license check and anonymous "
                           "usage data (you can turn it off in Settings) go online.", "faint", wrap=True))
        root.addWidget(side)

        # right: steps
        main = QVBoxLayout()
        main.setContentsMargins(56, 40, 56, 32)
        main.setSpacing(24)
        self.stepper = _Stepper()
        main.addWidget(self.stepper)
        self.step_label = label("", "caption")
        main.addWidget(self.step_label)
        self.pages = QStackedWidget()
        main.addWidget(self.pages, 1)
        nav = QHBoxLayout()
        self.back_btn = button("Back", "chevron-left", "ghost")
        self.back_btn.clicked.connect(self.back)
        self.next_btn = button("Get started", None, "primary", "lg")
        self.next_btn.setMinimumWidth(150)
        self.next_btn.clicked.connect(self.next)
        nav.addWidget(self.back_btn)
        nav.addStretch(1)
        nav.addWidget(self.next_btn)
        main.addLayout(nav)
        root.addLayout(main, 1)

        self._build_pages()
        self.act_page = None
        if backend is not None:
            code, msg = gate or (None, "")
            self.act_page = ActivationPage(ctx, backend, code, msg, embedded=True)
            self.pages.addWidget(self.act_page)          # last in the stack, so the step indices below are unchanged
            self.act_page.activated.connect(lambda _r: self._show(0))
            self.act_page.quitRequested.connect(self.quitRequested.emit)
        self.index = 0
        self._show(-1 if backend is not None else 0)
        self.init_chrome(caption_h=40)      # frameless: floating minimize/maximize/close, header is draggable

    # ---- pages ------------------------------------------------------------------
    def _page(self, title: str, body: str = "") -> tuple[QWidget, QVBoxLayout]:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        lay.addWidget(label(title, "display", wrap=True))
        if body:
            b = label(body, "muted", wrap=True)
            b.setMaximumWidth(520)
            lay.addWidget(b)
        lay.addSpacing(12)
        self.pages.addWidget(w)
        return w, lay

    def _build_pages(self) -> None:
        _, l0 = self._page(f"Welcome to {branding.APP_NAME}", "A few quick questions and you're ready to find your first leads. "
                           "It takes under a minute.")
        for ic, t, s in (("search", "Find", "Search Google Maps for businesses in any niche and city."),
                         ("flame", "Prioritise", "Every lead gets a score so you call the right people first."),
                         ("users", "Follow up", "Track every conversation from first message to won.")):
            row = QHBoxLayout()
            row.setSpacing(14)
            tile = QLabel()
            tile.setFixedSize(36, 36)
            tile.setAlignment(Qt.AlignmentFlag.AlignCenter)

            def paint(*_, tile=tile, ic=ic):
                tile.setPixmap(icons.pixmap(ic, "accent_text", 18))
                tile.setStyleSheet(f"background: {theme.hex_('accent_soft')}; border-radius: 10px;")
            paint()
            theme.on_change(paint, tile)
            row.addWidget(tile)
            col = QVBoxLayout()
            col.setSpacing(1)
            tt = label(t)
            tt.setStyleSheet("font-weight: 600;")
            col.addWidget(tt)
            col.addWidget(label(s, "muted"))
            row.addLayout(col, 1)
            l0.addLayout(row)
            l0.addSpacing(6)
        l0.addStretch(1)

        _, l1 = self._page("What should we call you?", "Your name appears in the app and can be used to sign "
                           "your messages.")
        l1.addWidget(label("Your name", "caption"))
        self.name = QLineEdit(self.ctx.setting("user_name", "") or "")
        self.name.setPlaceholderText("e.g. Arth Sharma")
        self.name.setMaximumWidth(420)
        self.name.textChanged.connect(lambda *_: self._validate())
        l1.addWidget(self.name)
        l1.addSpacing(6)
        l1.addWidget(label("Email signature (optional)", "caption"))
        self.signature = QPlainTextEdit(self.ctx.setting("signature", "") or "")
        self.signature.setPlaceholderText("Regards,\nArth\nArth Web Studio")
        self.signature.setMaximumWidth(420)
        self.signature.setFixedHeight(100)
        l1.addWidget(self.signature)
        l1.addStretch(1)

        _, l2 = self._page("Where are your leads?", "Phone numbers without a country code get this one. "
                           "You can change it later in Settings.")
        l2.addWidget(label("Default country code", "caption"))
        row = QHBoxLayout()
        plus = label("+", "h2")
        row.addWidget(plus)
        self.cc = QLineEdit(self.ctx.country_code)
        self.cc.setMaxLength(4)
        self.cc.setFixedWidth(100)
        self.cc.textChanged.connect(lambda *_: self._validate())
        row.addWidget(self.cc)
        row.addStretch(1)
        l2.addLayout(row)
        quick = QHBoxLayout()
        quick.setSpacing(6)
        for cc, name in (("91", "India"), ("1", "US & Canada"), ("44", "UK"), ("971", "UAE"), ("61", "Australia")):
            b = button(f"{name} +{cc}", size="sm")
            b.setProperty("pill", True)
            b.clicked.connect(lambda _=False, cc=cc: self.cc.setText(cc))
            quick.addWidget(b)
        quick.addStretch(1)
        l2.addLayout(quick)
        l2.addStretch(1)

        _, lp = self._page("Create your first project", "A project keeps the leads for one client or niche "
                           "together. You can add more later and switch between them from the top bar.")
        lp.addWidget(label("Project name", "caption"))
        self.project_name = QLineEdit(DEFAULT_PROJECT)
        self.project_name.setPlaceholderText("e.g. Restaurants for Spice Route")
        self.project_name.setMaximumWidth(420)
        self.project_name.textChanged.connect(lambda *_: self._validate())
        lp.addWidget(self.project_name)
        lp.addSpacing(6)
        lp.addWidget(label("Client (optional)", "caption"))
        self.project_client = QLineEdit()
        self.project_client.setPlaceholderText("Who are you finding leads for?")
        self.project_client.setMaximumWidth(420)
        lp.addWidget(self.project_client)
        lp.addStretch(1)

        _, l3 = self._page("Pick a look", "Match Windows switches between light and dark with your system.")
        cards = QHBoxLayout()
        cards.setSpacing(16)
        self.theme_cards: dict[str, ThemeCard] = {}
        for key, title in (("system", "Match Windows"), ("light", "Light"), ("dark", "Dark")):
            c = ThemeCard(key, title)
            c.clicked.connect(lambda _=False, k=key: self._pick_theme(k))
            cards.addWidget(c)
            self.theme_cards[key] = c
        cards.addStretch(1)
        l3.addLayout(cards)
        l3.addStretch(1)
        self._pick_theme(theme.manager().mode, apply=False)

        _, l4 = self._page("Check for Google Chrome", f"{branding.APP_NAME} searches Google Maps using the Chrome browser on this "
                           "computer. Nothing is installed.")
        self.chrome_box = QFrame()
        self.chrome_box.setProperty("card", True)
        cb = QHBoxLayout(self.chrome_box)
        cb.setContentsMargins(16, 14, 16, 14)
        cb.setSpacing(12)
        self.chrome_icon = QLabel()
        self.chrome_icon.setFixedSize(20, 20)
        cb.addWidget(self.chrome_icon, 0, Qt.AlignmentFlag.AlignTop)
        self.chrome_msg = label("Not checked yet.", None, wrap=True)
        cb.addWidget(self.chrome_msg, 1)
        self.chrome_btn = button("Check now", "refresh")
        self.chrome_btn.clicked.connect(self.run_chrome_check)
        cb.addWidget(self.chrome_btn, 0, Qt.AlignmentFlag.AlignTop)
        self.chrome_box.setMaximumWidth(560)
        l4.addWidget(self.chrome_box)
        l4.addWidget(label("You can skip this and import leads from a spreadsheet instead.", "faint"))
        l4.addStretch(1)
        self._set_chrome(None, "Not checked yet.")

        _, l5 = self._page("You're all set", "Your workspace is empty and ready. Start by finding leads in a "
                           "city you know, or import a list you already have.")
        tip = QFrame()
        tip.setProperty("card", "flat")
        tl = QHBoxLayout(tip)
        tl.setContentsMargins(14, 12, 14, 12)
        tl.setSpacing(10)
        tl.addWidget(label("Ctrl K", "kbd"))
        tl.addWidget(label("opens the command palette from anywhere.", "muted"), 1)
        tip.setMaximumWidth(460)
        l5.addWidget(tip)
        l5.addStretch(1)

    # ---- behaviour ------------------------------------------------------------------
    def _pick_theme(self, key: str, apply: bool = True) -> None:
        for k, c in self.theme_cards.items():
            c.setChecked(k == key)
        self._theme = key
        if apply:
            theme.manager().set_mode(key)

    def _set_chrome(self, ok: bool | None, msg: str) -> None:
        role, ic = {True: ("success", "check-circle"), False: ("warning", "alert"), None: ("text_faint", "browser")}[ok]
        self.chrome_icon.setPixmap(icons.pixmap(ic, role, 20))
        self.chrome_msg.setText(msg)
        self.chrome_ok = ok

    def run_chrome_check(self) -> None:
        self.chrome_btn.setEnabled(False)
        self._set_chrome(None, "Checking…")
        self.ctx.run(check_chrome, on_result=lambda r: (self._set_chrome(*r), self.chrome_btn.setEnabled(True)),
                     on_error=lambda m: (self._set_chrome(False, m), self.chrome_btn.setEnabled(True)))

    def _validate(self) -> None:
        ok = True
        if self.index == 1:
            ok = bool(self.name.text().strip())
        elif self.index == 2:
            ok = bool(re.fullmatch(r"\d{1,4}", self.cc.text().strip()))
        elif self.index == 3:
            ok = bool(self.project_name.text().strip())
        self.next_btn.setEnabled(ok)

    def _show(self, i: int) -> None:
        self.index = i
        total = len(STEPS) + self.offset
        if i < 0:                                   # activation: it has its own Activate / Quit buttons
            self.pages.setCurrentWidget(self.act_page)
        else:
            self.pages.setCurrentIndex(i)
        self.stepper.set_current(i + self.offset, total)
        self.step_label.setText(f"Step {i + self.offset + 1} of {total}")
        self.back_btn.setVisible(0 < i < len(STEPS))
        self.next_btn.setVisible(i >= 0)
        self.next_btn.setText({0: "Get started", len(STEPS) - 1: f"Open {branding.APP_NAME}"}.get(i, "Continue"))
        self._validate()
        if i < 0:
            self.act_page.focus_key()
        if i == 1:
            self.name.setFocus()
        if i == 3:
            self.project_name.setFocus()
            self.project_name.selectAll()
        if i == 5 and self.chrome_ok is None:
            self.run_chrome_check()

    def back(self) -> None:
        if self.index > 0:
            self._show(self.index - 1)

    def next(self) -> None:
        if self.index < len(STEPS) - 1:
            self._show(self.index + 1)
        else:
            self.finish()

    def _create_first_project(self) -> int | None:
        """Create the project named in the wizard and make it active. An existing project of that name is reused."""
        repo = self.ctx.repo
        name = self.project_name.text().strip() or DEFAULT_PROJECT
        try:
            pid = repo.create_project(name, self.project_client.text().strip())
        except ValueError:
            existing = [p for p in repo.list_projects(include_archived=True) if p["name"].lower() == name.lower()]
            if not existing:
                return None
            pid = int(existing[0]["id"])
            if existing[0]["status"] != "active":
                repo.unarchive_project(pid)
        self.ctx.set_active_project(pid)
        return pid

    def finish(self) -> None:
        name = self.name.text().strip()
        self.ctx.set_setting("user_name", name)
        self.ctx.set_setting("signature", self.signature.toPlainText())
        # keys used by outreach templates ({my_name} / {my_signature}); never overwrite a value the user already set
        if not self.ctx.setting("my_name"):
            self.ctx.set_setting("my_name", name)
        if not self.ctx.setting("my_signature"):
            self.ctx.set_setting("my_signature", self.signature.toPlainText())
        self._create_first_project()
        self.ctx.set_setting("default_country_code", re.sub(r"\D", "", self.cc.text()) or "91")
        self.ctx.set_setting("theme", self._theme)
        self.ctx.set_setting("first_run_done", "1")
        self.done.emit()
