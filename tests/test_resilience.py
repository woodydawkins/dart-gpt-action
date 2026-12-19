"""Offline provider fault injection. This file never needs credentials."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from unittest.mock import Mock

import pytest
import requests
from fastapi import HTTPException
from fastapi.testclient import TestClient

import api_monitor as mon
import main
import upstream


URL = "https://provider.invalid/not-recorded?OC=secret-sample"


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    sources = {p: mon.Series("provider", p) for p in mon.PROVIDERS}
    monkeypatch.setattr(mon, "providers", sources)
    monkeypatch.setattr(upstream, "sleep", Mock())
    monkeypatch.setattr(requests, "get", Mock(side_effect=AssertionError("unexpected GET")))
    monkeypatch.setattr(requests, "post", Mock(side_effect=AssertionError("unexpected POST")))
    monkeypatch.setattr(main, "LAW_OC", "secret-oc")
    monkeypatch.setattr(main, "FSC_FIN_SERVICE_KEY", "secret-fsc")
    monkeypatch.setattr(main, "NTS_SERVICE_KEY", "secret-nts")
    monkeypatch.setenv("KCPA_MONITOR_TOKEN", "test-monitor")
    assert mon.window.get() is None
    yield
    assert mon.window.get() is None


def reply(status=200, body=b"{}", retry_after=None):
    r = requests.Response()
    r.status_code = status
    r.url = URL
    r._content, r._content_consumed = body, True
    if retry_after is not None:
        r.headers["Retry-After"] = retry_after
    return r


def simulate(*responses):
    requests.get.side_effect = responses


def law():
    return mon.providers["law"].snapshot()


@pytest.mark.parametrize("failure", [
    requests.ConnectTimeout(), requests.ReadTimeout(), requests.Timeout(),
    requests.ConnectionError(), *[reply(s) for s in (408, 429, 500, 502, 503, 504)]])
def test_transient_then_success(failure):
    success = reply()
    simulate(failure, success)
    assert upstream.get("law", URL, params={"key": "same"}) is success
    assert [x.kwargs["params"] for x in requests.get.call_args_list] == [{"key": "same"}]*2
    assert law()["attempts"] == 2 and law()["recovered"] == 1
    assert law()["status"] == "degraded" and law()["failures"] == 0
    assert 0.125 <= upstream.sleep.call_args.args[0] <= 0.25


@pytest.mark.parametrize("code", [200, 204, 301, 400, 401, 403, 404, 409, 422, 501])
def test_stops_on_non_transient_status(code):
    result = reply(code)
    simulate(result)
    assert upstream.get("law", URL) is result
    assert requests.get.call_count == 1 and law()["retries"] == 0
    upstream.sleep.assert_not_called()


@pytest.mark.parametrize("kind", [requests.exceptions.SSLError, requests.exceptions.ProxyError,
                                  requests.exceptions.InvalidURL, requests.HTTPError])
def test_permanent_exception(kind, caplog):
    simulate(kind(URL))
    with pytest.raises(kind):
        upstream.get("law", URL)
    assert requests.get.call_count == 1
    assert "secret-sample" not in str(law()) + caplog.text


def test_delay_budget_and_last_exception(monkeypatch):
    monkeypatch.setattr(upstream, "uniform", lambda low, high: high)
    last = requests.ReadTimeout("secret-read")
    simulate(reply(503), requests.ConnectTimeout(), last)
    with pytest.raises(requests.ReadTimeout) as exc:
        upstream.get("law", URL)
    assert exc.value is last
    assert [item.args[0] for item in upstream.sleep.call_args_list] == [0.25, 0.5]
    assert law()["last_failure"] == "read_timeout" and law()["attempts"] == 3
    assert law()["requests"] == 1 and law()["failures"] == 1 and law()["retries"] == 2


def test_retry_after_seconds():
    simulate(reply(429, retry_after="2"), reply())
    assert upstream.get("law", URL).status_code == 200
    upstream.sleep.assert_called_once_with(2)


def test_retry_after_date(monkeypatch):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(upstream, "datetime", Mock(now=lambda tz: now))
    simulate(reply(503, retry_after=format_datetime(now + timedelta(seconds=3), usegmt=True)), reply())
    assert upstream.get("law", URL).status_code == 200
    upstream.sleep.assert_called_once_with(3)


@pytest.mark.parametrize("header", ["60", "invalid", "-1", "1.5", "7"*5000])
def test_never_shorten_server_wait(header):
    simulate(reply(429, retry_after=header))
    assert upstream.get("law", URL).status_code == 429
    assert requests.get.call_count == 1
    upstream.sleep.assert_not_called()


def test_do_not_start_retry_outside_window(monkeypatch):
    now = [10.0]
    monkeypatch.setattr(upstream, "monotonic", lambda: now[0])
    def slow(*args, **kwargs):
        now[0] += 29.8
        return reply(502)
    requests.get.side_effect = slow
    assert upstream.get("law", URL).status_code == 502
    upstream.sleep.assert_not_called()
    assert requests.get.call_count == 1


def test_check_clock_again_after_sleep(monkeypatch):
    now = [10.0]
    monkeypatch.setattr(upstream, "monotonic", lambda: now[0])
    monkeypatch.setattr(upstream, "sleep", lambda delay: now.__setitem__(0, 41))
    simulate(reply(503))
    assert upstream.get("law", URL).status_code == 503
    assert requests.get.call_count == 1


@pytest.mark.parametrize("target", ["eflaw", "lsJoHstInf"])
@pytest.mark.parametrize("problem,status,tries", [(reply(503),502,1),
                       (requests.ReadTimeout(),502,1), (requests.ConnectTimeout(),504,2)])
def test_edition_reads_preserve_strict_no_replay(target, problem, status, tries):
    simulate(problem, problem)
    with pytest.raises(HTTPException) as err:
        main.call_law_api(URL, {"target": target})
    assert err.value.status_code == status and requests.get.call_count == tries
    assert law()["requests"] == 1 and law()["attempts"] == tries


@pytest.mark.parametrize("problem", [requests.ConnectTimeout(), reply(503), reply(429),
                                     reply(307), reply(308)])
def test_sensitive_business_post_never_replays(problem):
    requests.post.side_effect = [problem]
    with pytest.raises(HTTPException):
        main.nts_business_status({"business_numbers": ["0000000000"]})
    assert requests.post.call_count == 1 and requests.post.call_args.kwargs["allow_redirects"] is False
    assert mon.providers["nts_business"].snapshot()["attempts"] == 1


@pytest.mark.parametrize("status,attempts", [(403,1),(429,3),(503,3),(302,1)])
def test_fsc_does_not_multiply_failures(status, attempts):
    simulate(*[reply(status) for _ in range(attempts)])
    with pytest.raises(HTTPException) as exc:
        main.call_fsc_fin_api_with_fallback(["https://test.invalid/a", "https://test.invalid/b"], {})
    assert requests.get.call_count == attempts
    assert all(x.args[0].endswith("/a") for x in requests.get.call_args_list)
    assert "secret-" not in str(exc.value.detail)


def test_fsc_path_fallback_only_after_404():
    simulate(reply(404), reply())
    urls = ["https://test.invalid/a", "http://test.invalid/b", "https://test.invalid/c"]
    _, meta = main.call_fsc_fin_api_with_fallback(urls, {})
    assert meta["fallback_used"] and meta["selected_url"] == urls[-1]
    assert [x.args[0] for x in requests.get.call_args_list] == [urls[0], urls[2]]
    assert all(x.startswith("https://") for x in main.fsc_fin_income_statement_url_candidates())
    assert mon.providers["fsc_fin"].snapshot()["retries"] == 0


def test_malformed_document_does_not_trigger_replay():
    simulate(reply(200, b"not JSON"))
    client = TestClient(main.app)
    assert client.get("/law/search", params={"query": "test"}).status_code == 502
    assert requests.get.call_count == 1
    assert law()["last_http_status"] == 200


def test_error_redaction_even_with_key_in_path(monkeypatch, caplog):
    monkeypatch.setattr(main, "BOK_API_KEY", "secret-path")
    simulate(requests.exceptions.SSLError("https://example.invalid/api/secret-path/"))
    with pytest.raises(HTTPException) as e:
        main.call_bok_api("KeyStatisticList", [1, 2])
    assert "tls_error" in e.value.detail
    assert "secret-" not in e.value.detail + caplog.text + str(mon.providers["bok"].snapshot())


def test_stale_signal_and_recovery(monkeypatch):
    now = [0]
    monkeypatch.setattr(mon, "monotonic", lambda: now[0])
    s = mon.providers["law"]
    assert law()["status"] == "unknown"
    s.record(0, 404)
    assert law()["rejected"] == 1 and law()["status"] == "unknown"
    for state in ("degraded", "degraded", "down"):
        s.record(0, 503)
        assert law()["status"] == state
    now[0] += mon.STALE_SECONDS
    assert law()["status"] == "stale"
    s.record(now[0], 502)
    assert law()["consecutive_failures"] == 1
    s.record(now[0], 200)
    assert law()["status"] == "healthy" and law()["last_failure"] == "http_502"


def test_metrics_are_thread_safe():
    s = mon.providers["law"]
    with ThreadPoolExecutor(max_workers=12) as pool:
        list(pool.map(lambda _: s.record(mon.monotonic(), 200), range(2000)))
    assert law()["requests"] == law()["attempts"] == law()["successes"] == 2000


def test_concurrent_requests_share_no_budgets_or_secrets(monkeypatch, local_server):
    from threading import Barrier, Event

    monkeypatch.setattr(local_server, "LAW_OC", "fixture-oc")
    entered, finish = Barrier(3, timeout=5), Event()
    attempts = {"query-one": 0, "query-two": 0}

    def temporarily_busy(url, params, **kw):
        name = params["query"]
        attempts[name] += 1
        if attempts[name] == 1:
            entered.wait()
            assert finish.wait(5)
        assert kw["timeout"][0] <= 4 and kw["timeout"][1] <= 12
        return reply(503 if attempts[name] < 3 else 200)

    requests.get.side_effect = temporarily_busy
    with TestClient(local_server.app) as client, ThreadPoolExecutor(max_workers=2) as executor:
        def monitor():
            response = client.get("/health/upstreams", headers={"Authorization": "Bearer test-monitor"})
            assert response.status_code == 200
            assert not any(word in response.text for word in (*attempts, "fixture-oc", "test-monitor"))
            return response.json()["lookups"]["searchLaw"]

        jobs = [executor.submit(client.get, "/law/search", params={"query": name}) for name in attempts]
        try:
            entered.wait()
            assert monitor()["in_flight"] == law()["in_flight"] == 2
        finally:
            finish.set()
        assert [f.result(timeout=5).status_code for f in jobs] == [200, 200]
        lookup = monitor()
    assert lookup["in_flight"] == law()["in_flight"] == 0
    assert lookup["attempts"] == law()["attempts"] == 6
    assert lookup["recovered"] == law()["recovered"] == 2
    assert lookup["retries"] == law()["retries"] == 4


def test_ambiguous_edition_is_not_a_transport_failure():
    import json

    rows = [{"법령명한글":"법인세법", "법령ID":"001563", "법령일련번호":str(i),
             "시행일자":"20250101", "공포일자":"20241231", "공포번호":str(i)}
            for i in (20609, 20613)]
    simulate(reply(200, json.dumps({"LawSearch":{"totalCnt":"2","page":"1","law":rows}}).encode()))
    client = TestClient(main.app)
    result = client.get("/tax/laws/effective-article", params={
        "law_name":"법인세법", "article_no":"55", "effective_date":"20250101"})
    assert result.status_code == 200 and result.json()["status"] == "HOLD"
    assert len(result.json()["candidates"]) == 2 and result.json()["selected_law"] is None
    assert requests.get.call_count == 1 and law()["retries"] == 0


def test_dart_service_failure_is_not_reported_as_empty_accounts(monkeypatch):
    monkeypatch.setattr(main, "DART_API_KEY", "fixture-key")
    monkeypatch.setattr(main, "find_best_company", lambda _: {"corp_code": "00126380"})
    simulate(*[reply(503, b'{"list":[]}') for _ in range(3)])
    client = TestClient(main.app)
    r = client.get("/dart/financials", params={"company_name": "005930", "year": "2024", "report_code": "11011"})
    assert r.status_code == 500 and "http_503" in r.text
    assert "accounts" not in r.json() and requests.get.call_count == 3
