"""PyInstaller entry point (kept outside the leadgen package)."""
from leadgen.__main__ import main

if __name__ == "__main__":
    raise SystemExit(main())
