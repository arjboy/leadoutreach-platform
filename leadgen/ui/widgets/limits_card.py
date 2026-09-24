"""Sending-limits form for one channel (daily cap, delays, quiet hours, warm-up, stop-after-failures).

The WhatsApp panel has its own copy of this form; the email settings section uses this card. Both persist through
``outreach.Limits`` so the runner picks the values up the next time it starts.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QCheckBox, QFormLayout, QHBoxLayout, QSpinBox, QWidget

from ...services.outreach import Limits
from .base import Card, button, label


def _spin(lo: int, hi: int, suffix: str) -> QSpinBox:
    s = QSpinBox()
    s.setRange(lo, hi)
    s.setSuffix(suffix)
    s.setMinimumWidth(110)
    return s


class LimitsCard(Card):
    saved = Signal()

    def __init__(self, repo, channel: str, parent: QWidget | None = None) -> None:
        super().__init__("Sending limits", "Spread messages out so your account stays in good standing.", parent)
        self.repo, self.channel = repo, channel
        self.sp_cap = _spin(1, 1000, " / day")
        self.sp_min = _spin(1, 3600, " s")
        self.sp_max = _spin(1, 3600, " s")
        self.sp_qs = _spin(0, 23, ":00")
        self.sp_qe = _spin(0, 23, ":00")
        self.cb_warm = QCheckBox("Warm-up ramp (start low and add more each sending day)")
        self.sp_ws = _spin(1, 1000, " on day 1")
        self.sp_step = _spin(0, 1000, " more / day")
        self.sp_fail = _spin(1, 50, " failures in a row")
        form = QFormLayout()
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(10)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint)
        delay = QHBoxLayout()
        delay.addWidget(self.sp_min)
        delay.addWidget(label("to", "muted"))
        delay.addWidget(self.sp_max)
        delay.addStretch(1)
        quiet = QHBoxLayout()
        quiet.addWidget(self.sp_qs)
        quiet.addWidget(label("to", "muted"))
        quiet.addWidget(self.sp_qe)
        quiet.addWidget(label("no sending in this window; same hour turns it off", "faint"))
        quiet.addStretch(1)
        warm = QHBoxLayout()
        warm.addWidget(self.sp_ws)
        warm.addWidget(self.sp_step)
        warm.addStretch(1)
        form.addRow(label("Daily cap", "muted"), self.sp_cap)
        form.addRow(label("Random delay", "muted"), delay)
        form.addRow(label("Quiet hours", "muted"), quiet)
        form.addRow("", self.cb_warm)
        form.addRow(label("Warm-up", "muted"), warm)
        form.addRow(label("Stop after", "muted"), self.sp_fail)
        self.add(form)
        row = QHBoxLayout()
        self.msg = label("", "small")
        self.btn = button("Save limits", variant="primary")
        row.addWidget(self.msg, 1)
        row.addWidget(self.btn)
        self.add(row)
        self.cb_warm.toggled.connect(self._sync_warm)
        self.btn.clicked.connect(self.save)
        self.load()

    def load(self) -> Limits:
        lm = Limits.load(self.repo, self.channel)
        self.sp_cap.setValue(lm.daily_cap)
        self.sp_min.setValue(int(lm.min_delay_s))
        self.sp_max.setValue(int(lm.max_delay_s))
        self.sp_qs.setValue(lm.quiet_start)
        self.sp_qe.setValue(lm.quiet_end)
        self.cb_warm.setChecked(lm.warmup)
        self.sp_ws.setValue(lm.warmup_start)
        self.sp_step.setValue(lm.warmup_step)
        self.sp_fail.setValue(lm.stop_after_consecutive_failures)
        self._sync_warm(lm.warmup)
        return lm

    def limits(self) -> Limits:
        return Limits(daily_cap=self.sp_cap.value(), min_delay_s=float(self.sp_min.value()),
                      max_delay_s=float(self.sp_max.value()), quiet_start=self.sp_qs.value(),
                      quiet_end=self.sp_qe.value(), warmup=self.cb_warm.isChecked(),
                      warmup_start=self.sp_ws.value(), warmup_step=self.sp_step.value(),
                      stop_after_consecutive_failures=self.sp_fail.value()).normalized()

    def save(self) -> Limits:
        note = ""
        if self.sp_max.value() < self.sp_min.value():
            self.sp_max.setValue(self.sp_min.value())
            note = " Max delay raised to match the minimum."
        lm = self.limits()
        lm.save(self.repo, self.channel)
        self.msg.setText("Saved." + note)
        self.saved.emit()
        return lm

    def _sync_warm(self, on: bool) -> None:
        self.sp_ws.setEnabled(bool(on))
        self.sp_step.setEnabled(bool(on))
