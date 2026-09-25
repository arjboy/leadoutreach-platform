"""Frameless window chrome: our own minimize / maximize-restore / close buttons, drag + resize, DWM polish.

One shared implementation for every top-level window (MainWindow, LockedWindow, Wizard):
* ``ChromeMixin`` - mix into a QMainWindow/QWidget, call ``init_chrome()``. The top ``CAPTION_H`` px of the window are
  the drag area (empty space only: child widgets that take the click - buttons, the search box - never start a drag),
  double-click toggles maximize, drags use ``startSystemMove`` so Windows snap keeps working.
* Windows: WS_THICKFRAME/min/max styles are restored after Qt drops them (so the minimize animation, taskbar
  click-to-minimize and snap work), WM_NCCALCSIZE removes the native frame, WM_NCHITTEST supplies the resize edges
  (cursors + resize are then native), DWM gives the Windows 11 rounded corners and shadow. Everything degrades to
  Qt-only behaviour off Windows / on older builds.
"""
from __future__ import annotations

import sys

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QWidget

from .. import icons, theme

CAPTION_H = 56           # drag area height (the TopBar height)
RESIZE_BORDER = 6        # invisible resize grip, px
BTN_W = 46

# hit classes returned by classify_hit
CLIENT, CAPTION = "client", "caption"
_EDGE_NAMES = {(1, 0): "left", (2, 0): "right", (0, 1): "top", (0, 2): "bottom",
               (1, 1): "topleft", (2, 1): "topright", (1, 2): "bottomleft", (2, 2): "bottomright"}


def classify_hit(x: int, y: int, w: int, h: int, *, maximized: bool = False, border: int = RESIZE_BORDER,
                 caption_h: int = CAPTION_H, no_drag: tuple[tuple[int, int, int, int], ...] = ()) -> str:
    """Where a point in a window of size w*h falls: an edge/corner name (left, topright, ...), 'caption' (draggable
    header) or 'client'. Rects in ``no_drag`` (x, y, w, h) - the window buttons - are always 'client'. Maximized
    windows have no resize edges."""
    if not maximized:
        cx = 1 if x < border else 2 if x >= w - border else 0
        cy = 1 if y < border else 2 if y >= h - border else 0
        if cx or cy:
            return _EDGE_NAMES[(cx, cy)]
    for rx, ry, rw, rh in no_drag:
        if rx <= x < rx + rw and ry <= y < ry + rh:
            return CLIENT
    return CAPTION if y < caption_h else CLIENT


