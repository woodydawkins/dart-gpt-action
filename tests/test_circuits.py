"""Faults are injected before any request can leave the test process."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import Mock

from fastapi.testclient import TestClient
import pytest
import requests

import api_monitor as mon
from circuit import CircuitOpen
import network_trace
import upstream

URL = "https://www.law.go.kr/another/path?OC=do-not-store"
TERM = "https://WWW.LAW.GO.KR:443/other"
OK = "https://apis.data.go.kr/other"
AUTH = {"Authorization": "Bearer fixture-control"}


def reply(status=200):
    r = requests.Response()
    r.status_code = status
    r._content, r._content_consumed = b"{}", True
    return r


@pytest.fixture()
def rig(monkeypatch):
    runtime = mon.Runtime()
    clock = [100.0]
    runtime.circuits.clock = lambda: clock[0]
    monkeypatch.setattr(mon, "direct", runtime)
    monkeypatch.setattr(mon, "providers", {k: mon.Series("provider", k) for k in mon.PROVIDERS})
    monkeypatch.setattr(upstream, "sleep", lambda _: None)
    monkeypatch.setattr(requests, "get", Mock(side_effect=requests.ConnectTimeout("hidden")))
    return runtime, clock


def fail(n=3):
    for _ in range(n):
        with pytest.raises(requests.ConnectTimeout):
            upstream.get("law", URL)


def test_counts_final_failures_not_attempts_and_groups_by_origin(rig):
    runtime, clock = rig
    fail(2)
    assert requests.get.call_count == 6
    with pytest.raises(requests.ConnectTimeout):
        upstream.get("law_dictionary", TERM)
    with pytest.raises(CircuitOpen) as e:
        upstream.get("law", URL)
    assert e.value.headers["Retry-After"] == "30" and requests.get.call_count == 9
    assert mon.providers["law"].snapshot()["attempts"] == 6
    row = runtime.snapshot()["circuits"]["destinations"][0]
    assert row["providers"] == ["law", "law_dictionary"]
    assert row["blocked"] == row["opened"] == 1
    requests.get.side_effect = [reply(), reply()]
    assert upstream.get("fsc", OK).ok
    assert upstream.get("law", "https://www.law.go.kr:8443/test").ok
    clock[0] += 29.9
    with pytest.raises(CircuitOpen):
        upstream.get("law", URL)
    assert "do-not-store" not in str(runtime.snapshot())


def test_single_half_open_and_no_late_completion(rig):
    runtime, clock = rig
    late = runtime.circuits.admit("law", URL)
    fail()
    runtime.circuits.finish(late, "law", "ok", "late")
    clock[0] += 30
    started, finish = Event(), Event()

    def slow(*args, **kwargs):
        started.set()
        assert finish.wait(5)
        return reply()

    def try_one():
        try:
            return upstream.get("law", URL).status_code
        except CircuitOpen:
            return 503

    requests.get.side_effect = slow
    with ThreadPoolExecutor(max_workers=12) as pool:
        first = pool.submit(try_one)
        assert started.wait(4)
        try:
            assert list(pool.map(lambda _: try_one(), range(24))) == [503]*24
            assert runtime.circuits.snapshot()["destinations"][0]["state"] == "half_open"
            assert requests.get.call_count == 10
        finally:
            finish.set()
        assert first.result() == 200
    assert try_one() == 200
    assert [x["event"] for x in runtime.snapshot()["incidents"]] == ["circuit_down", "circuit_recovered"]


def test_failure_window_and_intervening_success(rig):
    runtime, clock = rig
    fail(2)
    clock[0] += 60.01
    fail(2)
    requests.get.side_effect = [reply()]
    assert upstream.get("law", URL).ok
    requests.get.side_effect = requests.ConnectTimeout()
    fail(2)
    assert runtime.circuits.snapshot()["destinations"][0]["state"] == "closed"


@pytest.mark.parametrize("failure", [requests.ReadTimeout(), requests.exceptions.SSLError(),
                                     requests.exceptions.ProxyError(), 403, 429, 503])
def test_non_connection_outages_do_not_open_circuit(rig, failure):
    runtime, _ = rig
    for _ in range(4):
        if isinstance(failure, int):
            requests.get.side_effect = lambda *a, **k: reply(failure)
            assert upstream.get("law", URL).status_code == failure
        else:
            requests.get.side_effect = failure
            with pytest.raises(type(failure)):
                upstream.get("law", URL)
    assert runtime.circuits.snapshot()["destinations"][0]["opened"] == 0
    requests.get.side_effect = [reply()]
    upstream.get("law", URL)
    assert [x["event"] for x in runtime.snapshot()["incidents"]] == ["provider_down", "provider_recovered"]


def test_failed_trial_never_retries_and_can_reopen(rig):
    runtime, clock = rig
    fail()
    clock[0] += 30
    fail(1)
    assert requests.get.call_count == 10
    with pytest.raises(CircuitOpen):
        upstream.get("law", URL)
    assert len(runtime.snapshot()["incidents"]) == 1
    clock[0] += 31
    requests.get.side_effect = RuntimeError("unexpected exception")
    with pytest.raises(RuntimeError):
        upstream.get("law", URL)
    assert runtime.circuits.snapshot()["destinations"][0]["state"] == "open"
    clock[0] += 31
    requests.get.side_effect = [reply()]
    assert upstream.get("law", URL).ok
    assert len(runtime.snapshot()["incidents"]) == 2


def test_sensitive_post_never_replayed_or_scheduled(rig, monkeypatch):
    runtime, clock = rig
    post = Mock(side_effect=requests.ConnectTimeout())
    monkeypatch.setattr(requests, "post", post)
    for _ in range(3):
        with pytest.raises(requests.ConnectTimeout):
            upstream.post_business(URL, json={"private": "no-recording"})
    with pytest.raises(CircuitOpen):
        upstream.post_business(URL)
    assert post.call_count == 3
    clock[0] += 31
    post.side_effect = [reply()]
    upstream.post_business(URL)
    assert post.call_count == 4 and not post.call_args.kwargs["allow_redirects"]
    assert "no-recording" not in str(runtime.snapshot())


def test_real_mcp_503_and_monitor_auth(local_server, rig, monkeypatch):
    main = local_server
    monkeypatch.setattr(main, "LAW_OC", "private-sample")
    monkeypatch.setenv("KCPA_MONITOR_TOKEN", "fixture-control")
    with TestClient(main.app, base_url="http://localhost") as client:
        for _ in range(3):
            assert client.get("/law/search", params={"query": "secret-query"}).status_code == 502
        result = client.get("/law/search", params={"query": "secret-query"})
        assert result.status_code == 503 and int(result.headers["retry-after"]) > 0
        assert "미확인" in result.text
        for name, args in [("getTaxTermDetail", {"term_id": "5582386"}),
                           ("searchTaxLawHistory", {"law_name": "법인세법"})]:
            rpc = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                   "params": {"name": name, "arguments": args}}
            r = client.post("/mcp", headers={"Accept": "application/json, text/event-stream"},
                            json=rpc).json()["result"]
            assert r["isError"] and "503" in r["content"][0]["text"]
        assert client.get("/health/upstreams").status_code == 401
        resp = client.get("/health/upstreams", headers=AUTH)
        assert not any(t in resp.text for t in ("fixture-control", "secret-query", "private-sample", "hidden"))
        state = resp.json()
        assert state["lookups"]["searchLaw"]["blocked"] == 1
        assert state["providers"]["law"]["attempts"] == 9 == requests.get.call_count
        assert state["network"]["circuits"]["destinations"][0]["blocked"] == 3
        assert client.get("/").json()["status"] == "ok"


def test_breaker_can_be_disabled(rig):
    runtime, _ = rig
    runtime.breaker = False
    fail(4)
    assert requests.get.call_count == 12 and runtime.circuits.snapshot()["destinations"] == []


@pytest.mark.parametrize("phase", ["body", "first_byte", "headers", "tls"])
def test_no_connection_failure_if_already_connected(rig, phase, monkeypatch):
    runtime, _ = rig

    def fail_late(method, url, data, **kwargs):
        data["phase"] = phase
        raise requests.ConnectionError()

    monkeypatch.setattr(network_trace, "send", fail_late)
    for _ in range(3):
        with pytest.raises(requests.ConnectionError):
            upstream.get("law", URL)
    assert runtime.circuits.snapshot()["destinations"][0]["state"] == "closed"


def test_krx_block_is_not_zero_prices(local_server, rig, monkeypatch):
    server = local_server
    monkeypatch.setattr(server, "KRX_API_KEY", "fake")
    monkeypatch.setattr(server, "KRX_KOSPI_DAILY_PRICE_API_URL", "https://krx.invalid/api")
    with TestClient(server.app) as client:
        r = client.get("/krx/daily-price", params={"stock_code": "005930", "market": "KOSPI",
                       "start_date": "20250310", "end_date": "20250315"})
        assert r.status_code == 503 and "prices" not in r.json() and "미확인" in r.text
        assert requests.get.call_count == 5  # Two retries shared across all days.


def test_simultaneous_dart_misses_share_one_download(monkeypatch, local_server):
    from test_network_checks import tiny_archive

    server = local_server
    monkeypatch.setattr(server, "DART_API_KEY", "fake")
    started, release = Event(), Event()
    response = reply()
    response._content = tiny_archive()

    def delayed(*args, **kwargs):
        started.set()
        assert release.wait(5)
        return response

    get = Mock(side_effect=delayed)
    monkeypatch.setattr(requests, "get", get)
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(server.load_corp_codes) for i in range(8)]
        try:
            assert started.wait(5)
        finally:
            release.set()
        assert all(f.result()[0]["stock_code"] == "005930" for f in futures)
    assert get.call_count == 1
