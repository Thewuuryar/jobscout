"""Manual commands: `python -m jobscout.app.cli smoke|linkedin-capture TARGET [--name NAME]|import-applied <csv>|label <id> <label>|eval|collect --source <name>|score [--all]|seed-skills|import-profile <path>...`."""
import argparse
import csv
import json
import logging
import os
import re
import sys
import time
from pathlib import Path

import openai
import yaml

from jobscout._shared import db
from jobscout._shared import settings as settings_mod
from jobscout.s01_collect import closed
from jobscout.s02_score import score
from jobscout._shared.settings import DEFAULTS, SOURCE_NAMES, Settings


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


def _saved_settings():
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
    return Settings.model_validate(yaml.safe_load(text)).model_copy(deep=True)


def _smoke_settings():
    settings = _saved_settings()
    title = next(iter(settings.titles))
    settings.titles = {title: []}
    settings.places = settings.places[:1]
    for o in settings.sources.overrides.values():
        if o.titles:
            o.titles = {next(iter(o.titles)): []}
        if o.places:
            o.places = o.places[:1]
    settings.sources.results_per_search = 3
    settings.sources.neogov.agencies = settings.sources.neogov.agencies[:1]
    settings.sources.neogov.min_hours = 0  # smoke writes nothing
    return settings


def _sources(settings):
    from jobscout.app import runner

    return runner.source_list(settings)


def _smoke_account(conn, settings, account, sleep, browser):
    """Log in one account; the main account also reads the preferences list.

    Returns (status text, card count)."""
    from jobscout.s01_collect.sources import linkedin

    if not all(linkedin._creds(account)):
        return "not configured", 0
    if not linkedin.can_act(conn, account, settings):
        state = linkedin.get_state(conn, account)
        text = "paused" if linkedin.is_paused(state) else "daily cap reached"
        return _status(text, state["last_error"]), 0

    told = False

    def wait(seconds):
        nonlocal told
        if not told:
            told = True
            print(f"{account}: open /linkedin and enter the PIN (10 minutes)", flush=True)
        sleep(seconds)

    cards = 0
    try:
        with browser(account) as context:
            page = context.new_page()
            if linkedin.ensure_login(page, account, conn, sleep=wait) and account == "main":
                url = None
                if linkedin._load(page, linkedin.JOBS_URL, conn, sleep, count=True):
                    url = linkedin.find_list_links(page.content()).get("preferences")
                if url and linkedin._load(page, url, conn, sleep, count=True,
                                          ready=linkedin.RESULTS_READY):
                    cards = len(linkedin.parse_results(page.content()))
                if not cards:
                    linkedin._save_page(page, "main", "no-cards")
    except Exception as e:
        return f"error ({e})", 0
    state = linkedin.get_state(conn, account)
    return _status(state["state"], state["last_error"]), cards


def _status(state, last_error):
    return f"{state} ({last_error})" if last_error else state


def smoke_linkedin(sleep=None, browser=None):
    """Log in both accounts and read the preferences list. Writes only the account state."""
    from jobscout.s01_collect.sources import linkedin

    sleep = sleep or time.sleep
    browser = browser or linkedin._browser
    settings = _saved_settings()
    conn = db.connect()
    try:
        results = {}
        cards = 0
        for account in linkedin.ACCOUNTS:
            results[account], n = _smoke_account(conn, settings, account, sleep, browser)
            cards += n
    finally:
        conn.close()
    print(f"preferences cards: {cards}")
    for account, text in results.items():
        print(f"{account}: {text}")
    configured = [t for t in results.values() if t != "not configured"]
    return 0 if configured and all(t == "ok" for t in configured) and cards > 0 else 1


CAPTURE_MARKERS = (
    "/jobs/view/",
    "currentJobId=",
    "jobPosting:",
    "data-occludable-job-id",
    "data-job-id",
    "Top applicant",
    "PREFERENCES_LANDING",
    "QUALIFICATION_LANDING",
)


