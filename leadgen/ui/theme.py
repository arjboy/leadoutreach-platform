"""Design tokens + QSS for LeadGen.

Every colour, size, radius and shadow used by the UI lives here. Widgets that paint
themselves read colours through :func:`c` so a theme switch is a single call to
:meth:`ThemeManager.set_mode`.

Direction: cool ink-slate neutrals with a single marigold accent. Marigold is the
"hot lead" colour of the product (High-priority score uses it too), so the accent
carries meaning instead of being decoration.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QGuiApplication

MODES = ("system", "dark", "light")

# ---------------------------------------------------------------------------
# Tokens
# ---------------------------------------------------------------------------
SPACE = {"xxs": 4, "xs": 8, "sm": 12, "md": 16, "lg": 24, "xl": 32}
RADIUS = {"sm": 8, "md": 10, "lg": 12, "pill": 999}

# type scale (px, weight). body 13 is the Qt-desktop sweet spot for Inter.
TYPE = {
    "display": (26, 600),
    "h1": (20, 600),
    "h2": (16, 600),
    "h3": (14, 600),
    "body": (13, 400),
    "body_strong": (13, 500),
    "small": (12, 400),
    "caption": (11, 500),
    "mono": (12, 400),
}

# QGraphicsDropShadowEffect params: (blur, y-offset, alpha 0-255) per theme
SHADOW = {
    "dark": {"sm": (12, 2, 90), "md": (28, 8, 120), "lg": (48, 16, 150)},
    "light": {"sm": (12, 2, 22), "md": (28, 8, 34), "lg": (48, 16, 48)},
}

ACCENT = "#F2B233"  # marigold, the single brand accent

PALETTES: dict[str, dict[str, str]] = {
    "dark": {
        "bg": "#12151B",
        "sidebar": "#161A21",
        "surface": "#1A1E26",
        "surface_alt": "#1F242E",
        "elevated": "#232834",
        "hover": "#242A36",
        "pressed": "#2C3342",
        "border": "#2A303C",
        "border_strong": "#39404F",
        "divider": "#232833",
        "text": "#E9EBF0",
        "text_muted": "#A0A8B7",
        "text_faint": "#6D7686",
        "accent": ACCENT,
        "accent_hover": "#F7C354",
        "accent_pressed": "#DB9C1E",
        "accent_text": "#F5C04F",
        "on_accent": "#1E1604",
        "accent_soft": "#3A3020",
        "focus": "#F2B233",
        "success": "#43BF85",
        "success_soft": "#18342A",
        "warning": "#F0894A",
        "warning_soft": "#3A2819",
        "danger": "#F06470",
        "danger_soft": "#3B1E24",
        "info": "#6CA2F5",
        "info_soft": "#1C2A40",
        "violet": "#A48BF7",
        "violet_soft": "#2A2340",
        "neutral": "#8B94A5",
        "neutral_soft": "#262C37",
        "scrim": "#99060810",
        "skeleton": "#232833",
        "skeleton_hi": "#2D3441",
        "selection": "#2E2A20",
        "chart_grid": "#252B36",
    },
    "light": {
        "bg": "#F6F7F9",
        "sidebar": "#EEF0F3",
        "surface": "#FFFFFF",
        "surface_alt": "#F9FAFB",
        "elevated": "#FFFFFF",
        "hover": "#F0F2F5",
        "pressed": "#E5E8ED",
        "border": "#E2E5EA",
        "border_strong": "#CBD0D8",
        "divider": "#ECEEF2",
        "text": "#161A21",
        "text_muted": "#5A6371",
        "text_faint": "#8A929F",
        "accent": ACCENT,
        "accent_hover": "#F5BD48",
        "accent_pressed": "#DFA021",
        "accent_text": "#96640A",
        "on_accent": "#1E1604",
        "accent_soft": "#FCF0D2",
        "focus": "#E0A21F",
        "success": "#1E9A61",
        "success_soft": "#E2F4EB",
        "warning": "#D26526",
        "warning_soft": "#FCEBDF",
        "danger": "#D63D4B",
        "danger_soft": "#FBE5E7",
        "info": "#2F6FDB",
        "info_soft": "#E4EDFC",
        "violet": "#7652E0",
        "violet_soft": "#EEE8FC",
        "neutral": "#6B7383",
        "neutral_soft": "#EDEFF2",
        "scrim": "#660B0D12",
        "skeleton": "#ECEEF1",
        "skeleton_hi": "#F5F6F8",
        "selection": "#FDF3DA",
        "chart_grid": "#EEF0F3",
    },
}

# semantic mappings used by badges / pills / charts
SCORE_ROLE = {"High": "accent", "Medium": "info", "Low": "neutral"}
PIPELINE_ROLE = {"New": "neutral", "Contacted": "info", "Replied": "violet", "Won": "success", "Lost": "danger"}
STATUS_ROLE = {"new": "neutral", "queued": "info", "sent": "violet", "replied": "success", "optout": "danger",
               "bad": "warning"}

REQUIRED_KEYS = frozenset(PALETTES["dark"])


def soft_role(role: str) -> str:
    return "accent_soft" if role == "accent" else f"{role}_soft"


def fg_role(role: str) -> str:
    return "accent_text" if role == "accent" else role


# ---------------------------------------------------------------------------
# Fonts
# ---------------------------------------------------------------------------
FONT_DIR = Path(__file__).resolve().parent.parent / "resources" / "fonts"
_font_family: str | None = None
_display_family: str | None = None


def load_fonts() -> str:
    """Register bundled Inter; return the UI family actually available."""
    global _font_family, _display_family
    if _font_family:
        return _font_family
    fams: set[str] = set()
    if FONT_DIR.is_dir():
        for f in sorted(FONT_DIR.glob("*.ttf")):
            fid = QFontDatabase.addApplicationFont(str(f))
            if fid >= 0:
                fams.update(QFontDatabase.applicationFontFamilies(fid))
    available = set(QFontDatabase.families()) | fams
    for cand in ("Inter", "Segoe UI Variable Text", "Segoe UI Variable", "Segoe UI"):
        if cand in available:
            _font_family = cand
            break
    else:
        _font_family = QFont().defaultFamily()
    _display_family = "Inter Display" if "Inter Display" in available else _font_family
    return _font_family


def font_family() -> str:
    return _font_family or load_fonts()


def display_family() -> str:
    load_fonts()
    return _display_family or font_family()


_font_cache: dict[tuple[str, str | None], QFont] = {}
_color_cache: dict[tuple[str, str], QColor] = {}


def font(role: str = "body", family: str | None = None) -> QFont:
    """A fresh QFont for a type-scale role (callers may mutate it)."""
    cached = _font_cache.get((role, family))
    if cached is None:
        cached = _font_cache[(role, family)] = _make_font(role, family)
    return QFont(cached)


def _make_font(role: str, family: str | None) -> QFont:
    size, weight = TYPE[role]
    fam = family or (display_family() if role in ("display", "h1") else font_family())
    if role == "mono":
        fam = "Cascadia Mono" if "Cascadia Mono" in QFontDatabase.families() else "Consolas"
    f = QFont(fam)
    f.setPixelSize(size)
    f.setWeight(QFont.Weight(weight))
    f.setHintingPreference(QFont.HintingPreference.PreferVerticalHinting)
    return f


def tabular(f: QFont) -> QFont:
    """Enable tabular figures so changing numbers do not jitter."""
    try:
        f.setFeature(QFont.Tag("tnum"), 1)
    except (AttributeError, TypeError):
        pass
    return f


# ---------------------------------------------------------------------------
# Theme manager
# ---------------------------------------------------------------------------
@dataclass
class _State:
    mode: str = "system"
    effective: str = "dark"


class ThemeManager(QObject):
    changed = Signal(str)  # effective theme name

    _instance: "ThemeManager | None" = None

    def __init__(self) -> None:
        super().__init__()
        self._s = _State()
        ThemeManager._instance = self
        app = QGuiApplication.instance()
        if app is not None:
            try:
                app.styleHints().colorSchemeChanged.connect(self._on_system_change)
            except (AttributeError, RuntimeError):
                pass
        self._s.effective = self._resolve(self._s.mode)

    @classmethod
    def instance(cls) -> "ThemeManager":
        if cls._instance is None:
            cls._instance = ThemeManager()
        return cls._instance

    @property
    def mode(self) -> str:
        return self._s.mode

    @property
    def effective(self) -> str:
        return self._s.effective

    @staticmethod
    def system_scheme() -> str:
        app = QGuiApplication.instance()
        if app is None:
            return "dark"
        try:
            scheme = app.styleHints().colorScheme()
        except AttributeError:
            return "dark"
        return "light" if scheme == Qt.ColorScheme.Light else "dark"

    def _resolve(self, mode: str) -> str:
        return self.system_scheme() if mode == "system" else mode

    def set_mode(self, mode: str) -> None:
        if mode not in MODES:
            mode = "system"
        self._s.mode = mode
        self.apply()

    def _request_scheme(self) -> None:
        """Ask Qt (6.8+) for an app-level colour scheme so native title bars match the theme."""
        app = QGuiApplication.instance()
        if app is None:
            return
        hints = app.styleHints()
        if not hasattr(hints, "setColorScheme"):
            return
        want = {"dark": Qt.ColorScheme.Dark, "light": Qt.ColorScheme.Light}.get(self._s.mode, Qt.ColorScheme.Unknown)
        self._busy = True
        try:
            hints.setColorScheme(want)
        except (AttributeError, RuntimeError, TypeError):
            pass
        finally:
            self._busy = False

    def apply(self) -> None:
        self._request_scheme()
        self._s.effective = self._resolve(self._s.mode)
        app = QGuiApplication.instance()
        if app is not None and hasattr(app, "setStyleSheet"):
            load_fonts()
            f = font("body")
            app.setFont(f)
            app.setStyleSheet(build_qss(self._s.effective))
        self.changed.emit(self._s.effective)

    def _on_system_change(self, *_: object) -> None:
        if getattr(self, "_busy", False):
            return
        if self._s.mode == "system" and self._resolve("system") != self._s.effective:
            self.apply()


def manager() -> ThemeManager:
    return ThemeManager.instance()


def current_name() -> str:
    inst = ThemeManager._instance
    return inst.effective if inst else "dark"


def palette(name: str | None = None) -> dict[str, str]:
    return PALETTES[name or current_name()]


def c(key: str, alpha: float | None = None) -> QColor:
    """Current-theme colour as QColor (optionally with alpha 0..1). Treat the result as read-only."""
    name = current_name()
    col = _color_cache.get((name, key))
    if col is None:
        col = _color_cache[(name, key)] = QColor(PALETTES[name][key])
    if alpha is not None:
        col = QColor(col)
        col.setAlphaF(alpha)
    return col


def hex_(key: str) -> str:
    return palette()[key]


def shadow(level: str = "md") -> tuple[int, int, int]:
    return SHADOW[current_name()][level]


class _Relay(QObject):
    """Child QObject so the connection dies with its owner widget."""

    def __init__(self, fn: Callable[[str], None], owner: QObject) -> None:
        super().__init__(owner)
        self._fn = fn

    def fire(self, name: str) -> None:
        try:
            self._fn(name)
        except RuntimeError:  # owner already half-destroyed
            pass


def on_change(fn: Callable[[str], None], owner: QObject | None = None) -> None:
    """Call fn(theme_name) after every theme switch. Pass owner to auto-disconnect on destroy."""
    if owner is not None:
        relay = _Relay(fn, owner)
        manager().changed.connect(relay.fire)
    else:
        manager().changed.connect(fn)


# ---------------------------------------------------------------------------
# QSS
# ---------------------------------------------------------------------------
def _asset_dir() -> Path:
    from .. import paths

    d = paths.data_dir() / "cache" / "ui"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _svg_asset(name: str, body: str, color: str) -> str:
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" '
           f'stroke-width="2.25" stroke-linecap="round" stroke-linejoin="round">{body}</svg>')
    p = _asset_dir() / f"{name}-{color.lstrip('#')}.svg"
    if not p.exists():
        p.write_text(svg, encoding="utf-8")
    return p.as_posix()


def build_qss(name: str) -> str:
    p = PALETTES[name]
    ff = font_family()
    dff = display_family()
    r = RADIUS
    chev = _svg_asset("chev-down", '<path d="m6 9 6 6 6-6"/>', p["text_muted"])
    chev_up = _svg_asset("chev-up", '<path d="m18 15-6-6-6 6"/>', p["text_muted"])
    check = _svg_asset("check", '<path d="M20 6 9 17l-5-5"/>', p["on_accent"])
    return f"""
