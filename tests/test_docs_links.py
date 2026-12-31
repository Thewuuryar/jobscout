import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


# docs/plans/ is skipped: finished plans 02-10 link to absolute host paths that don't exist in a container or CI.
def test_doc_links_resolve():
    r = subprocess.run(
        [sys.executable, "-I", str(ROOT / "_tools" / "links.py"), str(ROOT), "--skip", "plans"],
        capture_output=True, text=True,
    )
    assert r.returncode == 0, r.stdout + r.stderr