def capture_linkedin(target, name=None, sleep=None, browser=None):
    """Save one LinkedIn page as the main account and print counts of job markers."""
    from jobscout.s01_collect.sources import linkedin

    sleep = sleep or time.sleep
    browser = browser or linkedin._browser
    settings = _saved_settings()
    if target == "jobs":
        url, default = "https://www.linkedin.com/jobs/", "jobs"
    elif target == "own-search":
        url, default = linkedin.search_url(settings), "own-search"
        if not url:
            print("error: own-search needs at least one title in the settings")
            return 2
    elif target.startswith("https://www.linkedin.com/"):
        url, default = target, "page"
    else:
        print("error: TARGET is jobs, own-search or a URL starting with https://www.linkedin.com/")
        return 2
    name = name or default
    if not re.fullmatch(r"[a-z0-9-]+", name):
        print("error: NAME may only have a-z, 0-9 and -")
        return 2

    conn = db.connect()
    try:
        if not all(linkedin._creds("main")):
            print("main: not configured")
            return 1
        if not linkedin.can_act(conn, "main", settings):
            state = linkedin.get_state(conn, "main")
            text = "paused" if linkedin.is_paused(state) else "daily cap reached"
            print(f"main: {_status(text, state['last_error'])}")
            return 1

        told = False

        def wait(seconds):
            nonlocal told
            if not told:
                told = True
                print("main: open /linkedin and enter the PIN (10 minutes)", flush=True)
            sleep(seconds)

        try:
            with browser("main") as context:
                page = context.new_page()
                if linkedin.ensure_login(page, "main", conn, sleep=wait) and linkedin._load(
                    page, url, conn, sleep, count=True, after=(15, 15)
                ):
                    path = linkedin._save_page(page, "main", f"capture-{name}")
                    html = page.content()
                    print(f"saved: {path}")
                    print(f"url: {page.url}")
                    print(f"page: {linkedin.detect_block(html, page.url)}")
                    print(f"bytes: {len(html)}")
                    for marker in CAPTURE_MARKERS:
                        print(f"{marker}: {html.count(marker)}")
                    return 0
        except Exception as e:
            print(f"main: error ({e})")
            return 1
        state = linkedin.get_state(conn, "main")
        print(f"main: {_status(state['state'], state['last_error'])}")
        return 1
    finally:
        conn.close()


def smoke(args):
    if args.linkedin:
        return smoke_linkedin()
    settings = _smoke_settings()
    handler = _ErrorCollector()
    root = logging.getLogger()
    root.addHandler(handler)
    try:
        for name, fn in _sources(settings):
            handler.errors.clear()
            count = 0
            try:
                count = len(fn(settings.for_source(name)))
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


def _labeled_dir():
    return Path(os.environ.get("JOBSCOUT_LABELED", "/data/labeled"))


def label(args):
    conn = db.connect()
    try:
        row = conn.execute("SELECT * FROM jobs WHERE id=?", (args.job_id,)).fetchone()
    finally:
        conn.close()
    if row is None:
        print(f"error: no job with id {args.job_id}", file=sys.stderr)
        return 1
    folder = _labeled_dir()
    folder.mkdir(parents=True, exist_ok=True)
    data = dict(row)
    data["label"] = args.label
    (folder / f"{args.job_id}.json").write_text(json.dumps(data, indent=2))
    print(f"labeled job {args.job_id} as {args.label}")
    return 0


def _loads(value):
    return json.loads(value) if isinstance(value, str) else value


def evaluate(args):
    folder = _labeled_dir()
    files = sorted(folder.glob("*.json")) if folder.is_dir() else []
    if not files:
        print("0 labeled jobs")
        return 0
    settings = _saved_settings()
    names = ["match", "reach", "skip"]
    matrix = {n: dict.fromkeys(names + ["other"], 0) for n in names}
    for f in files:
        data = json.loads(f.read_text())
        grp, _ = score.group(
            _loads(data.get("score_json")), _loads(data.get("decision_json")), settings
        )
        matrix[data["label"]][grp if grp in names else "other"] += 1
    print(f"{'label':<8}{'match':>7}{'reach':>7}{'skip':>7}{'other':>7}")
    for n in names:
        print(f"{n:<8}" + "".join(f"{matrix[n][c]:>7}" for c in names + ["other"]))
    correct = sum(matrix[n][n] for n in names)
    print(f"accuracy: {correct}/{len(files)} = {100 * correct / len(files):.0f}%")
    return 0


def _model_error(e):
    print(
        f"error: model call failed: {e}. Check that the LiteLLM key in LITELLM_API_KEY "
        "may use the model in settings models.seed.",
        file=sys.stderr,
    )
    return 1


def _ai_enabled(conn):
    """True when AI is on. When off, close conn and print the error.

    Reads the stored settings without writing; no stored settings means the default (on)."""
    row = conn.execute("SELECT value FROM kv WHERE key='settings_yaml'").fetchone()
    if row is None or Settings.model_validate(yaml.safe_load(row["value"])).ai_enabled:
        return True
    conn.close()
    print(
        "error: AI is off (ai_enabled: false in settings). Turn it on in the web nav first.",
        file=sys.stderr,
    )
    return False


def seed_skills(args):
    from jobscout.s03_tailor import tailor

    conn = db.connect()
    if not _ai_enabled(conn):
        return 1
    try:
        text, errors = tailor.seed_skills(conn, args.jobs)
    except openai.APIError as e:
        return _model_error(e)
    finally:
        conn.close()
    print(text)
    for err in errors:
        print(f"error: {err}", file=sys.stderr)
    return 1 if errors else 0


