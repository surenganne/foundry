"""SSE streams must opt out of response compression: a gzip layer in front of the API (the UI's Next server
proxies /api/*) buffers the stream and the daemon's watchdog then drops it as silent."""

import os

import httpx
import pytest

BASE = os.environ.get("E2E_BASE_URL", "http://localhost:18637")


@pytest.mark.parametrize("path", ["/api/events/notifications", "/api/events"])
def test_event_streams_are_not_transformable(path):
    key = os.environ.get("E2E_API_KEY")
    if not key:
        pytest.skip("run via e2e/run.sh")
    with httpx.stream("GET", BASE + path, headers={"Authorization": f"Bearer {key}"}, timeout=10) as r:
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        assert "no-transform" in r.headers["cache-control"]
