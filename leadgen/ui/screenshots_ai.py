"""Dev-only: Settings > AI Providers + lead-detail AI insight screenshots (offscreen, fake data, no network).

    python -m leadgen.ui.screenshots_ai docs/screens
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QVBoxLayout, QWidget

from . import theme
from .screenshots import grab, pump


def _host(w: QWidget, size=(820, 760)) -> QWidget:
    host = QWidget()
    host.setObjectName("AppRoot")
    host.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    hl = QVBoxLayout(host)
    hl.setContentsMargins(24, 20, 24, 20)
    hl.addWidget(w)
    hl.addStretch(1)
    host.resize(*size)
    host.show()
    return host


def _shoot_settings(out: Path, mode: str, ctx_factory) -> list[Path]:
    import json as _json

    from ..ai_keystore import AIKeystore, AIProviderConfig
    from .pages.settings_ai_providers import AIProvidersSection

    shots: list[Path] = []

    # locked
    os.environ["LEADGEN_TEST_ENTITLEMENTS"] = _json.dumps({"features": {"ai_byok": False}})
    ctx = ctx_factory()
    w = AIProvidersSection(ctx)
    host = _host(w, (600, 420))
    pump(150)
    shots.append(grab(host, out / f"{mode}-settings-ai-locked.png"))
    host.close()

    # unlocked, empty
    os.environ["LEADGEN_TEST_ENTITLEMENTS"] = _json.dumps(
        {"features": {"ai_byok": True}, "limits": {"ai_generations_per_day": 20}})
    ctx2 = ctx_factory()
    w2 = AIProvidersSection(ctx2)
    host2 = _host(w2)
    pump(150)
    shots.append(grab(host2, out / f"{mode}-settings-ai-empty.png"))

    # add-provider dialog, blank
    w2.add_provider_dialog = None
    from .pages.settings_ai_providers import ProviderDialog

    dlg = ProviderDialog(host2, ctx2)
    dlg.show()
    pump(150)
    shots.append(grab(dlg, out / f"{mode}-settings-ai-add-dialog.png"))
    dlg.close()
    host2.close()

    # populated: one tested-ok, one never tested, one failed
    ks = AIKeystore()
    ks.add(AIProviderConfig(id="", kind="openai", label="My OpenAI", base_url="https://api.openai.com/v1",
                            api_key="sk-demo-not-a-real-key-12345", model="gpt-4o-mini", created_at="",
                            last_tested_at="2026-09-28T10:00:00Z", last_test_ok=True))
    ks.add(AIProviderConfig(id="", kind="anthropic", label="My Claude", base_url="https://api.anthropic.com",
                            api_key="sk-ant-demo-not-real-67890", model="claude-3-5-haiku-20241022", created_at="",
                            last_tested_at=None, last_test_ok=None))
    ks.add(AIProviderConfig(id="", kind="custom", label="Local Ollama", base_url="http://localhost:11434/v1",
                            api_key="unused", model="llama3.1", created_at="",
                            last_tested_at="2026-09-28T09:00:00Z", last_test_ok=False))
    ctx3 = ctx_factory()
    ctx3.repo = ctx2.repo
    w3 = AIProvidersSection(ctx3)
    w3.keystore = ks
    w3.reload()
    host3 = _host(w3)
    pump(150)
    shots.append(grab(host3, out / f"{mode}-settings-ai-populated.png"))
    host3.close()
    del os.environ["LEADGEN_TEST_ENTITLEMENTS"]
    return shots


def _shoot_lead_insight(out: Path, mode: str, ctx_factory) -> list[Path]:
    import json as _json

    from ..devtools import populate
    from .pages.lead_detail import LeadDetail
    from ..services.lead_insight import InsightResult

    shots: list[Path] = []

    # not entitled: nothing shown
    os.environ["LEADGEN_TEST_ENTITLEMENTS"] = _json.dumps({"features": {"ai_byok": False}})
    ctx = ctx_factory()
    populate(ctx.repo, 1, seed=42)
    lead = dict(ctx.repo.get_lead(ctx.repo.query_leads(None, "created_at", "desc", 1, 0)[0]["id"]))
    w = LeadDetail(ctx, lead)
    host = _host(w, (560, 520))
    pump(150)
    shots.append(grab(host, out / f"{mode}-lead-ai-not-entitled.png"))
    host.close()

    # entitled, no provider routed -> hint
    os.environ["LEADGEN_TEST_ENTITLEMENTS"] = _json.dumps(
        {"features": {"ai_byok": True}, "limits": {"ai_generations_per_day": 20}})
    ctx2 = ctx_factory()
    ctx2.repo = ctx.repo
    w2 = LeadDetail(ctx2, lead)
    host2 = _host(w2, (560, 520))
    pump(150)
    shots.append(grab(host2, out / f"{mode}-lead-ai-hint.png"))
    host2.close()

    # provider routed -> button
    from ..ai_keystore import AIKeystore, AIProviderConfig
    from ..services import ai_routing

    ks = AIKeystore()
    cfg = AIProviderConfig(id="", kind="openai", label="My OpenAI", base_url="https://api.openai.com/v1",
                           api_key="sk-demo", model="gpt-4o-mini", created_at="", last_tested_at=None,
                           last_test_ok=None)
    ks.add(cfg)
    pid = ks.list()[0].id
    ai_routing.set_default_provider_id(ctx.repo, pid)
    ctx3 = ctx_factory()
    ctx3.repo = ctx.repo
    w3 = LeadDetail(ctx3, lead)
    host3 = _host(w3, (560, 520))
    pump(150)
    shots.append(grab(host3, out / f"{mode}-lead-ai-button.png"))

    # simulate the three end states directly (no real network call)
    w3._ai_insight_done(InsightResult(ok=True, text="Strong local reputation (4.6★, 210 reviews) but no website "
                                      "listed -- lead with a free website review to open the conversation."))
    pump(150)
    shots.append(grab(host3, out / f"{mode}-lead-ai-success.png"))
    host3.close()

    w4 = LeadDetail(ctx3, lead)
    host4 = _host(w4, (560, 520))
    w4._ai_insight_done(InsightResult(ok=False, blocked_reason="limit_reached"))
    pump(150)
    shots.append(grab(host4, out / f"{mode}-lead-ai-limit-reached.png"))
    host4.close()

    w5 = LeadDetail(ctx3, lead)
    host5 = _host(w5, (560, 520))
    w5._ai_insight_done(InsightResult(ok=False, error="Request timed out after 20s."))
    pump(150)
    shots.append(grab(host5, out / f"{mode}-lead-ai-error.png"))
    host5.close()

    del os.environ["LEADGEN_TEST_ENTITLEMENTS"]
    return shots


def run(out_dir: str) -> list[Path]:
    from ..db.repo import Repo
    from .app import create_app
    from .context import AppContext

    create_app([])
    out = Path(out_dir)
    shots: list[Path] = []
    tm = theme.manager()
    for mode in ("dark", "light"):
        tm.set_mode(mode)
        tmp = tempfile.TemporaryDirectory(prefix="leadgen-ai-shots-", ignore_cleanup_errors=True)
        os.environ["LEADGEN_DATA_DIR"] = tmp.name

        def ctx_factory(_tmp=tmp):
            r = Repo(Path(_tmp.name) / "leadgen.db")
            r.set_setting("theme", mode)
            return AppContext(r)

        shots += _shoot_settings(out, mode, ctx_factory)
        shots += _shoot_lead_insight(out, mode, ctx_factory)
        tmp.cleanup()
    return shots


if __name__ == "__main__":
    for p in run(sys.argv[1] if len(sys.argv) > 1 else "docs/screens"):
        print(p)
