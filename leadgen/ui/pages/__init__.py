"""Core pages. Extra pages register themselves via ``leadgen.ui.registry.register_page``."""
from __future__ import annotations

from .. import registry


def _lazy(module: str):
    def factory(ctx):
        import importlib

        return importlib.import_module(f"leadgen.ui.pages.{module}").create(ctx)
    return factory


CORE = (
    ("dashboard", "Dashboard", "dashboard", 10),
    ("projects", "Projects", "folder", 15),
    ("search", "Find leads", "search", 20),
    ("leads", "Leads", "users", 30),
    ("settings", "Settings", "settings", 90),
)


def register_core_pages() -> None:
    for key, title, icon, order in CORE:
        if registry.page(key) is None:
            registry.register_page(key, title, icon, _lazy(key), order)