class WindowControls(QWidget):
    """Minimize / maximize-restore / close, styled from theme tokens (close goes red on hover)."""
    minimizeRequested = Signal()
    maximizeRequested = Signal()
    closeRequested = Signal()

    def __init__(self, height: int = CAPTION_H, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("WindowControls")
        self._maximized = False
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.min_btn = self._mk("Minimize", self.minimizeRequested)
        self.max_btn = self._mk("Maximize", self.maximizeRequested)
        self.close_btn = self._mk("Close", self.closeRequested)
        self.close_btn.setProperty("close", True)
        for b in (self.min_btn, self.max_btn, self.close_btn):
            lay.addWidget(b)
            b.setFixedSize(BTN_W, height)
        self.setFixedSize(BTN_W * 3, height)
        theme.on_change(lambda *_: self._restyle(), self)
        self._restyle()

    def _mk(self, tip: str, sig) -> QPushButton:
        b = QPushButton()
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        b.setToolTip(tip)
        b.setFlat(True)
        b.setAccessibleName(tip)
        b.clicked.connect(lambda _=False: sig.emit())
        return b

    @property
    def maximized(self) -> bool:
        return self._maximized

    def set_maximized(self, on: bool) -> None:
        self._maximized = bool(on)
        self._restyle()

    def _restyle(self) -> None:
        p = theme.palette()
        self.setStyleSheet(
            "QWidget#WindowControls QPushButton { background: transparent; border: none; border-radius: 0; padding: 0;"
            " margin: 0; }"
            f"QWidget#WindowControls QPushButton:hover {{ background: {p['hover']}; }}"
            f"QWidget#WindowControls QPushButton:pressed {{ background: {p['border']}; }}"
            "QWidget#WindowControls QPushButton[close=\"true\"]:hover { background: #E81123; }"
            "QWidget#WindowControls QPushButton[close=\"true\"]:pressed { background: #C50F1F; }")
        self.max_btn.setToolTip("Restore" if self._maximized else "Maximize")
        self.max_btn.setAccessibleName(self.max_btn.toolTip())
        self.max_icon = "win-restore" if self._maximized else "win-maximize"
        icons.bind(self.min_btn, "minus", "text_muted", 16, active="text")
        icons.bind(self.max_btn, self.max_icon, "text_muted", 16, active="text")
        icons.bind(self.close_btn, "x", "text_muted", 16, active="#FFFFFF")
        for b in (self.min_btn, self.max_btn, self.close_btn):
            b.setIconSize(QSize(16, 16))


# ---- Windows plumbing ---------------------------------------------------------------------------------------------
_WIN = sys.platform == "win32"
_HT = {"left": 10, "right": 11, "top": 12, "topleft": 13, "topright": 14, "bottom": 15, "bottomleft": 16,
       "bottomright": 17}
WM_NCCALCSIZE, WM_NCHITTEST = 0x0083, 0x0084


def _style_and_dwm(hwnd: int) -> None:
    """Restore the styles Qt drops for frameless windows and ask DWM for rounded corners. Never raises."""
    try:
        import ctypes
        u32 = ctypes.windll.user32
        u32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
        u32.GetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int]
        u32.SetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
        u32.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                     ctypes.c_int, ctypes.c_uint]
        gwl_style = -16
        ws = 0x40000 | 0x20000 | 0x10000 | 0x80000    # THICKFRAME | MINIMIZEBOX | MAXIMIZEBOX | SYSMENU
        st = u32.GetWindowLongPtrW(hwnd, gwl_style)
        u32.SetWindowLongPtrW(hwnd, gwl_style, st | ws)
        u32.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x27)   # NOMOVE|NOSIZE|NOZORDER|FRAMECHANGED
        dwm = ctypes.windll.dwmapi
        pref = ctypes.c_int(2)                            # DWMWCP_ROUND (Windows 11; ignored earlier)
        dwm.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), 33, ctypes.byref(pref), 4)

        class _M(ctypes.Structure):
            _fields_ = [("l", ctypes.c_int), ("r", ctypes.c_int), ("t", ctypes.c_int), ("b", ctypes.c_int)]
        # a 1px extended frame is what gives a frameless window its DWM shadow
        dwm.DwmExtendFrameIntoClientArea(ctypes.c_void_p(hwnd), ctypes.byref(_M(0, 0, 1, 0)))
    except Exception:  # noqa: BLE001 - cosmetic; the window still works
        pass


