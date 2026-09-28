"""Styled frameless dialogs (used instead of QMessageBox for routine flow)."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QVBoxLayout, QWidget

from .. import icons, theme
from .base import apply_shadow, button, label


class _Scrim(QWidget):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setGeometry(parent.rect())
        self.show()
        self.raise_()

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), theme.c("scrim"))
        p.end()


class StyledDialog(QDialog):
    def __init__(self, parent: QWidget | None, title: str, body: str = "", icon: str | None = None,
                 role: str = "accent", width: int = 420) -> None:
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setModal(True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 16, 24, 32)
        self.card = QFrame()
        self.card.setObjectName("Overlay")
        self.card.setFixedWidth(width)
        apply_shadow(self.card, "lg")
        outer.addWidget(self.card)
        self.lay = QVBoxLayout(self.card)
        self.lay.setContentsMargins(24, 22, 24, 20)
        self.lay.setSpacing(14)
        head = QHBoxLayout()
        head.setSpacing(12)
        if icon:
            ic = QLabel()
            ic.setFixedSize(36, 36)
            ic.setAlignment(Qt.AlignmentFlag.AlignCenter)
            ic.setPixmap(icons.pixmap(icon, theme.fg_role(role), 18))
            ic.setStyleSheet(f"background: {theme.hex_(theme.soft_role(role))}; border-radius: 10px;")
            head.addWidget(ic, 0, Qt.AlignmentFlag.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(6)
        self.title = label(title, "h2", wrap=True)
        col.addWidget(self.title)
        if body:
            self.body = label(body, "muted", wrap=True)
            col.addWidget(self.body)
        head.addLayout(col, 1)
        self.lay.addLayout(head)
        self.content = QVBoxLayout()
        self.content.setSpacing(10)
        self.lay.addLayout(self.content)
        self.buttons = QHBoxLayout()
        self.buttons.setSpacing(8)
        self.buttons.addStretch(1)
        self.lay.addSpacing(4)
        self.lay.addLayout(self.buttons)
        self._scrim: _Scrim | None = None

    def showEvent(self, e) -> None:  # noqa: N802
        win = self.parentWidget().window() if self.parentWidget() else None
        if win is not None and self._scrim is None and win.isVisible():
            self._scrim = _Scrim(win)
        self.adjustSize()
        if win is not None:
            g = win.frameGeometry()
            self.move(g.center().x() - self.width() // 2, g.top() + max(80, (g.height() - self.height()) // 3))
        super().showEvent(e)

    def done(self, r: int) -> None:
        if self._scrim is not None:
            self._scrim.deleteLater()
            self._scrim = None
        super().done(r)

    def keyPressEvent(self, e) -> None:  # noqa: N802
        if e.key() == Qt.Key.Key_Escape:
            self.reject()
        else:
            super().keyPressEvent(e)


class ConfirmDialog(StyledDialog):
    def __init__(self, parent: QWidget | None, title: str, body: str = "", confirm_text: str = "Confirm",
                 cancel_text: str = "Cancel", danger: bool = False, icon: str | None = None) -> None:
        super().__init__(parent, title, body, icon or ("trash" if danger else "info"),
                         "danger" if danger else "accent")
        self.cancel_btn = button(cancel_text)
        self.cancel_btn.clicked.connect(self.reject)
        self.ok_btn = button(confirm_text, variant="danger" if danger else "primary")
        self.ok_btn.clicked.connect(self.accept)
        self.ok_btn.setDefault(True)
        self.buttons.addWidget(self.cancel_btn)
        self.buttons.addWidget(self.ok_btn)

    @classmethod
    def ask(cls, parent, title: str, body: str = "", confirm_text: str = "Confirm", danger: bool = False,
            icon: str | None = None) -> bool:
        return cls(parent, title, body, confirm_text, danger=danger, icon=icon).exec() == QDialog.DialogCode.Accepted


class AlertDialog(StyledDialog):
    """A single-button 'OK' notice (e.g. a plan limit refusal) - the styled replacement for QMessageBox.warning."""

    def __init__(self, parent: QWidget | None, title: str, body: str = "", role: str = "warning",
                 icon: str | None = "alert") -> None:
        super().__init__(parent, title, body, icon, role)
        self.ok_btn = button("OK", variant="primary")
        self.ok_btn.clicked.connect(self.accept)
        self.ok_btn.setDefault(True)
        self.buttons.addWidget(self.ok_btn)

    @classmethod
    def show(cls, parent, title: str, body: str = "", role: str = "warning", icon: str | None = "alert") -> None:
        cls(parent, title, body, role, icon).exec()


class PromptDialog(StyledDialog):
    def __init__(self, parent: QWidget | None, title: str, body: str = "", placeholder: str = "",
                 confirm_text: str = "Save", value: str = "", icon: str | None = "edit") -> None:
        super().__init__(parent, title, body, icon)
        self.edit = QLineEdit(value)
        self.edit.setPlaceholderText(placeholder)
        self.content.addWidget(self.edit)
        cancel = button("Cancel")
        cancel.clicked.connect(self.reject)
        self.ok_btn = button(confirm_text, variant="primary")
        self.ok_btn.clicked.connect(self.accept)
        self.ok_btn.setDefault(True)
        self.buttons.addWidget(cancel)
        self.buttons.addWidget(self.ok_btn)
        self.edit.textChanged.connect(lambda s: self.ok_btn.setEnabled(bool(s.strip())))
        self.ok_btn.setEnabled(bool(value.strip()))

    @classmethod
    def ask(cls, parent, title: str, body: str = "", placeholder: str = "", confirm_text: str = "Save",
            value: str = "", icon: str | None = "edit") -> str | None:
        d = cls(parent, title, body, placeholder, confirm_text, value, icon)
        d.edit.setFocus()
        if d.exec() == QDialog.DialogCode.Accepted:
            return d.edit.text().strip()
        return None
