"""Plan widgets: usage meters (Dashboard "Today" card, small chips) and the ONE consistent "locked" look for features the
plan does not include (dimmed control + lock icon + tooltip "Not included in your plan" + "See plans").

Everything reads ``ctx.plan`` (ui/plan.py) and repaints when it emits ``changed`` / ``usageChanged``. Wording only
uses ``branding.APP_NAME``-neutral text: no product owner, no e-mail address.
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QRectF, QSize, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QStackedLayout, QVBoxLayout, QWidget

from ... import entitlements as ents
from ...services import usage_meter
from .. import icons, theme
from .base import Card, button, divider, label, repolish, set_prop

LEVEL_ROLE = {"ok": "success", "warn": "warning", "full": "danger", "unlimited": "text_faint"}
METRIC_TITLE = {"leads_per_day": "New leads today", "leads_per_month": "New leads this month",
                "searches_per_day": "Searches today", "messages_per_day": "Messages today"}
SHORT_TITLE = {"leads_per_day": "Leads today", "leads_per_month": "Leads this month",
               "searches_per_day": "Searches today", "messages_per_day": "Messages today"}


def row_level(row: dict) -> str:
    return usage_meter.level(row.get("ratio"))


def value_text(row: dict) -> str:
    used, lim = row["used"], row["limit"]
    return f"{used:,} / {lim:,}" if lim is not None else f"{used:,} · Unlimited"


# ---------------------------------------------------------------------------
# meters
# ---------------------------------------------------------------------------
class MeterBar(QWidget):
    """Slim bar: green, amber from 80 %, red at 100 %."""

    def __init__(self) -> None:
        super().__init__()
        self.setFixedHeight(6)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._ratio: float | None = None
        self._level = "ok"
        theme.on_change(lambda *_: self.update(), self)

    def set_ratio(self, ratio: float | None, level: str) -> None:
        self._ratio, self._level = ratio, level
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(120, 6)

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect())
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.c("border"))
        p.drawRoundedRect(r, 3, 3)
        if self._ratio:
            p.setBrush(theme.c(LEVEL_ROLE.get(self._level, "success")))
            p.drawRoundedRect(QRectF(0, 0, max(6.0, r.width() * min(1.0, self._ratio)), r.height()), 3, 3)
        p.end()


class UsageRow(QWidget):
    """Title + 'used / limit' + bar (+ a one-line reset hint once the limit is used up)."""

    def __init__(self, name: str) -> None:
        super().__init__()
        self.name = name
        self.setProperty("usage_row", name)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(5)
        top = QHBoxLayout()
        top.setSpacing(8)
        self.title = label(METRIC_TITLE.get(name, name), "small")
        top.addWidget(self.title, 1)
        self.value = label("", None)
        self.value.setStyleSheet("font-weight: 600;")
        top.addWidget(self.value)
        lay.addLayout(top)
        self.bar = MeterBar()
        lay.addWidget(self.bar)
        self.note = label("", "faint", wrap=True)
        self.note.hide()
        lay.addWidget(self.note)

    def set_row(self, row: dict) -> None:
        lvl = row_level(row)
        self.level = lvl
        self.value.setText(value_text(row))
        role = LEVEL_ROLE[lvl]
        self.value.setStyleSheet("font-weight: 600;" + (f"color: {theme.hex_(role)};" if lvl in ("warn", "full") else ""))
        self.bar.setVisible(row["limit"] is not None)
        self.bar.set_ratio(row["ratio"], lvl)
        if lvl == "full":
            self.note.setText(usage_meter.reset_text("month" if row["scope"] == "month" else "day"))
            self.note.show()
        elif lvl == "warn" and row["remaining"] is not None:
            n = row["remaining"]
            self.note.setText(f"{n:,} left.")
            self.note.show()
        else:
            self.note.hide()


class TodayCard(Card):
    """Dashboard: leads, messages and searches against the plan's daily allowance (plus the monthly lead allowance
    when the plan has one)."""

    ROWS = ("leads_per_day", "messages_per_day", "searches_per_day", "leads_per_month")

    def __init__(self, ctx) -> None:
        super().__init__("Today", "What your plan allows per day", padding=18)
        self.ctx = ctx
        self.plan_badge = label("", "caption")
        self.add_action(self.plan_badge)
        self.rows: dict[str, UsageRow] = {}
        grid = QHBoxLayout()
        grid.setSpacing(28)
        for name in self.ROWS:
            r = UsageRow(name)
            self.rows[name] = r
            grid.addWidget(r, 1)
        self.add(grid)
        ctx.plan.changed.connect(self.refresh)
        ctx.plan.usageChanged.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        snap = {r["name"]: r for r in self.ctx.plan.snapshot()}
        for name, w in self.rows.items():
            row = snap.get(name)
            if row is None:
                w.hide()
                continue
            # the monthly row only appears when the plan has a monthly limit
            w.setVisible(name != "leads_per_month" or row["limit"] is not None)
            w.set_row(row)
        pn = self.ctx.plan.plan_name
        self.plan_badge.setText(f"{pn} plan" if pn else "")
        self.plan_badge.setVisible(bool(pn))


class UsageChip(QFrame):
    """Small counters for a page header, e.g. 'Leads today 12 / 50   Searches today 1 / 3'. Amber from 80 %, red at
    100 %."""

    def __init__(self, ctx, names: tuple[str, ...]) -> None:
        super().__init__()
        self.ctx, self.names = ctx, names
        set_prop(self, "usage_chip", True)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(16)
        self.labels: dict[str, QLabel] = {}
        for n in names:
            lb = QLabel()
            lb.setTextFormat(Qt.TextFormat.RichText)
            lb.setProperty("usage_row", n)
            self.labels[n] = lb
            lay.addWidget(lb)
        ctx.plan.changed.connect(self.refresh)
        ctx.plan.usageChanged.connect(self.refresh)
        theme.on_change(lambda *_: self.refresh(), self)
        self.refresh()

    def refresh(self) -> None:
        snap = {r["name"]: r for r in self.ctx.plan.snapshot()}
        faint, txt = theme.hex_("text_faint"), theme.hex_("text")
        for n, lb in self.labels.items():
            row = snap.get(n)
            if row is None or row["limit"] is None:      # unlimited: keep these small headers uncluttered
                lb.hide()
                continue
            lb.show()
            lvl = row_level(row)
            col = theme.hex_(LEVEL_ROLE[lvl]) if lvl in ("warn", "full") else txt
            lb.setText(f'<span style="color:{faint}">{SHORT_TITLE[n]}</span>&nbsp;&nbsp;'
                       f'<span style="color:{col}; font-weight:600">{value_text(row)}</span>')
            lb.setToolTip(usage_meter.limit_message(n, row["limit"]) if lvl == "full" and row["limit"] else "")
            lb.setProperty("level", lvl)
        self.setVisible(any(not lb.isHidden() for lb in self.labels.values()))


# ---------------------------------------------------------------------------
# locked features
# ---------------------------------------------------------------------------
def locked_tip(feature: str | None = None) -> str:
    return ents.LOCKED_TIP


class LockHint(QWidget):
    """Small 'lock icon  Not included in your plan · See plans' line to sit next to a locked control."""

    def __init__(self, ctx, text: str = ents.LOCKED_TIP) -> None:
        super().__init__()
        self.ctx = ctx
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.icon = QLabel()
        self.icon.setFixedSize(14, 14)
        lay.addWidget(self.icon)
        self.text = label(text, "faint")
        lay.addWidget(self.text)
        self.link = button(ents.LOCKED_HINT, None, "link", "sm")
        self.link.clicked.connect(ctx.plan.see_plans)
        lay.addWidget(self.link)
        lay.addStretch(1)
        theme.on_change(lambda *_: self._paint(), self)
        self._paint()

    def _paint(self) -> None:
        self.icon.setPixmap(icons.pixmap("lock", "text_faint", 14))


class LockedNotice(QFrame):
    """Whole-section locked state: lock tile, what is locked, one line of why, 'See plans'."""

    def __init__(self, ctx, feature: str, title: str | None = None, text: str | None = None) -> None:
        super().__init__()
        self.ctx, self.feature = ctx, feature
        name = title or ents.FEATURE_TITLES.get(feature, feature.capitalize())
        self.setProperty("locked_notice", feature)
        self.setProperty("card", True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 32, 28, 32)
        lay.setSpacing(10)
        self.tile = QLabel()
        self.tile.setFixedSize(44, 44)
        self.tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.tile, 0, Qt.AlignmentFlag.AlignHCenter)
        self.title = label(f"{name} isn't part of your plan", "h2", wrap=True)
        self.title.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(self.title)
        self.body = label(text or f"{ents.LOCKED_TIP}. Your data is safe; it is simply not available on the plan you "
                          "are on.", "muted", wrap=True)
        self.body.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(self.body)
        self.btn = button(ents.LOCKED_HINT, None, "primary")
        self.btn.clicked.connect(ctx.plan.see_plans)
        lay.addWidget(self.btn, 0, Qt.AlignmentFlag.AlignHCenter)
        self.foot = label("Contact support to change your plan.", "faint")
        self.foot.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(self.foot)
        theme.on_change(lambda *_: self._paint(), self)
        self._paint()

    def _paint(self) -> None:
        self.tile.setPixmap(icons.pixmap("lock", "text_muted", 22))
        self.tile.setStyleSheet(f"background: {theme.hex_('surface_alt')}; border: 1px solid {theme.hex_('border')};"
                                "border-radius: 22px;")


class FeatureGate(QWidget):
    """Shows ``inner`` while the plan includes ``feature``, else a LockedNotice; switches live. Unknown attributes are
    forwarded to ``inner`` so a gated page still looks like the page to callers and tests."""

    def __init__(self, ctx, feature: str, inner: QWidget, title: str | None = None, text: str | None = None) -> None:
        super().__init__()
        self.ctx, self.feature, self.inner = ctx, feature, inner
        self.setObjectName("Page")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._stack = QStackedLayout(self)
        self._stack.setContentsMargins(0, 0, 0, 0)
        self._stack.addWidget(inner)
        holder = QWidget()
        holder.setObjectName("Page")
        holder.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        hl = QVBoxLayout(holder)
        hl.setContentsMargins(32, 32, 32, 32)
        self.notice = LockedNotice(ctx, feature, title, text)
        self.notice.setMaximumWidth(520)
        hl.addStretch(1)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.notice, 100)
        row.addStretch(1)
        hl.addLayout(row)
        hl.addStretch(2)
        self._stack.addWidget(holder)
        self.key = getattr(inner, "key", "")
        ctx.plan.changed.connect(self.sync)
        self.sync()

    @property
    def locked(self) -> bool:
        return not self.ctx.plan.allows(self.feature)

    def sync(self) -> None:
        self._stack.setCurrentIndex(1 if self.locked else 0)

    # page protocol -> forwarded
    def on_show(self) -> None:
        self.sync()
        if not self.locked and hasattr(self.inner, "on_show"):
            self.inner.on_show()

    def on_navigate(self, payload) -> None:
        if not self.locked and hasattr(self.inner, "on_navigate"):
            self.inner.on_navigate(payload)

    def focus_search(self) -> bool:
        return False if self.locked else bool(getattr(self.inner, "focus_search", lambda: False)())

    def export(self) -> bool:
        return False

    def commands(self) -> list:
        return [] if self.locked else list(getattr(self.inner, "commands", lambda: [])())

    def __getattr__(self, name: str):
        if name in ("inner", "ctx", "feature"):
            raise AttributeError(name)
        return getattr(self.inner, name)


class _LockBinder(QObject):
    """Keeps one control locked/unlocked. ``reason_fn()`` returns the tooltip text while it must be locked, '' or None
    otherwise; it is re-evaluated whenever one of ``signals`` fires. While locked the control is dimmed (disabled),
    shows a lock icon and the reason, and swallows clicks / key presses even if other code re-enables it."""

    def __init__(self, w: QWidget, reason_fn, signals=(), icon: bool = True) -> None:
        super().__init__(w)
        self.w, self.reason_fn, self.icon = w, reason_fn, icon
        self.reason = ""
        self._enabled = w.isEnabled()
        self._tip = w.toolTip()
        self._icon_spec = getattr(icons, "_bound", {}).get(w)
        self._reapplying = False
        w.installEventFilter(self)
        for sig in signals:
            sig.connect(self.sync)
        self.sync()

    @property
    def locked(self) -> bool:
        return bool(self.reason)

    def sync(self, *_a) -> None:
        try:
            reason = self.reason_fn() or ""
        except Exception:  # noqa: BLE001
            return
        if reason == self.reason:
            return
        was, self.reason = self.locked, reason
        w = self.w
        if reason and not was:
            self._enabled, self._tip = w.isEnabled(), w.toolTip()
            w.setProperty("locked", True)
            if self.icon and hasattr(w, "setIcon") and hasattr(w, "setIconSize"):
                icons.bind(w, "lock", "text_faint", 14)
        if reason:
            w.setToolTip(reason)
            self._apply_disabled()
        elif was:
            w.setProperty("locked", False)
            w.setToolTip(self._tip)
            if self.icon and hasattr(w, "setIcon"):
                if self._icon_spec is not None:
                    icons.bind(w, *self._icon_spec)
                else:
                    icons._bound.pop(w, None)
                    from PySide6.QtGui import QIcon
                    w.setIcon(QIcon())
            w.setEnabled(self._enabled)
        repolish(w)

    def _apply_disabled(self) -> None:
        self._reapplying = True
        try:
            self.w.setEnabled(False)
        finally:
            self._reapplying = False

    def eventFilter(self, obj, ev) -> bool:  # noqa: N802
        if not self.reason or obj is not self.w:
            return False
        t = ev.type()
        if t == QEvent.Type.EnabledChange and self.w.isEnabled() and not self._reapplying:
            self._enabled = True                      # someone else enabled it: remember, keep it disabled
            self._apply_disabled()
            return False
        if t in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease, QEvent.Type.MouseButtonDblClick,
                 QEvent.Type.KeyPress, QEvent.Type.KeyRelease, QEvent.Type.Shortcut):
            return True
        return False


def feature_reason(ctx, feature: str) -> str:
    return "" if ctx.plan.allows(feature) else f"{ents.LOCKED_TIP}\n{ents.LOCKED_HINT} or contact support"


def lock_widget(ctx, w: QWidget, feature: str, icon: bool = True) -> _LockBinder:
    """Lock ``w`` whenever the plan does not include ``feature`` (and unlock it live when the plan changes)."""
    b = _LockBinder(w, lambda: feature_reason(ctx, feature), [ctx.plan.changed], icon)
    w._lock_binder = b
    return b


def limit_lock(ctx, w: QWidget, reason_fn, extra_signals=(), icon: bool = True) -> _LockBinder:
    """Lock ``w`` while ``reason_fn()`` returns a message (an exhausted count limit: accounts, projects ...)."""
    b = _LockBinder(w, reason_fn, [ctx.plan.changed, ctx.plan.usageChanged, *extra_signals], icon)
    w._lock_binder = b
    return b


def is_locked(w: QWidget) -> bool:
    b = getattr(w, "_lock_binder", None)
    return bool(b and b.locked)


def require(ctx, feature: str) -> bool:
    """For code paths (shortcuts, palette commands): True when allowed, else toast the reason and return False."""
    if ctx.plan.allows(feature):
        return True
    ctx.toast(ents.not_included_message(feature), "warning")
    return False


__all__ = ["FeatureGate", "LockHint", "LockedNotice", "MeterBar", "TodayCard", "UsageChip", "UsageRow",
           "feature_reason", "is_locked", "limit_lock", "lock_widget", "require", "divider"]
