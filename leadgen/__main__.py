import argparse
import os
import sys


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="leadgen")
    ap.add_argument("--import-legacy", metavar="PATH", help="import an old lead-gen SQLite DB (dev only)")
    ap.add_argument("--data-dir", metavar="DIR", help="override the data directory")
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
        return 0
    print("The LeadGen UI is not available yet.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