* {{ outline: none; }}
QWidget {{
    font-family: "{ff}";
    font-size: 13px;
    color: {p['text']};
    selection-background-color: {p['accent_soft']};
    selection-color: {p['text']};
}}
QMainWindow, QDialog#Window, QWidget#AppRoot, QWidget#PageHost {{ background: {p['bg']}; }}
QWidget#Page, QScrollArea#PageScroll, QScrollArea#PageScroll > QWidget > QWidget {{ background: {p['bg']}; }}
QScrollArea {{ background: transparent; border: none; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}

/* ---------- text roles ---------- */
QLabel {{ background: transparent; }}
QLabel[role="display"] {{ font-family: "{dff}"; font-size: 26px; font-weight: 600; }}
QLabel[role="h1"] {{ font-family: "{dff}"; font-size: 20px; font-weight: 600; }}
QLabel[role="h2"] {{ font-size: 16px; font-weight: 600; }}
QLabel[role="h3"] {{ font-size: 14px; font-weight: 600; }}
QLabel[role="muted"] {{ color: {p['text_muted']}; }}
QLabel[role="faint"] {{ color: {p['text_faint']}; font-size: 12px; }}
QLabel[role="small"] {{ color: {p['text_muted']}; font-size: 12px; }}
QLabel[role="caption"] {{ color: {p['text_faint']}; font-size: 11px; font-weight: 500; }}
QLabel[role="metric"] {{ font-family: "{dff}"; font-size: 26px; font-weight: 600; }}
QLabel[role="section"] {{ color: {p['text_muted']}; font-size: 12px; font-weight: 600; }}
QLabel[role="link"] {{ color: {p['accent_text']}; }}
QLabel[role="kbd"] {{
    color: {p['text_muted']}; background: {p['surface_alt']}; border: 1px solid {p['border']};
    border-radius: 5px; padding: 1px 6px; font-size: 11px;
}}

/* ---------- surfaces ---------- */
QFrame[card="true"] {{
    background: {p['surface']};
    border: 1px solid {p['border']};
    border-radius: {r['md']}px;
}}
QFrame[card="flat"] {{
    background: {p['surface_alt']};
    border: 1px solid {p['divider']};
    border-radius: {r['sm']}px;
}}
QFrame[notice="info"] {{ background: {p['info_soft']}; border: 1px solid {p['info_soft']}; border-radius: {r['sm']}px; }}
QFrame[notice="warning"] {{ background: {p['warning_soft']}; border: 1px solid {p['warning_soft']}; border-radius: {r['sm']}px; }}
QFrame[notice="danger"] {{ background: {p['danger_soft']}; border: 1px solid {p['danger_soft']}; border-radius: {r['sm']}px; }}
QFrame[notice="success"] {{ background: {p['success_soft']}; border: 1px solid {p['success_soft']}; border-radius: {r['sm']}px; }}
QFrame[divider="h"] {{ background: {p['divider']}; max-height: 1px; min-height: 1px; border: none; }}
QFrame[divider="v"] {{ background: {p['divider']}; max-width: 1px; min-width: 1px; border: none; }}

QWidget#Sidebar {{ background: {p['sidebar']}; border-right: 1px solid {p['divider']}; }}
QWidget#TopBar {{ background: {p['bg']}; border-bottom: 1px solid {p['divider']}; }}
QFrame#Overlay {{
    background: {p['elevated']}; border: 1px solid {p['border']}; border-radius: {r['lg']}px;
}}
QFrame#Drawer {{
    background: {p['surface']}; border-left: 1px solid {p['border']};
}}
QFrame#BulkBar {{
    background: {p['elevated']}; border: 1px solid {p['border_strong']}; border-radius: {r['lg']}px;
}}

