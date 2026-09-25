"""Dev-only: Settings > License screenshots (fake backend, offscreen).  python -m leadgen.ui.screenshots_license docs/screens"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from . import theme
from .pages.activation import ActionResult, LicenseInfo
from .screenshots import grab, pump

INFO = LicenseInfo(valid=True, plan="year", summary="Year license, 300 days left", status_text="Active",
                   activated_at=1.75e9, expires_at=1.78e9, last_check=1.76e9, transfers_left=1)


class Fake:
    def __init__(self, info):
        self.i = info

    def info(self):
        return self.i


def run(out_dir: str) -> list[Path]:
    from ..db.repo import Repo
    from .app import create_app
    from .context import AppContext
    from .pages.settings_license import LicenseSection, dereg_body, SIGN_OUT_BODY, SIGN_OUT_TITLE, DEREG_TITLE
    from .widgets import ConfirmDialog
    import os
    out = Path(out_dir)
    os.environ["LEADGEN_DATA_DIR"] = tempfile.mkdtemp()
    app = create_app([])
    shots = []
    for mode in ("dark", "light"):
        theme.manager().set_mode(mode)
        ctx = AppContext(Repo())
        cases = {
            "normal": INFO,
            "custom": LicenseInfo(valid=True, plan="custom", summary="Custom license, 5 hours left",
                                  status_text="Active", activated_at=1.75e9, expires_at=1.7601e9, last_check=1.76e9,
                                  transfers_left=1),
            "transfers0": LicenseInfo(valid=True, plan="week", summary="Week license, 4 days left",
                                      status_text="Active", activated_at=1.75e9, expires_at=1.7601e9,
                                      last_check=1.76e9, transfers_left=0),
        }
        for name, info in cases.items():
            ctx.license_backend = Fake(info)
            from PySide6.QtWidgets import QVBoxLayout, QWidget
            host = QWidget()
            host.setObjectName("AppRoot")
            host.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
            hl = QVBoxLayout(host)
            hl.setContentsMargins(24, 20, 24, 20)
            w = LicenseSection(ctx)
            hl.addWidget(w)
            hl.addStretch(1)
            host.resize(800, 720)
            host.show()
            pump(150)
            shots.append(grab(host, out / f"{mode}-settings-license-{name}.png"))
            if name == "normal":
                w._show_error("Couldn't reach the license server. Check your internet connection and try again. "
                              "Nothing was changed.", "warning")
                pump(100)
                shots.append(grab(host, out / f"{mode}-settings-license-error.png"))
                w.notice.hide()
                for tag, (t, b, c, d) in {"confirm-signout": (SIGN_OUT_TITLE, SIGN_OUT_BODY, "Sign out", False),
                                          "confirm-deregister": (DEREG_TITLE, dereg_body(1), "Deregister", True)}.items():
                    dlg = ConfirmDialog(w, t, b, c, danger=d, icon="alert" if d else "info")
                    dlg.show()
                    pump(150)
                    shots.append(grab(dlg, out / f"{mode}-settings-license-{tag}.png"))
                    dlg.close()
            host.close()
        ctx.wait_all(1000)
    ctx_dev = AppContext(Repo())
    ctx_dev.license_backend = None
    w = LicenseSection(ctx_dev)
    w.resize(760, 300)
    w.show()
    pump(100)
    shots.append(grab(w, out / f"{mode}-settings-license-dev.png"))
    return shots


if __name__ == "__main__":
    for p in run(sys.argv[1] if len(sys.argv) > 1 else "docs/screens"):
        print(p)
