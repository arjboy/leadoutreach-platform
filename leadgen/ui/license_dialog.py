"""Activation prompt shown by the release-channel startup gate when LeadGen has no valid license.

It never imports the licensing package (only leadgen/ui/app.py may): the caller passes ``activate_fn(key, share)``,
which returns None on success or a plain-language error message."""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout

DISCLOSURE = ("Activating contacts the LeadGen license server once and sends your license key and a scrambled hardware "
              "fingerprint (not the raw hardware IDs). After that LeadGen checks in about every six hours. Your leads, "
              "messages and contacts never leave this computer.")
USAGE_TEXT = ("Share anonymous usage counts (counts only, never lead or message content). You can change this later "
              "in Settings.")


class ActivationDialog(QDialog):
    def __init__(self, message: str, activate_fn: Callable[[str, bool], str | None], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Activate LeadGen")
        self.setModal(True)
        self.setMinimumWidth(460)
        self._activate = activate_fn
        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        head = QLabel("Activate LeadGen")
        head.setTextFormat(Qt.TextFormat.PlainText)
        lay.addWidget(head)
        self.message = QLabel(message)
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.message.setWordWrap(True)
        lay.addWidget(self.message)
        self.key = QLineEdit()
        self.key.setPlaceholderText("LGEN-XXXX-XXXX-XXXX-XXXX-XXXX")
        self.key.setMaxLength(64)
        lay.addWidget(self.key)
        self.share = QCheckBox(USAGE_TEXT)
        self.share.setChecked(True)
        lay.addWidget(self.share)
        note = QLabel(DISCLOSURE)
        note.setTextFormat(Qt.TextFormat.PlainText)
        note.setWordWrap(True)
        lay.addWidget(note)
        self.error = QLabel("")
        self.error.setTextFormat(Qt.TextFormat.PlainText)
        self.error.setWordWrap(True)
        self.error.hide()
        lay.addWidget(self.error)
        row = QHBoxLayout()
        row.addStretch(1)
        self.quit_btn = QPushButton("Quit")
        self.ok_btn = QPushButton("Activate")
        self.ok_btn.setDefault(True)
        row.addWidget(self.quit_btn)
        row.addWidget(self.ok_btn)
        lay.addLayout(row)
        self.quit_btn.clicked.connect(self.reject)
        self.ok_btn.clicked.connect(self.submit)
        self.key.returnPressed.connect(self.submit)

    def submit(self) -> None:
        key = self.key.text().strip()
        if not key:
            self._show_error("Paste your license key first.")
            return
        self.ok_btn.setEnabled(False)
        try:
            err = self._activate(key, self.share.isChecked())
        finally:
            self.ok_btn.setEnabled(True)
        if err:
            self._show_error(err)
        else:
            self.accept()

    def _show_error(self, text: str) -> None:
        self.error.setText(text)
        self.error.show()