def _read_source(path):
    if path.suffix.lower() == ".pdf":
        logging.getLogger("pdfminer").setLevel(logging.ERROR)
        import pdfplumber

        with pdfplumber.open(path) as pdf:
            return "\n".join(page.extract_text() or "" for page in pdf.pages)
    return path.read_text(encoding="utf-8")


def import_profile(args):
    from jobscout.s03_tailor import tailor

    paths = [Path(p) for p in args.paths]
    missing = [p for p in paths if not p.is_file()]
    for p in missing:
        print(f"error: no such file: {p}", file=sys.stderr)
    if missing:
        return 1
    files = {p.name: _read_source(p) for p in paths}
    conn = db.connect()
    if not _ai_enabled(conn):
        return 1
    try:
        text, errors = tailor.import_profile(conn, files)
    except openai.APIError as e:
        return _model_error(e)
    finally:
        conn.close()
    print(text)
    for err in errors:
        print(f"error: {err}", file=sys.stderr)
    return 1 if errors else 0


def _run_runner(argv):
    """Run one runner mode in this process and print the run's status and summary."""
    from jobscout.app import runner

    conn = db.connect()
    try:
        settings = settings_mod.load_settings(conn)
        if runner.active_run(conn, settings.schedule.run_timeout_min):
            print("a run is already in progress")
            return 1
    finally:
        conn.close()
    runner.main(argv)
    conn = db.connect()
    try:
        row = conn.execute(
            "SELECT status, summary_json FROM runs ORDER BY id DESC LIMIT 1"
        ).fetchone()
    finally:
        conn.close()
    print(f"{row['status']}: {row['summary_json']}")
    return 0 if row["status"] == "ok" else 1


def collect_cmd(args):
    return _run_runner(["--source", args.source])


def score_cmd(args):
    return _run_runner(["--score", "all" if args.all else "unscored"])


def close_cmd(args):
    if not args.dry_run:
        return _run_runner(["--close"])
    conn = db.connect()
    try:
        settings = settings_mod.load_settings(conn)
        result = closed.sweep(conn, settings, dry_run=True)
    finally:
        conn.close()
    for job_id, reason in result["details"]:
        print(f"{job_id} {reason}")
    if "skipped" in result:
        print(f"skipped: {result['skipped']}")
    print(
        f"checked {result['checked']}, would close {result['closed']}, unknown {result['unknown']}"
    )
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="jobscout.app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("smoke", help="run each enabled source once, write nothing")
    p.add_argument(
        "--linkedin",
        action="store_true",
        help="run only the LinkedIn check instead of the other sources: log in both accounts "
        "(PIN on the web page /linkedin) and read the preferences list",
    )
    p.set_defaults(func=smoke)
    p = sub.add_parser(
        "linkedin-capture",
        help="save one LinkedIn page as the main account: TARGET is jobs, own-search or a "
        "https://www.linkedin.com/ URL; writes /linkedin/main-capture-NAME.html and counts as "
        "one page",
    )
    p.add_argument("target")
    p.add_argument("--name")
    p.set_defaults(func=lambda args: capture_linkedin(args.target, args.name))
    p = sub.add_parser("import-applied", help="add the url column of a CSV to applied")
    p.add_argument("csv")
    p.set_defaults(func=import_applied)
    p = sub.add_parser("label", help="save a job and your label to the labeled folder")
    p.add_argument("job_id", type=int)
    p.add_argument("label", choices=["match", "reach", "skip"])
    p.set_defaults(func=label)
    sub.add_parser("eval", help="compare the groups to your labels").set_defaults(func=evaluate)
    p = sub.add_parser("seed-skills", help="ask the seed model for a skills: YAML, save nothing")
    p.add_argument("--jobs", type=int, default=50)
    p.set_defaults(func=seed_skills)
    p = sub.add_parser(
        "import-profile", help="ask the seed model for a profile YAML from files, save nothing"
    )
    p.add_argument("paths", nargs="+", metavar="path")
    p.set_defaults(func=import_profile)
    p = sub.add_parser("collect", help="collect, filter and save one source now (no scoring)")
    p.add_argument("--source", required=True, choices=SOURCE_NAMES)
    p.set_defaults(func=collect_cmd)
    p = sub.add_parser(
        "score",
        help="score unscored jobs now; --all rescores every job except applied and rejected",
    )
    p.add_argument("--all", action="store_true")
    p.set_defaults(func=score_cmd)
    p = sub.add_parser(
        "close", help="mark closed jobs now; --dry-run prints what would close and writes nothing"
    )
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=close_cmd)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
