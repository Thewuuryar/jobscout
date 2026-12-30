"""Manual commands: `python -m jobscout.cli smoke|import-applied <csv>`."""
import argparse
import csv
import logging
import os
import sys

import yaml

from jobscout import db
from jobscout.settings import DEFAULTS, Settings


class _ErrorCollector(logging.Handler):
    """Collects ERROR records; the sources log and swallow their per-call errors."""

    def __init__(self):
        super().__init__(level=logging.ERROR)
        self.errors = []

    def emit(self, record):
        msg = record.getMessage()
        if record.exc_info and record.exc_info[1] is not None:
            msg += f" ({record.exc_info[1]})"
        self.errors.append(msg)


def _smoke_settings():
    """Saved settings if present, else the defaults. Never writes to the database."""
    text = None
    try:
        conn = db.connect()
        try:
            row = conn.execute("SELECT value FROM kv WHERE key='settings_yaml'").fetchone()
        finally:
            conn.close()
        if row is not None:
            text = row["value"]
    except Exception:
        pass
    if text is None:
        text = (DEFAULTS / "settings.yaml").read_text()
    settings = Settings.model_validate(yaml.safe_load(text)).model_copy(deep=True)
    title = next(iter(settings.titles))
    settings.titles = {title: []}
    settings.places = settings.places[:1]
    settings.sources.results_per_search = 3
    return settings


def _sources(settings):
    from jobscout.sources import jobspy_src, usajobs

    sources = [("jobspy", jobspy_src.collect)]
    if settings.sources.usajobs and os.environ.get("USAJOBS_API_KEY"):
        sources.append(("usajobs", usajobs.collect))
    return sources


def smoke(args):
    settings = _smoke_settings()
    handler = _ErrorCollector()
    root = logging.getLogger()
    root.addHandler(handler)
    try:
        for name, fn in _sources(settings):
            handler.errors.clear()
            count = 0
            try:
                count = len(fn(settings))
            except Exception as e:
                handler.errors.append(str(e))
            print(f"{name}: {count} jobs, {len(handler.errors)} errors")
            for err in handler.errors:
                print(f"  error: {err}")
    finally:
        root.removeHandler(handler)
    return 0


def import_applied(args):
    with open(args.csv, newline="", encoding="utf-8-sig") as f:
        urls = [(row.get("url") or "").strip() for row in csv.DictReader(f)]
    conn = db.connect()
    try:
        before = conn.total_changes
        conn.executemany(
            "INSERT OR IGNORE INTO applied (url) VALUES (?)", [(u,) for u in urls if u]
        )
        conn.commit()
        added = conn.total_changes - before
    finally:
        conn.close()
    print(f"added {added} applied urls")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="jobscout.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("smoke", help="run each enabled source once, write nothing").set_defaults(
        func=smoke
    )
    p = sub.add_parser("import-applied", help="add the url column of a CSV to applied")
    p.add_argument("csv")
    p.set_defaults(func=import_applied)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
