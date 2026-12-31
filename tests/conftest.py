import os

import pytest

# Set before any test imports the app, so the scheduler never starts.
os.environ["JOBSCOUT_NO_SCHEDULER"] = "1"


@pytest.fixture(autouse=True)
def _temp_db(tmp_path, monkeypatch):
    """Routes call db.connect() with no path, so point it at a temp file."""
    monkeypatch.setenv("JOBSCOUT_DB", str(tmp_path / "app.db"))
    monkeypatch.setenv("JOBSCOUT_LINKEDIN_DIR", str(tmp_path / "li"))


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """The public sources fetch through _http.get; tests must never reach the network."""
    from jobscout.s01_collect.sources import _http

    def _blocked(*args, **kwargs):
        raise RuntimeError("network disabled in tests")

    monkeypatch.setattr(_http, "get", _blocked)
