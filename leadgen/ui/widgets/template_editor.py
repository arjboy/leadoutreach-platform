"""Message templates: list, editor with merge chips, live preview (WhatsApp bubble / email) and character counter."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit,
                               QPushButton, QVBoxLayout, QWidget)

from ...services import outreach
from ...services.email_sender import DEFAULT_UNSUBSCRIBE_TEXT
from .. import theme
from .base import Card, FlowLayout, button, label
from .empty_state import EmptyState

MERGE_TAGS = outreach.MERGE_TAGS
SAMPLE_LEAD = {"name": "Sunrise Dental Clinic", "city": "Pune", "niche": "dentist", "email": "hello@sunrise-dental.in",
               "phone_norm": "919812345678"}
STARTERS = {
    "whatsapp": ("Friendly intro",
                 "Hi {first_name}, this is {my_name}. I noticed {name} in {city} and had a quick idea that could help "
                 "you get more customers. Happy to share it here if you're interested?\n\n{my_signature}"),
    "email": ("Friendly intro",
              "Hi {first_name},\n\nI came across {name} in {city} and noticed a couple of quick wins that could bring "
              "you more customers. Would you be open to a short reply if I send them over?\n\nBest,\n{my_name}\n"
              "{my_signature}"),
}
STARTER_SUBJECT = "Quick idea for {name}"


def sample_lead(repo, project_id: int | None = None, skip: int = 0, channel: str = "whatsapp") -> dict[str, Any]:
    """A real lead (with a contact for this channel) from the active project for the preview, or a sample."""
    try:
        f: dict[str, Any] = {"has_email" if channel == "email" else "has_phone": True}
        if project_id is not None:
            f["project_id"] = project_id
        rows = repo.query_leads(f, "created_at", "desc", 1, skip)
        if not rows and skip:
            rows = repo.query_leads(f, "created_at", "desc", 1, 0)
        if rows:
            return dict(rows[0])
    except Exception:  # noqa: BLE001
        pass
    return dict(SAMPLE_LEAD)


def counter_text(body: str, channel: str) -> str:
    n = len(body)
    words = len(body.split())
    s = f"{n:,} character{'s' if n != 1 else ''} · {words:,} word{'s' if words != 1 else ''}"
    if channel == "whatsapp" and n > 700:
        s += " · long for a first message"
    return s


class Bubble(QFrame):
    """A WhatsApp-style outgoing message bubble."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("WaBubble")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 9, 12, 7)
        lay.setSpacing(3)
        self.text = QLabel()
        self.text.setWordWrap(True)
        self.text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.meta = QLabel("10:24  ✓✓")
        self.meta.setAlignment(Qt.AlignmentFlag.AlignRight)
        lay.addWidget(self.text)
        lay.addWidget(self.meta)
        self.restyle()
        theme.on_change(lambda *_: self.restyle(), self)

    def restyle(self) -> None:
        p = theme.palette()
        self.setStyleSheet(f"QFrame#WaBubble {{ background: {p['success_soft']}; border: 1px solid {p['success_soft']};"
                           f" border-radius: 12px; border-top-right-radius: 3px; }}")
        self.text.setStyleSheet(f"color: {p['text']}; background: transparent; font-size: 13px;")
        self.meta.setStyleSheet(f"color: {p['text_faint']}; background: transparent; font-size: 11px;")

    def set_text(self, text: str) -> None:
        self.text.setText(text or " ")


