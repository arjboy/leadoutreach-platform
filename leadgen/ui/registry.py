"""Page + settings-section registries.

Later milestones add pages without touching the shell: create
``leadgen/ui/pages/outreach.py`` that calls ``register_page("outreach", ...)`` at import
time. The main window imports ``leadgen.ui.pages.<key>`` for every PLANNED key and shows a
"Soon" placeholder for keys that are still unregistered.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

# factory(ctx: AppContext) -> QWidget
PageFactory = Callable[[Any], Any]


@dataclass(order=True)
class PageSpec:
    order: int
    key: str = field(compare=False)
    title: str = field(compare=False)
    icon: str = field(compare=False)
    factory: PageFactory | None = field(compare=False, default=None)
    shortcut: bool = field(compare=False, default=True)

    @property
    def available(self) -> bool:
        return self.factory is not None


@dataclass(order=True)
class SettingsSection:
    order: int
    key: str = field(compare=False)
    title: str = field(compare=False)
    icon: str = field(compare=False)
    factory: PageFactory | None = field(compare=False, default=None)


# key, title, icon, order - reserved slots filled by milestones D-F
PLANNED_PAGES = (("outreach", "Outreach", "send", 40), ("campaigns", "Campaigns", "kanban", 50))
PLANNED_SETTINGS = (("whatsapp", "WhatsApp", "message", 40), ("email", "Email accounts", "mail", 50))

_pages: dict[str, PageSpec] = {}
_sections: dict[str, SettingsSection] = {}


def register_page(key: str, title: str, icon: str, factory: PageFactory, order: int | None = None) -> PageSpec:
    if order is None:
        planned = {k: o for k, _, _, o in PLANNED_PAGES}
        order = planned.get(key, (max((p.order for p in _pages.values()), default=0) + 10))
    spec = PageSpec(order, key, title, icon, factory)
    _pages[key] = spec
    return spec


def unregister_page(key: str) -> None:
    _pages.pop(key, None)


def page(key: str) -> PageSpec | None:
    return _pages.get(key)


def pages(include_planned: bool = True) -> list[PageSpec]:
    out = dict(_pages)
    if include_planned:
        for key, title, icon, order in PLANNED_PAGES:
            out.setdefault(key, PageSpec(order, key, title, icon, None))
    return sorted(out.values())


def register_settings_section(key: str, title: str, icon: str, factory: PageFactory,
                              order: int | None = None) -> SettingsSection:
    if order is None:
        planned = {k: o for k, _, _, o in PLANNED_SETTINGS}
        order = planned.get(key, max((s.order for s in _sections.values()), default=0) + 10)
    sec = SettingsSection(order, key, title, icon, factory)
    _sections[key] = sec
    return sec


def settings_sections(include_planned: bool = True) -> list[SettingsSection]:
    out = dict(_sections)
    if include_planned:
        for key, title, icon, order in PLANNED_SETTINGS:
            out.setdefault(key, SettingsSection(order, key, title, icon, None))
    return sorted(out.values())


def load_extensions() -> list[str]:
    """Import optional page modules for planned keys. Returns the keys that loaded."""
    import importlib

    loaded = []
    for key, *_ in (*PLANNED_PAGES, *PLANNED_SETTINGS):
        for mod in (f"leadgen.ui.pages.{key}", f"leadgen.ui.settings_{key}"):
            try:
                importlib.import_module(mod)
                loaded.append(key)
                break
            except ModuleNotFoundError as exc:
                if exc.name != mod:
                    raise
    return loaded
