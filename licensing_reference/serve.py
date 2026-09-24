from .app import create_app
from .config import Settings


def make_app():
    return create_app(Settings.from_dir())
