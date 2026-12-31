import os

import pytest

# Set before any test imports the app, so the scheduler never starts.
os.environ["JOBSCOUT_NO_SCHEDULER"] = "1"


@pytest.fixture(autouse=True)
def _temp_db(tmp_path, monkeypatch):
    """Routes call db.connect() with no path, so point it at a temp file."""
    monkeypatch.setenv("JOBSCOUT_DB", str(tmp_path / "app.db"))
    monkeypatch.setenv("JOBSCOUT_LINKEDIN_DIR", str(tmp_path / "li"))
