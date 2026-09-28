"""Settings > AI Providers: bring-your-own-key AI provider connections, default provider and per-task routing.

Builds entirely on the already-merged foundation: ``leadgen/ai_keystore.py`` (encrypted local storage),
``leadgen/services/ai_providers.py`` (provider adapters + ``make_provider``) and
``leadgen/services/ai_routing.py`` (default / per-task provider_id, stored in the settings table). This module adds
no storage of its own and never logs/shows the raw API key -- only ``AIKeystore.masked_key()`` output is ever
displayed once a key is saved. "Test Connection" runs the real HTTP request on a worker thread (``ctx.run``), never
on the UI thread, and must succeed before "Save" is enabled for a brand-new key.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone

from PySide6.QtWidgets import QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from ... import entitlements as ents
from ...ai_keystore import AIKeystore, AIProviderConfig, new_provider_id
from ...services import ai_routing
from ...services.ai_providers import AIResult, make_provider
from .. import icons, theme
from ..widgets import Badge, Card, ConfirmDialog, StyledDialog, button, label
from ..widgets.plan_widgets import LockedNotice
from .settings import Section

KIND_LABELS: list[tuple[str, str]] = [
    ("openai", "OpenAI"),
    ("anthropic", "Anthropic"),
    ("gemini", "Google Gemini"),
    ("openrouter", "OpenRouter"),
    ("custom", "Custom (OpenAI-compatible)"),
]
KIND_TITLE = dict(KIND_LABELS)
DEFAULT_MODEL = {
    "openai": "gpt-4o-mini",
    "anthropic": "claude-3-5-haiku-20241022",
    "gemini": "gemini-1.5-flash",
    "openrouter": "",
    "custom": "",
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class ProviderDialog(StyledDialog):
    """Add-provider / replace-key dialog. Test Connection (off the UI thread) must succeed, against the exact
    field values on screen, before Save is enabled."""

    def __init__(self, parent, ctx, existing: AIProviderConfig | None = None) -> None:
        self.ctx = ctx
        self.existing = existing
        self.kind = existing.kind if existing else KIND_LABELS[0][0]
        title = f"Replace key: {existing.label}" if existing else "Add AI provider"
        super().__init__(parent, title, "", icon="sparkles")
        self._tested_ok = False
        self._tested_sig: tuple | None = None

        if existing is None:
            self.content.addWidget(label("Provider", "caption"))
            self.kind_combo = QComboBox()
            for k, t in KIND_LABELS:
                self.kind_combo.addItem(t, k)
            self.kind_combo.currentIndexChanged.connect(self._kind_changed)
            self.content.addWidget(self.kind_combo)
        else:
            self.content.addWidget(label(f"Provider: {KIND_TITLE.get(self.kind, self.kind)}", "small"))

        self.content.addWidget(label("Label", "caption"))
        self.label_edit = QLineEdit(existing.label if existing else "")
        self.label_edit.setPlaceholderText("e.g. My OpenAI")
        self.content.addWidget(self.label_edit)

        self.content.addWidget(label("API key", "caption"))
        self.key_edit = QLineEdit()
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_edit.setPlaceholderText("Enter the new key" if existing else "Paste your key")
        self.content.addWidget(self.key_edit)

        self.content.addWidget(label("Model", "caption"))
        self.model_edit = QLineEdit(existing.model if existing else DEFAULT_MODEL.get(self.kind, ""))
        self.model_edit.setPlaceholderText("Model id")
        self.content.addWidget(self.model_edit)

        self.base_url_label = label("Base URL", "caption")
        self.base_url_edit = QLineEdit(existing.base_url if existing else "")
        self.base_url_edit.setPlaceholderText("Provider's base URL (https, or http://localhost for a local server)")
        self.content.addWidget(self.base_url_label)
        self.content.addWidget(self.base_url_edit)
        self._sync_base_url_visible()

        status = QHBoxLayout()
        status.setSpacing(8)
        self.status_icon = label("")
        self.status_icon.setFixedSize(16, 16)
        self.status_icon.hide()
        status.addWidget(self.status_icon)
        self.status_label = label("", None, wrap=True)
        status.addWidget(self.status_label, 1)
        self.content.addLayout(status)

        self.cancel_btn = button("Cancel")
        self.cancel_btn.clicked.connect(self.reject)
        self.test_btn = button("Test Connection")
        self.test_btn.clicked.connect(self.test_connection)
        self.save_btn = button("Save", variant="primary")
        self.save_btn.setEnabled(False)
        self.save_btn.clicked.connect(self.save)
        self.buttons.addWidget(self.cancel_btn)
        self.buttons.addWidget(self.test_btn)
        self.buttons.addWidget(self.save_btn)

        for w in (self.label_edit, self.key_edit, self.model_edit, self.base_url_edit):
            w.textEdited.connect(self._invalidate_test)
        if existing is None:
            self.kind_combo.currentIndexChanged.connect(self._invalidate_test)

    # ---- field helpers ----
    def _kind_changed(self, _i: int = 0) -> None:
        self.kind = self.kind_combo.currentData()
        self.model_edit.setText(DEFAULT_MODEL.get(self.kind, ""))
        self._sync_base_url_visible()

    def _sync_base_url_visible(self) -> None:
        is_custom = self.kind == "custom"
        self.base_url_label.setVisible(is_custom)
        self.base_url_edit.setVisible(is_custom)

    def _field_signature(self) -> tuple:
        return (self.kind, self.label_edit.text(), self.key_edit.text(), self.model_edit.text(),
                self.base_url_edit.text() if self.kind == "custom" else "")

    def _invalidate_test(self, *_a) -> None:
        self._tested_ok = False
        self.save_btn.setEnabled(False)

    def _set_status(self, text: str, role: str | None) -> None:
        self.status_label.setText(text)
        self.status_label.setStyleSheet(f"color: {theme.hex_(role)};" if role else "")
        self.status_icon.setVisible(bool(role))
        if role:
            self.status_icon.setPixmap(icons.pixmap("check-circle" if role == "success" else "alert", role, 16))

    def _build_cfg(self) -> AIProviderConfig:
        base_url = self.base_url_edit.text().strip() if self.kind == "custom" else ""
        return AIProviderConfig(id="", kind=self.kind, label=self.label_edit.text().strip(), base_url=base_url,
                                api_key=self.key_edit.text(), model=self.model_edit.text().strip(), created_at="")

    # ---- actions ----
    def test_connection(self) -> None:
        cfg = self._build_cfg()
        sig = self._field_signature()
        self.test_btn.setEnabled(False)
        self.save_btn.setEnabled(False)
        self._set_status("Testing…", None)

        def fn() -> AIResult:
            try:
                provider = make_provider(cfg)
            except ValueError as exc:
                return AIResult(text="", ok=False, error=str(exc))
            return provider.test()

        def done(r: AIResult) -> None:
            self.test_btn.setEnabled(True)
            if r.ok:
                self._tested_ok = True
                self._tested_sig = sig
                self._set_status("Connection works.", "success")
                self.save_btn.setEnabled(self._field_signature() == self._tested_sig)
            else:
                self._tested_ok = False
                self._set_status(r.error or "Connection failed.", "danger")

        def fail(msg: str) -> None:
            self.test_btn.setEnabled(True)
            self._tested_ok = False
            self._set_status(msg or "Connection failed.", "danger")

        self.ctx.run(fn, on_result=done, on_error=fail)

    def save(self) -> None:
        if not (self._tested_ok and self._field_signature() == self._tested_sig):
            return
        self.accept()

    @classmethod
    def ask(cls, parent, ctx, existing: AIProviderConfig | None = None) -> AIProviderConfig | None:
        """Runs the dialog. Returns a fully-formed ``AIProviderConfig`` (id/created_at/last_test_* filled in) on a
        successful Save, else None."""
        d = cls(parent, ctx, existing)
        if d.exec() != QDialog.DialogCode.Accepted:
            return None
        cfg = d._build_cfg()
        return replace(cfg, id=existing.id if existing else new_provider_id(),
                       created_at=existing.created_at if existing else _now_iso(),
                       last_tested_at=_now_iso(), last_test_ok=True)


class AIProvidersSection(Section):
    def __init__(self, ctx) -> None:
        super().__init__("AI Providers", "Bring your own API key: OpenAI, Anthropic, Gemini, OpenRouter, or a "
                         "custom OpenAI-compatible endpoint. Keys are encrypted on this computer and are only ever "
                         "sent to the provider you choose.")
        self.ctx = ctx
        self.keystore = AIKeystore()
        self._routing_loading = False

        if not ents.current().allows("ai_byok"):
            notice = LockedNotice(ctx, "ai_byok")
            notice.setMaximumWidth(520)
            row = QHBoxLayout()
            row.addStretch(1)
            row.addWidget(notice, 100)
            row.addStretch(1)
            self.lay.addLayout(row)
            self.finish()
            return

        limit = ents.current().limit("ai_generations_per_day")
        if limit is not None:
            text = f"Your plan allows {limit} AI generations per day"
            try:
                from ...services import usage_meter
                if "ai_generations" in usage_meter.METRICS:
                    used = usage_meter.meter_for(ctx.repo).used("ai_generations")
                    text = f"AI generations: {used}/{limit} today"
            except Exception:  # noqa: BLE001 - the usage line must never break the page
                pass
            self.usage_label = label(text, "small")
            self.lay.addWidget(self.usage_label)

        card = Card("Providers", "Add the AI providers you want to use.", padding=20, spacing=10)
        self.rows_box = QVBoxLayout()
        self.rows_box.setSpacing(8)
        card.add(self.rows_box)
        self.empty_label = label("No providers connected yet.", "small")
        card.add(self.empty_label)
        add_row = QHBoxLayout()
        self.add_btn = button("Add provider", "plus", "primary")
        self.add_btn.clicked.connect(self.add_provider)
        add_row.addWidget(self.add_btn)
        add_row.addStretch(1)
        card.add(add_row)
        self.lay.addWidget(card)

        routing = Card("Routing", "Which provider handles which task.", padding=20, spacing=10)
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(10)
        grid.setColumnStretch(1, 1)
        self.default_combo = QComboBox()
        self.default_combo.currentIndexChanged.connect(self._default_changed)
        grid.addWidget(label("Default provider", "muted"), 0, 0)
        grid.addWidget(self.default_combo, 0, 1)
        self.task_combos: dict[str, QComboBox] = {}
        for i, (task_key, title) in enumerate(ai_routing.TASK_TITLES.items(), start=1):
            cb = QComboBox()
            cb.currentIndexChanged.connect(lambda _i=0, k=task_key: self._task_changed(k))
            grid.addWidget(label(title, "muted"), i, 0)
            grid.addWidget(cb, i, 1)
            self.task_combos[task_key] = cb
        routing.add(grid)
        self.lay.addWidget(routing)

        self.finish()
        self.reload()

    # ---- rows ----
    def reload(self) -> None:
        while self.rows_box.count():
            it = self.rows_box.takeAt(0)
            if it.widget():
                it.widget().hide()          # takeAt() alone leaves it painted until deleteLater() actually fires
                it.widget().deleteLater()
        configs = self.keystore.list()
        self.empty_label.setVisible(not configs)
        for cfg in configs:
            self.rows_box.addWidget(self._build_row(cfg))
        self._fill_routing(configs)

    def _build_row(self, cfg: AIProviderConfig) -> QWidget:
        row = QFrame()
        row.setProperty("card", "flat")
        lay = QHBoxLayout(row)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(10)
        col = QVBoxLayout()
        col.setSpacing(2)
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(label(cfg.label or KIND_TITLE.get(cfg.kind, cfg.kind)))
        role = "success" if cfg.last_test_ok is True else ("danger" if cfg.last_test_ok is False else "neutral")
        text = "Tested" if cfg.last_test_ok is True else ("Failed" if cfg.last_test_ok is False else "Not tested")
        badge = Badge(text, role=role, dot=True)
        top.addWidget(badge)
        top.addStretch(1)
        col.addLayout(top)
        col.addWidget(label(f"{KIND_TITLE.get(cfg.kind, cfg.kind)} · {self.keystore.masked_key(cfg.id)}", "small"))
        lay.addLayout(col, 1)
        test_btn = button("Test", "refresh", "ghost", "sm")
        test_btn.clicked.connect(lambda: self._test_existing(cfg.id, test_btn))
        lay.addWidget(test_btn)
        replace_btn = button("Replace Key", None, "ghost", "sm")
        replace_btn.clicked.connect(lambda: self._replace_key(cfg.id))
        lay.addWidget(replace_btn)
        remove_btn = button("Remove", "trash", "ghost", "sm")
        remove_btn.clicked.connect(lambda: self._remove(cfg.id))
        lay.addWidget(remove_btn)
        return row

    # ---- actions ----
    def add_provider(self) -> None:
        cfg = ProviderDialog.ask(self.window(), self.ctx)
        if cfg is None:
            return
        self.keystore.add(cfg)
        self.ctx.toast(f"Added {cfg.label or KIND_TITLE.get(cfg.kind, cfg.kind)}.", "success")
        self.reload()

    def _replace_key(self, provider_id: str) -> None:
        existing = self.keystore.get(provider_id)
        if existing is None:
            return
        cfg = ProviderDialog.ask(self.window(), self.ctx, existing=existing)
        if cfg is None:
            return
        self.keystore.update(provider_id, api_key=cfg.api_key, model=cfg.model, base_url=cfg.base_url,
                             label=cfg.label, last_tested_at=cfg.last_tested_at, last_test_ok=cfg.last_test_ok)
        self.ctx.toast("Key updated.", "success")
        self.reload()

    def _remove(self, provider_id: str) -> None:
        cfg = next((c for c in self.keystore.list() if c.id == provider_id), None)
        name = cfg.label if cfg and cfg.label else "this provider"
        if not ConfirmDialog.ask(self.window(), f"Remove {name}?",
                                 "This deletes the stored key. Anything routed to it switches to no provider "
                                 "(or falls back to the default).", "Remove", danger=True):
            return
        self.keystore.remove(provider_id)
        ai_routing.clear_provider_everywhere(self.ctx.repo, provider_id)
        self.ctx.toast("Provider removed.")
        self.reload()

    def _test_existing(self, provider_id: str, btn) -> None:
        full = self.keystore.get(provider_id)
        if full is None:
            return
        btn.setEnabled(False)

        def fn() -> AIResult:
            try:
                provider = make_provider(full)
            except ValueError as exc:
                return AIResult(text="", ok=False, error=str(exc))
            return provider.test()

        def done(r: AIResult) -> None:
            self.keystore.update(provider_id, last_tested_at=_now_iso(), last_test_ok=r.ok)
            self.ctx.toast("Connection works." if r.ok else (r.error or "Connection failed."),
                          "success" if r.ok else "danger")
            self.reload()

        def fail(msg: str) -> None:
            self.keystore.update(provider_id, last_tested_at=_now_iso(), last_test_ok=False)
            self.ctx.toast(msg or "Connection failed.", "danger")
            self.reload()

        self.ctx.run(fn, on_result=done, on_error=fail)

    # ---- routing ----
    def _fill_routing(self, configs: list[AIProviderConfig]) -> None:
        self._routing_loading = True
        try:
            default_id = ai_routing.get_default_provider_id(self.ctx.repo)
            self.default_combo.clear()
            self.default_combo.addItem("None", None)
            for c in configs:
                self.default_combo.addItem(c.label or KIND_TITLE.get(c.kind, c.kind), c.id)
            i = self.default_combo.findData(default_id)
            self.default_combo.setCurrentIndex(i if i >= 0 else 0)

            for task_key, cb in self.task_combos.items():
                cb.clear()
                cb.addItem("Use default", None)
                for c in configs:
                    cb.addItem(c.label or KIND_TITLE.get(c.kind, c.kind), c.id)
                route = ai_routing.get_task_route(self.ctx.repo, task_key)
                j = cb.findData(route)
                cb.setCurrentIndex(j if j >= 0 else 0)
        finally:
            self._routing_loading = False

    def _default_changed(self, _i: int) -> None:
        if self._routing_loading:
            return
        ai_routing.set_default_provider_id(self.ctx.repo, self.default_combo.currentData())

    def _task_changed(self, task_key: str) -> None:
        if self._routing_loading:
            return
        ai_routing.set_task_route(self.ctx.repo, task_key, self.task_combos[task_key].currentData())