/* ---------- sidebar nav ---------- */
QPushButton[nav="true"] {{
    background: transparent; border: none; border-radius: {r['sm']}px;
    color: {p['text_muted']}; text-align: left; padding: 0 10px; font-weight: 500; min-height: 34px;
}}
QPushButton[nav="true"]:hover {{ background: {p['hover']}; color: {p['text']}; }}
QPushButton[nav="true"][active="true"] {{ background: {p['surface']}; color: {p['text']}; }}
QPushButton[nav="true"]:disabled {{ color: {p['text_faint']}; background: transparent; border: none; }}

/* ---------- buttons ---------- */
QPushButton, QToolButton {{
    background: {p['surface']};
    border: 1px solid {p['border']};
    border-radius: {r['sm']}px;
    padding: 0 12px;
    min-height: 32px;
    color: {p['text']};
    font-weight: 500;
}}
QPushButton:hover, QToolButton:hover {{ background: {p['hover']}; border-color: {p['border_strong']}; }}
QPushButton:pressed, QToolButton:pressed {{ background: {p['pressed']}; }}
QPushButton:disabled, QToolButton:disabled {{ color: {p['text_faint']}; background: {p['surface_alt']}; border-color: {p['divider']}; }}
QPushButton:focus, QToolButton:focus {{ border-color: {p['focus']}; }}
QPushButton[variant="primary"] {{
    background: {p['accent']}; border: 1px solid {p['accent']}; color: {p['on_accent']}; font-weight: 600;
}}
QPushButton[variant="primary"]:hover {{ background: {p['accent_hover']}; border-color: {p['accent_hover']}; }}
QPushButton[variant="primary"]:pressed {{ background: {p['accent_pressed']}; }}
QPushButton[variant="primary"]:disabled {{ background: {p['accent_soft']}; border-color: {p['accent_soft']}; color: {p['text_faint']}; }}
QPushButton[variant="primary"]:focus {{ border-color: {p['text']}; }}
QPushButton[variant="danger"] {{ background: {p['danger']}; border: 1px solid {p['danger']}; color: #FFFFFF; font-weight: 600; }}
QPushButton[variant="danger"]:hover {{ background: {p['danger']}; border-color: {p['text']}; }}
QPushButton[variant="ghost"], QToolButton[variant="ghost"] {{ background: transparent; border: 1px solid transparent; color: {p['text_muted']}; }}
QPushButton[variant="ghost"]:hover, QToolButton[variant="ghost"]:hover {{ background: {p['hover']}; color: {p['text']}; }}
QPushButton[variant="ghost"]:checked {{ background: {p['hover']}; color: {p['text']}; }}
QPushButton[variant="link"] {{ background: transparent; border: none; color: {p['accent_text']}; padding: 0; min-height: 20px; }}
QPushButton[variant="link"]:hover {{ text-decoration: underline; }}
QPushButton[size="sm"], QToolButton[size="sm"] {{ min-height: 28px; padding: 0 10px; font-size: 12px; }}
QPushButton[size="lg"] {{ min-height: 40px; padding: 0 18px; font-size: 14px; }}
QPushButton[icononly="true"], QToolButton[icononly="true"] {{ padding: 0; min-width: 32px; max-width: 32px; }}
QPushButton[size="sm"][icononly="true"], QToolButton[size="sm"][icononly="true"] {{ min-width: 28px; max-width: 28px; }}
QPushButton::menu-indicator, QToolButton::menu-indicator {{ image: none; width: 0; }}

/* filter pills + chips */
QPushButton[pill="true"], QToolButton[pill="true"] {{
    border-radius: 14px; min-height: 28px; padding: 0 12px; font-size: 12px; font-weight: 500;
    background: {p['surface']}; color: {p['text_muted']}; border: 1px solid {p['border']};
}}
QPushButton[pill="true"]:hover, QToolButton[pill="true"]:hover {{ color: {p['text']}; border-color: {p['border_strong']}; }}
QPushButton[pill="true"][active="true"], QToolButton[pill="true"][active="true"] {{
    background: {p['accent_soft']}; color: {p['accent_text']}; border-color: {p['accent_soft']};
}}
QPushButton[pill="true"]:checked {{ background: {p['accent_soft']}; color: {p['accent_text']}; border-color: {p['accent_soft']}; }}

/* segmented control */
QFrame#Segmented {{ background: {p['surface_alt']}; border: 1px solid {p['border']}; border-radius: {r['sm']}px; }}
QFrame#Segmented QPushButton {{ background: transparent; border: none; border-radius: 6px; min-height: 26px; padding: 0 12px; color: {p['text_muted']}; }}
QFrame#Segmented QPushButton:checked {{ background: {p['surface']}; color: {p['text']}; border: 1px solid {p['border']}; }}
QFrame#Segmented QPushButton:hover:!checked {{ color: {p['text']}; }}

/* ---------- inputs ---------- */
QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
    background: {p['surface']};
    border: 1px solid {p['border']};
    border-radius: {r['sm']}px;
    padding: 0 10px;
    min-height: 32px;
    selection-background-color: {p['accent_soft']};
}}
QPlainTextEdit, QTextEdit {{ padding: 8px 10px; }}
QLineEdit:hover, QPlainTextEdit:hover, QTextEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover {{ border-color: {p['border_strong']}; }}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{ border-color: {p['focus']}; }}
QLineEdit:disabled, QSpinBox:disabled, QComboBox:disabled {{ color: {p['text_faint']}; background: {p['surface_alt']}; }}
QLineEdit[search="true"] {{ padding-left: 32px; background: {p['surface']}; }}
QLineEdit[bare="true"] {{ border: none; background: transparent; padding: 0 4px; min-height: 24px; }}
QSpinBox::up-button, QDoubleSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::down-button {{
    width: 18px; border: none; background: transparent; subcontrol-origin: border;
}}
QSpinBox::up-button, QDoubleSpinBox::up-button {{ subcontrol-position: top right; margin: 3px 4px 0 0; }}
QSpinBox::down-button, QDoubleSpinBox::down-button {{ subcontrol-position: bottom right; margin: 0 4px 3px 0; }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image: url("{chev_up}"); width: 10px; height: 10px; }}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ image: url("{chev}"); width: 10px; height: 10px; }}
QComboBox {{ padding-right: 28px; }}
QComboBox::drop-down {{ border: none; width: 26px; subcontrol-origin: padding; subcontrol-position: center right; }}
QComboBox::down-arrow {{ image: url("{chev}"); width: 12px; height: 12px; }}
QComboBox QAbstractItemView {{
    background: {p['elevated']}; border: 1px solid {p['border']}; border-radius: {r['sm']}px;
    padding: 4px; outline: none; selection-background-color: {p['hover']}; selection-color: {p['text']};
}}
QComboBox QAbstractItemView::item {{ min-height: 28px; padding: 0 8px; border-radius: 6px; }}