class Chat(QFrame):
    """Chat-window backdrop holding one outgoing bubble on the right."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("WaChat")
        self.bubble = Bubble()
        self.bubble.setMaximumWidth(300)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 16, 14, 16)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.bubble)
        lay.addLayout(row)
        self.restyle()
        theme.on_change(lambda *_: self.restyle(), self)

    def restyle(self) -> None:
        p = theme.palette()
        self.setStyleSheet(f"QFrame#WaChat {{ background: {p['surface_alt']}; border: 1px solid {p['border']};"
                           f" border-radius: 10px; }}")


class EmailPreview(QFrame):
    def __init__(self) -> None:
        super().__init__()
        self.setProperty("card", "flat")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(6)
        self.frm = label("", "small")
        self.to = label("", "small")
        self.subject = label("", "h3", wrap=True)
        self.body = label("", None, wrap=True)
        self.foot = label(DEFAULT_UNSUBSCRIBE_TEXT or "", "faint", wrap=True)
        for w in (self.frm, self.to, self.subject):
            lay.addWidget(w)
        lay.addSpacing(4)
        lay.addWidget(self.body)
        lay.addSpacing(4)
        lay.addWidget(self.foot)

    def set_email(self, sender: str, to: str, subject: str, body: str) -> None:
        self.frm.setText(f"From: {sender}")
        self.to.setText(f"To: {to}")
        self.subject.setText(subject or "(no subject)")
        self.body.setText(body)


class TemplatesPanel(QWidget):
    changed = Signal()

    def __init__(self, ctx, channel: str) -> None:
        super().__init__()
        self.ctx = ctx
        self.channel = channel
        self.current_id: int | None = None
        self._loading = False
        self._dirty = False
        self._skip = 0
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(16)

        # ---- list
        left = QVBoxLayout()
        left.setSpacing(8)
        head = QHBoxLayout()
        head.addWidget(label("Templates", "h3"), 1)
        self.b_new = button("New", "plus", None, "sm")
        self.b_new.clicked.connect(self.new_template)
        head.addWidget(self.b_new)
        left.addLayout(head)
        self.list = QListWidget()
        self.list.setFixedWidth(210)
        self.list.setSpacing(2)
        self.list.currentItemChanged.connect(self._on_select)
        left.addWidget(self.list, 1)
        root.addLayout(left)

        # ---- editor + preview stack
        self.stack = QVBoxLayout()
        self.empty = EmptyState("Write your first template", "Templates keep your messages consistent. Use merge "
                                "tags like {first_name} to personalise each one.", kind="history",
                                action=("Start from an example", self.new_template), action_icon="plus", compact=True)
        self.empty_holder = QFrame()
        self.empty_holder.setProperty("card", "flat")
        el = QVBoxLayout(self.empty_holder)
        el.addWidget(self.empty)
        self.editor_wrap = QWidget()
        ew = QHBoxLayout(self.editor_wrap)
        ew.setContentsMargins(0, 0, 0, 0)
        ew.setSpacing(16)

        ed = Card(padding=18, spacing=10)
        self.name = QLineEdit()
        self.name.setPlaceholderText("Template name")
        ed.add(label("Name", "section"))
        ed.add(self.name)
        self.subject_lbl = label("Subject", "section")
        self.subject = QLineEdit()
        self.subject.setPlaceholderText("Email subject")
        ed.add(self.subject_lbl)
        ed.add(self.subject)
        ed.add(label("Message", "section"))
        chips = QWidget()
        cl = FlowLayout(chips, 6)
        for t in MERGE_TAGS:
            b = QPushButton("{" + t + "}")
            b.setProperty("pill", True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setToolTip(f"Insert {{{t}}} at the cursor")
            b.clicked.connect(lambda _=False, tag=t: self.insert_tag(tag))
            cl.addWidget(b)
        ed.add(chips)
        self.body = QPlainTextEdit()
        self.body.setMinimumHeight(110)
        self.body.setPlaceholderText("Write your message…")
        ed.add(self.body, 1)
        self.counter = label("", "small")
        ed.add(self.counter)
        row = QHBoxLayout()
        self.status = label("", "small")
        row.addWidget(self.status, 1)
        self.b_del = button("Delete", "trash", "ghost", "sm")
        self.b_dup = button("Duplicate", "copy", None, "sm")
        self.b_save = button("Save", "check", "primary", "sm")
        for b in (self.b_del, self.b_dup, self.b_save):
            row.addWidget(b)
        ed.add(row)
        ew.addWidget(ed, 3)

        pv = Card("Preview", None, padding=18, spacing=10)
        self.sample_lbl = label("", "small", wrap=True)
        self.shuffle = button("", "refresh", "ghost", "sm", tooltip="Preview with another lead")
        pv.add_action(self.shuffle)
        pv.add(self.sample_lbl)
        self.chat = Chat()
        self.bubble = self.chat.bubble
        self.mail = EmailPreview()
        pv.add(self.chat)
        pv.add(self.mail)
        pv.body().addStretch(1)
        ew.addWidget(pv, 2)
        self.stack.addWidget(self.empty_holder)
        self.stack.addWidget(self.editor_wrap)
        root.addLayout(self.stack, 1)

        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(700)
        self._save_timer.timeout.connect(self.save)
        self.name.textEdited.connect(self._edited)
        self.subject.textEdited.connect(self._edited)
        self.body.textChanged.connect(self._edited)
        self.b_save.clicked.connect(self.save)
        self.b_dup.clicked.connect(self.duplicate)
        self.b_del.clicked.connect(self.delete)
        self.shuffle.clicked.connect(self._next_sample)
        self.subject.setVisible(channel == "email")
        self.subject_lbl.setVisible(channel == "email")
        self.chat.setVisible(channel == "whatsapp")
        self.mail.setVisible(channel == "email")
        self.reload()

    # ---- data ----
    def reload(self, select: int | None = None) -> None:
        rows = self.ctx.repo.list_templates(self.channel)
        self._loading = True
        self.list.clear()
        for r in rows:
            it = QListWidgetItem(r["name"] or "Untitled")
            it.setData(Qt.ItemDataRole.UserRole, r["id"])
            it.setSizeHint(QSize(190, 36))
            self.list.addItem(it)
        self._loading = False
        has = bool(rows)
        self.empty_holder.setVisible(not has)
        self.editor_wrap.setVisible(has)
        if has:
            want = select if select is not None else self.current_id
            idx = next((i for i, r in enumerate(rows) if r["id"] == want), 0)
            self.list.setCurrentRow(idx)
            self._load(rows[idx]["id"])
        else:
            self.current_id = None

    def _on_select(self, cur, _prev) -> None:
        if self._loading or cur is None:
            return
        self.flush()
        self._load(cur.data(Qt.ItemDataRole.UserRole))

    def _load(self, tid: int) -> None:
        r = self.ctx.repo.get_template(tid)
        if r is None:
            return
        self.current_id = tid
        self._loading = True
        self.name.setText(r["name"] or "")
        self.subject.setText(r["subject"] or "")
        self.body.setPlainText(r["body"] or "")
        self._loading = False
        self._dirty = False
        self.status.setText("")
        self.update_preview()

    def _edited(self, *_a) -> None:
        if self._loading:
            return
        self._dirty = True
        self.status.setText("Unsaved changes")
        self.update_preview()
        self._save_timer.start()

    def flush(self) -> None:
        if self._dirty:
            self.save()

    def save(self) -> None:
        self._save_timer.stop()
        if self.current_id is None:
            return
        name = self.name.text().strip() or "Untitled template"
        self.ctx.repo.update_template(self.current_id, name=name, subject=self.subject.text(),
                                      body=self.body.toPlainText())
        self._dirty = False
        self.status.setText("Saved")
        it = self.list.currentItem()
        if it is not None and it.text() != name:
            self._loading = True
            it.setText(name)
            self._loading = False
        self.changed.emit()

    def new_template(self) -> None:
        self.flush()
        name, body = STARTERS[self.channel]
        tid = self.ctx.repo.add_template(name if not self._name_taken(name) else name + " 2", self.channel, body,
                                         STARTER_SUBJECT if self.channel == "email" else "")
        self.reload(select=tid)
        self.name.setFocus()
        self.name.selectAll()
        self.changed.emit()

    def _name_taken(self, name: str) -> bool:
        return any(r["name"] == name for r in self.ctx.repo.list_templates(self.channel))

    def duplicate(self) -> None:
        self.flush()
        if self.current_id is None:
            return
        r = self.ctx.repo.get_template(self.current_id)
        tid = self.ctx.repo.add_template((r["name"] or "Template") + " copy", self.channel, r["body"], r["subject"])
        self.reload(select=tid)
        self.changed.emit()

    def delete(self) -> None:
        if self.current_id is None:
            return
        from .dialogs import ConfirmDialog
        if not ConfirmDialog.ask(self, "Delete this template?", "Messages already in the queue keep their text.",
                                 "Delete", danger=True):
            return
        self.ctx.repo.delete_template(self.current_id)
        self._dirty = False
        self.current_id = None
        self.reload()
        self.changed.emit()

    def insert_tag(self, tag: str) -> None:
        self.body.insertPlainText("{" + tag + "}")
        self.body.setFocus()

    def templates(self) -> list[Any]:
        return list(self.ctx.repo.list_templates(self.channel))

    # ---- preview ----
    def _project(self) -> int | None:
        from ..runtime import active_project
        return active_project(self.ctx)

    def _next_sample(self) -> None:
        self._skip += 1
        self.update_preview()

    def merged(self, text: str) -> str:
        lead = sample_lead(self.ctx.repo, self._project(), self._skip, self.channel)
        return outreach.merge_template(text, lead, outreach.sender_from_settings(self.ctx.repo))

    def update_preview(self) -> None:
        lead = sample_lead(self.ctx.repo, self._project(), self._skip, self.channel)
        sender = outreach.sender_from_settings(self.ctx.repo)
        body = outreach.merge_template(self.body.toPlainText(), lead, sender)
        self.counter.setText(counter_text(self.body.toPlainText(), self.channel))
        self.sample_lbl.setText(f"Previewing with {lead.get('name') or 'a sample lead'}"
                                f"{' in ' + lead['city'] if lead.get('city') else ''}")
        if self.channel == "whatsapp":
            self.bubble.set_text(body)
        else:
            me = sender.get("my_name") or "You"
            self.mail.set_email(me, lead.get("email") or "lead@example.com",
                                outreach.merge_template(self.subject.text(), lead, sender), body)