class ChromeMixin:
    """Mix in BEFORE QMainWindow/QWidget. Call ``init_chrome(controls)`` once the window's widgets exist.

    ``controls`` is a WindowControls already placed in the layout (MainWindow's top bar); pass None to get a floating
    one pinned to the top-right corner (lock screen, wizard)."""
    _chrome_controls: WindowControls | None = None
    _chrome_floating = False
    _caption_h = CAPTION_H

    def init_chrome(self, controls: WindowControls | None = None, caption_h: int = CAPTION_H) -> None:
        self._caption_h = caption_h
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        if controls is None:
            controls = WindowControls(height=40, parent=self)
            self._chrome_floating = True
        self._chrome_controls = controls
        controls.minimizeRequested.connect(self.showMinimized)
        controls.maximizeRequested.connect(self.toggle_maximized)
        controls.closeRequested.connect(self.close)
        controls.set_maximized(self.isMaximized())
        self._place_controls()

    @property
    def window_controls(self) -> WindowControls | None:
        return self._chrome_controls

    def toggle_maximized(self) -> None:
        self.showNormal() if self.isMaximized() else self.showMaximized()

    def _place_controls(self) -> None:
        if self._chrome_floating and self._chrome_controls is not None:
            c = self._chrome_controls
            c.move(self.width() - c.width(), 0)
            c.raise_()

    def hit_class(self, x: int, y: int) -> str:
        c = self._chrome_controls
        rect = ()
        if c is not None and self._chrome_floating:
            rect = ((c.x(), c.y(), c.width(), c.height()),)
        return classify_hit(x, y, self.width(), self.height(), maximized=self.isMaximized(),
                            caption_h=self._caption_h, no_drag=rect)

    # ---- events
    def showEvent(self, e) -> None:  # noqa: N802
        super().showEvent(e)
        if _WIN and self._chrome_controls is not None and not getattr(self, "_chrome_native", False):
            self._chrome_native = True
            _style_and_dwm(int(self.winId()))

    def resizeEvent(self, e) -> None:  # noqa: N802
        super().resizeEvent(e)
        self._place_controls()

    def changeEvent(self, e) -> None:  # noqa: N802
        super().changeEvent(e)
        if e.type() == e.Type.WindowStateChange and self._chrome_controls is not None:
            self._chrome_controls.set_maximized(self.isMaximized())

    def mousePressEvent(self, e) -> None:  # noqa: N802
        # only reached for clicks no child widget consumed (empty header space)
        if e.button() == Qt.MouseButton.LeftButton and self._chrome_controls is not None:
            p = e.position().toPoint()
            cls = self.hit_class(p.x(), p.y())
            wh = self.windowHandle()
            if wh is not None:
                if cls == CAPTION:
                    wh.startSystemMove()
                    e.accept()
                    return
                if cls in _HT:                       # non-native fallback for the resize grip
                    edges = Qt.Edge(0)
                    for name, edge in (("left", Qt.Edge.LeftEdge), ("right", Qt.Edge.RightEdge),
                                       ("top", Qt.Edge.TopEdge), ("bottom", Qt.Edge.BottomEdge)):
                        if name in cls:
                            edges |= edge
                    wh.startSystemResize(edges)
                    e.accept()
                    return
        super().mousePressEvent(e)

    def mouseDoubleClickEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.MouseButton.LeftButton and self._chrome_controls is not None:
            p = e.position().toPoint()
            if self.hit_class(p.x(), p.y()) == CAPTION:
                self.toggle_maximized()
                e.accept()
                return
        super().mouseDoubleClickEvent(e)

    def nativeEvent(self, event_type, message):  # noqa: N802
        if _WIN and self._chrome_controls is not None and bytes(event_type) == b"windows_generic_MSG":
            try:
                import ctypes
                from ctypes import wintypes
                msg = wintypes.MSG.from_address(int(message))
                if msg.message == WM_NCCALCSIZE and msg.wParam:
                    if self.isMaximized():           # a maximized window overhangs the monitor by the frame width
                        class _P(ctypes.Structure):
                            _fields_ = [("rgrc", wintypes.RECT * 3), ("ppos", ctypes.c_void_p)]
                        prm = _P.from_address(msg.lParam)
                        u32 = ctypes.windll.user32
                        u32.MonitorFromWindow.restype = ctypes.c_void_p
                        u32.MonitorFromWindow.argtypes = [ctypes.c_void_p, ctypes.c_uint]

                        class _MI(ctypes.Structure):
                            _fields_ = [("cb", ctypes.c_uint32), ("mon", wintypes.RECT), ("work", wintypes.RECT),
                                        ("flags", ctypes.c_uint32)]
                        mi = _MI()
                        mi.cb = ctypes.sizeof(_MI)
                        mon = u32.MonitorFromWindow(msg.hWnd, 2)      # MONITOR_DEFAULTTONEAREST
                        u32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
                        if mon and u32.GetMonitorInfoW(mon, ctypes.byref(mi)):
                            r = prm.rgrc[0]                          # client area = the monitor's work area
                            r.left, r.top, r.right, r.bottom = (mi.work.left, mi.work.top, mi.work.right,
                                                                mi.work.bottom)
                    return True, 0
                if msg.message == WM_NCHITTEST:
                    lp = msg.lParam
                    sx = ctypes.c_short(lp & 0xFFFF).value
                    sy = ctypes.c_short((lp >> 16) & 0xFFFF).value
                    dpr = self.devicePixelRatioF()
                    tl = self.mapToGlobal(self.rect().topLeft())
                    x = int(sx / dpr - tl.x())
                    y = int(sy / dpr - tl.y())
                    cls = classify_hit(x, y, self.width(), self.height(), maximized=self.isMaximized())
                    if cls in _HT:
                        return True, _HT[cls]
            except Exception:  # noqa: BLE001
                pass
        return super().nativeEvent(event_type, message)
