import argparse
import os
import sys


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="leadgen")
    ap.add_argument("--import-legacy", metavar="PATH", help="import an old lead-gen SQLite DB (dev only)")
    ap.add_argument("--data-dir", metavar="DIR", help="override the data directory")
    ap.add_argument("--screenshot-dir", metavar="DIR",
                    help="dev: render every page offscreen to PNGs (both themes, populated + empty) and exit")
    ap.add_argument("--minimized", action="store_true", help="start hidden in the tray (used by Start with Windows)")
    args = ap.parse_args(argv)
    if args.data_dir:
        os.environ["LEADGEN_DATA_DIR"] = args.data_dir

    from . import paths
    from .db.repo import Repo
    from .services.importer import import_legacy_db

    if args.import_legacy:
        repo = Repo()
        cc = repo.get_setting("default_country_code", "91") or "91"
        counts = import_legacy_db(args.import_legacy, repo, cc)
        print(f"Imported into {paths.db_path()}: {counts}")
        if not args.screenshot_dir:
            return 0
        repo.close()

    if args.screenshot_dir:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from .ui import screenshots

        shots = screenshots.run(args.screenshot_dir)
        print(f"Wrote {len(shots)} screenshots to {args.screenshot_dir}")
        return 0

    from .ui.app import run

    return run(sys.argv[:1])


if __name__ == "__main__":
    raise SystemExit(main())
