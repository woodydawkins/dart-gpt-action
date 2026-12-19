"""Loopback-only HTTP exercise. The SDK dispatch, HTTP parsing and backoff are real."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
from threading import Thread
from time import monotonic

from fastapi.testclient import TestClient

import api_monitor as mon

PATH = "/health/upstreams"
AUTH = {"Authorization": "Bearer local-token"}


@contextmanager
def provider(codes):
    events = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            code = codes[len(events)] if len(events) < len(codes) else 500
            events.append((code, monotonic()))
            body = json.dumps({"LawSearch": {"law": {"법령ID": "001706", "법령명한글": "민법"}}}).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            if code == 429:
                self.send_header("Retry-After", "1")
            self.end_headers()
            self.wfile.write(body)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/test", events
        finally:
            server.shutdown()
            worker.join()


def exercise(monkeypatch, main):
    monkeypatch.setattr(mon, "providers", {p: mon.Series("provider", p) for p in mon.PROVIDERS})
    monkeypatch.setenv("KCPA_MONITOR_TOKEN", "local-token")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    monkeypatch.setattr(main, "LAW_OC", "fixture-oc")
    cases = [[503, 200], [200], [429, 200], [502]*3, [502]*3, [502]*3, [200]]
    states = ["degraded", "healthy", "degraded", "degraded", "degraded", "down", "healthy"]
    checks = []
    with provider(sum(cases, [])) as (url, events), TestClient(main.app, base_url="http://localhost") as client:
        monkeypatch.setattr(main, "LAW_SEARCH_URL", url)
        def stats():
            response = client.get(PATH, headers=AUTH)
            assert "fixture-oc" not in response.text and "local-token" not in response.text
            assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
            return response.json()
        initial = stats()
        assert len(initial["lookups"]) == 52 and initial["provider_counts"] == {"unknown": 10}
        assert not events
        for i, (expected, state) in enumerate(zip(cases, states)):
            prior = len(events)
            rpc = {"jsonrpc": "2.0", "id": i, "method": "tools/call",
                   "params": {"name": "searchLaw", "arguments": {"query": "민법"}}}
            result = client.post("/mcp", headers={"Accept": "application/json, text/event-stream"},
                                 json=rpc).json()["result"]
            assert result["isError"] == (expected[-1] != 200)
            if not result["isError"]:
                assert result["structuredContent"]["best_law"]["law_id"] == "001706"
            snapshot = stats()
            source = snapshot["providers"]["law"]
            lookup = snapshot["lookups"]["searchLaw"]
            assert source["status"] == state == lookup["status"]
            assert source["requests"] == i + 1
            assert lookup["requests"] - initial["lookups"]["searchLaw"]["requests"] == i + 1
            assert [status for status, _ in events[prior:]] == expected
            gaps = [round((b[1] - a[1]) * 1000) for a, b in zip(events[prior:], events[prior+1:])]
            if expected[0] == 429:
                assert gaps[0] >= 990
            checks.append(dict(statuses=expected, elapsed_ms=source["last_ms"], gaps_ms=gaps,
                               state=state, consecutive_failures=source["consecutive_failures"]))
        assert source["attempts"] == len(events) == 15
        assert source["recovered"] == 2 and source["failures"] == 3 and source["retries"] == 8
        assert source["successes"] == 4 and source["last_failure"] == "http_502"
        return checks, source


def test_http_recovery_and_alerts(monkeypatch, caplog, local_server):
    with caplog.at_level(logging.INFO, logger="kcpa.http"):
        exercise(monkeypatch, local_server)
    logs = "\n".join(r.message for r in caplog.records if r.name == "kcpa.http")
    assert "state=down" in logs and "state=healthy" in logs
    assert not any(x in logs for x in ("127.0.0.1", "OC=", "민법", "fixture-oc", "local-token"))


def test_monitor_default_off_and_auth(monkeypatch, local_server):
    main = local_server
    with TestClient(main.app) as client:
        monkeypatch.delenv("KCPA_MONITOR_TOKEN", raising=False)
        assert client.get(PATH, headers=AUTH).status_code == 404
        monkeypatch.setenv("KCPA_MONITOR_TOKEN", "local-token")
        assert client.get(PATH).status_code == 401
        assert client.get(PATH, headers={"Authorization":"Bearer wrong"}).status_code == 401
        assert client.get(PATH, params={"token": "local-token"}).status_code == 401
        r = client.get(PATH, headers=AUTH)
        assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
        assert PATH not in main.app.openapi()["paths"]
        assert client.get("/").json()["status"] == "ok"
