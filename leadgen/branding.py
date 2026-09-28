"""The one place the product name lives. The UI reads APP_NAME everywhere it says the product name."""
APP_NAME = "LeadOutreach"
SUPPORT_EMAIL = ""          # optional; when set the activation page shows it after "Contact support"
PLANS_URL = ""              # optional web page that lists the plans; "See plans" opens it (else it points to support)


from pathlib import Path as _Path

BRAND_DIR = _Path(__file__).resolve().parent / "resources" / "brand"


def brand_file(name: str) -> str:
    """Absolute path of a file in leadgen/resources/brand (icon.png, app.ico, logo-for-dark-ui.png, ...)."""
    return str(BRAND_DIR / name)
