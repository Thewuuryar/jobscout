"""The one HTTP GET the public sources use: honest User-Agent, 60 s timeout."""
import httpx

USER_AGENT = "jobscout/1.0 (single-user personal job alerts)"


def get(url, params=None, headers=None, timeout=60):
    h = {"User-Agent": USER_AGENT, **(headers or {})}
    resp = httpx.get(url, params=params, headers=h, timeout=timeout, follow_redirects=True)
    resp.raise_for_status()
    return resp