QCheckBox, QRadioButton {{ spacing: 8px; background: transparent; }}
QCheckBox::indicator, QRadioButton::indicator {{
    width: 16px; height: 16px; border: 1px solid {p['border_strong']}; background: {p['surface']};
}}
QCheckBox::indicator {{ border-radius: 5px; }}
QRadioButton::indicator {{ border-radius: 8px; }}
QCheckBox::indicator:hover, QRadioButton::indicator:hover {{ border-color: {p['accent']}; }}
QCheckBox::indicator:checked {{ background: {p['accent']}; border-color: {p['accent']}; image: url("{check}"); }}
QRadioButton::indicator:checked {{ background: {p['surface']}; border: 5px solid {p['accent']}; width: 8px; height: 8px; }}

/* ---------- lists / tables ---------- */
QListWidget, QListView, QTreeView {{
    background: transparent; border: none; outline: none;
}}
QListWidget::item, QListView::item {{ border-radius: 6px; padding: 0 6px; color: {p['text']}; }}
QListWidget::item:hover, QListView::item:hover {{ background: {p['hover']}; }}
QListWidget::item:selected, QListView::item:selected {{ background: {p['hover']}; color: {p['text']}; }}
QTableView {{
    background: {p['surface']}; border: none; gridline-color: transparent; outline: none;
    selection-background-color: {p['selection']}; selection-color: {p['text']};
    alternate-background-color: {p['surface']};
}}
QTableView::item {{ border: none; border-bottom: 1px solid {p['divider']}; padding: 0 8px; }}
QHeaderView {{ background: {p['surface']}; border: none; }}
QHeaderView::section {{
    background: {p['surface']}; color: {p['text_muted']}; border: none;
    border-bottom: 1px solid {p['border']}; padding: 0 8px; font-size: 12px; font-weight: 600; min-height: 36px;
}}
QHeaderView::section:hover {{ color: {p['text']}; }}
QTableWidget QHeaderView::section {{ padding-left: 12px; }}
QHeaderView::down-arrow, QHeaderView::up-arrow {{ width: 0; height: 0; image: none; }}
QTableCornerButton::section {{ background: {p['surface']}; border: none; }}

/* ---------- scrollbars ---------- */
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {p['border_strong']}; border-radius: 3px; min-height: 36px; margin: 0 2px; }}
QScrollBar::handle:vertical:hover {{ background: {p['text_faint']}; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {p['border_strong']}; border-radius: 3px; min-width: 36px; margin: 2px 0; }}
QScrollBar::handle:horizontal:hover {{ background: {p['text_faint']}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; border: none; background: none; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}

/* ---------- menus / tooltips ---------- */
QMenu {{
    background: {p['elevated']}; border: 1px solid {p['border']}; border-radius: {r['md']}px; padding: 6px;
}}
QMenu::item {{ padding: 7px 28px 7px 10px; border-radius: 6px; color: {p['text']}; }}
QMenu::item:selected {{ background: {p['hover']}; }}
QMenu::item:disabled {{ color: {p['text_faint']}; }}
QMenu::separator {{ height: 1px; background: {p['divider']}; margin: 5px 4px; }}
QMenu::icon {{ padding-left: 8px; }}
QMenu::indicator {{ width: 14px; height: 14px; left: 8px; }}
QMenu::indicator:checked {{ image: url("{_svg_asset('check-m', '<path d="M20 6 9 17l-5-5"/>', p['accent_text'])}"); }}
QToolTip {{
    background: {p['elevated']}; color: {p['text']}; border: 1px solid {p['border']};
    border-radius: 6px; padding: 5px 8px; font-size: 12px;
}}

QProgressBar {{ background: {p['surface_alt']}; border: none; border-radius: 3px; max-height: 6px; min-height: 6px; text-align: center; color: transparent; }}
QProgressBar::chunk {{ background: {p['accent']}; border-radius: 3px; }}
QSlider::groove:horizontal {{ height: 4px; background: {p['border']}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {p['accent']}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {p['surface']}; border: 2px solid {p['accent']}; width: 12px; height: 12px; margin: -6px 0; border-radius: 8px; }}
QSplitter::handle {{ background: {p['divider']}; }}
"""
