"""Real loopback TLS, real ASGI startup, synthetic provider bodies and an isolated alert sink."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
from ipaddress import ip_address
import json
import socket
import ssl
from threading import Thread
import time
from urllib.parse import urlsplit
from zipfile import ZipFile

from fastapi.testclient import TestClient
import pytest
import requests

import api_monitor as mon
import network_events as events
import network_trace

AUTH = {"Authorization": "Bearer test-health-control"}
PATH = "/health/upstreams"


def tls_files(tmp_path):
    from datetime import datetime, timezone, timedelta
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(days=1))
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ip_address("127.0.0.1")),
                                                        x509.DNSName("localhost")]), critical=False)
            .sign(key, hashes.SHA256()))
    crt = tmp_path / "local.crt"
    pem = tmp_path / "local.pem"
    crt.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    pem.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                      serialization.NoEncryption()))
    return str(crt), str(pem)


def tiny_archive():
    out = io.BytesIO()
    with ZipFile(out, "w") as z:
        z.writestr("CORPCODE.xml", "<result><list><corp_code>00126380</corp_code>"
                   "<corp_name>삼성전자</corp_name><stock_code>005930</stock_code></list></result>")
    return out.getvalue()


@contextmanager
def local_https(tmp_path, monkeypatch):
    crt, key = tls_files(tmp_path)
    monkeypatch.setenv("SSL_CERT_FILE", crt)
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", crt)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    seen, alerts = [], []
    fixtures = {"/law": {"LawSearch": {"law": {"법령ID": "001706", "법령명한글": "민법"}}},
                "/krx": {"OutBlock_1": [{"ISU_SRT_CD": "005930", "ISU_ABBRV": "삼성전자"}]},
                "/fsc": {"response": {"header": {"resultCode": "00"},
                                      "body": {"items": {"item": [{"corpNm": "삼성전자(주)"}]}}}},
                "/dart": tiny_archive(), "/other": {"x": "do-not-retain"}}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            path = urlsplit(self.path).path
            seen.append(path)
            if path == "/redirect":
                self.send_response(302)
                self.send_header("Location", "/other")
                self.end_headers()
                return
            value = fixtures[path]
            body = value if isinstance(value, bytes) else json.dumps(value).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            value = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            alerts.append((self.path, self.headers.get("Authorization"), value))
            self.send_response(302 if self.path == "/redirect-alert" else 204)
            self.send_header("Location", "/should-not-receive")
            self.end_headers()

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(crt, key)
        server.socket = ctx.wrap_socket(server.socket, server_side=True)
        t = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.03}, daemon=True)
        t.start()
        try:
            yield f"https://127.0.0.1:{server.server_port}", seen, alerts, fixtures
        finally:
            server.shutdown()
            t.join()


def until(predicate):
    end = time.monotonic() + 5
    while time.monotonic() < end:
        if predicate():
            return
        time.sleep(0.015)
    raise AssertionError("Timed out waiting for a local background task")


def test_tls_timing_and_verification(tmp_path, monkeypatch):
    with local_https(tmp_path, monkeypatch) as (url, seen, _, _):
        info = {}
        r = network_trace.send("GET", url+"/other?OC=secret", info, phases=True, timeout=3)
        assert r.json() == {"x": "do-not-retain"}
        assert info["mode"] == "direct" and info["received_http"] == 200
        assert info["tcp"][0]["result"] == "connected" and info["tcp"][0]["ip"] is None
        assert all(info[x] >= 0 for x in ("dns_ms", "tls_ms", "first_byte_ms"))
        assert all(x not in str(info) for x in ("secret", "127.0.0.1", "do-not-retain"))
        assert seen == ["/other"]
        redirect = {}
        assert network_trace.send("GET", url+"/redirect", redirect, phases=True, timeout=2).ok
        assert redirect["redirects"] == 1 and redirect["received_http"] == 302
        assert seen == ["/other", "/redirect", "/other"]
        monkeypatch.delenv("REQUESTS_CA_BUNDLE")
        monkeypatch.delenv("SSL_CERT_FILE")
        failure = {}
        with pytest.raises(requests.exceptions.SSLError):
            network_trace.send("GET", url+"/other", failure, phases=True, timeout=3)
        assert failure["phase"] == "tls" and "first_byte_ms" not in failure


def test_dns_and_tcp_errors_are_separate(monkeypatch):
    monkeypatch.setenv("no_proxy", "*")
    monkeypatch.setenv("NO_PROXY", "*")
    trace = {}
    with socket.socket() as unused:
        unused.bind(("127.0.0.1", 0))
        port = unused.getsockname()[1]
        with pytest.raises(requests.ConnectionError):
            network_trace.send("GET", f"http://127.0.0.1:{port}", trace, phases=True, timeout=1)
    assert trace["phase"] == "tcp" and trace["tcp"][0]["result"] == "error"
    assert "first_byte_ms" not in trace

    def no_dns(*a, **k):
        raise socket.gaierror(-2, "hidden")
    monkeypatch.setattr(socket, "getaddrinfo", no_dns)
    trace = {}
    with pytest.raises(requests.ConnectionError):
        network_trace.send("GET", "https://not-real.invalid", trace, phases=True, timeout=1)
    assert trace["phase"] == "dns" and "dns_ms" in trace and "tcp" not in trace


def test_tls_proxy_only_reports_summary(monkeypatch):
    monkeypatch.setattr(requests.utils, "get_environ_proxies", lambda u: {"https": "http://fake.invalid"})
    monkeypatch.setattr(requests, "get", lambda *a, **kw: 1)
    trace = {}
    assert network_trace.send("GET", "https://not-real.invalid", trace, phases=True) == 1
    assert trace == {"mode": "proxy_summary"}


def setup_app(main, url, monkeypatch, tmp_path):
    for setting in ("LAW_OC", "FSC_SERVICE_KEY", "DART_API_KEY", "KRX_API_KEY"):
        monkeypatch.setattr(main, setting, "private-fixture")
    for name, path in [("LAW_SEARCH_URL", "/law"), ("FSC_COMPANY_OVERVIEW_URL", "/fsc"),
                       ("KRX_KOSPI_STOCK_INFO_API_URL", "/krx")]:
        monkeypatch.setattr(main, name, url + path)
    original = requests.Session.send

    def route(session, request, **kw):
        if urlsplit(request.url).hostname == "opendart.fss.or.kr":
            request.url = url + "/dart"
        assert urlsplit(request.url).hostname == "127.0.0.1"
        return original(session, request, **kw)
    monkeypatch.setattr(requests.Session, "send", route)
    monkeypatch.setenv("NO_PROXY", "*")
    monkeypatch.setenv("no_proxy", "*")
    monkeypatch.setenv("KCPA_MONITOR_TOKEN", "test-health-control")
    monkeypatch.setenv("KCPA_STARTUP_DELAY_SECONDS", "0")
    runtime = main.app.state.network
    runtime.phases = runtime.startup = True
    runtime.events._url = url + "/sink?private-address"
    runtime.events._token = "private-alert-key"
    monkeypatch.setenv("KCPA_EVENT_DIR", str(tmp_path / "audit"))
    return runtime


@pytest.mark.parametrize("broken", [True, False])
def test_background_smoke_and_semantic_alert(tmp_path, local_server, monkeypatch, broken):
    main = local_server
    with local_https(tmp_path, monkeypatch) as (url, seen, alerts, fixtures):
        runtime = setup_app(main, url, monkeypatch, tmp_path)
        if broken:
            fixtures["/law"] = {"LawSearch": {"law": {"법령ID": "000000", "법령명한글": "민법"}}}
        previous = {n: v.snapshot()["requests"] for n, v in mon.providers.items()}
        with TestClient(main.app, base_url="http://localhost") as c:
            assert c.get("/").json()["status"] == "ok"
            until(lambda: runtime.checks["status"] in ("failed", "passed"))
            assert seen == ["/law", "/fsc", "/krx", "/dart"], runtime.checks
            assert runtime.checks["status"] == ("failed" if broken else "passed"), runtime.checks
            if broken:
                until(lambda: runtime.events.snapshot()["delivery"]["sent"] == 1)
                assert len(alerts) == 1
                path, auth, payload = alerts[0]
                assert auth == "Bearer private-alert-key" and path == "/sink?private-address"
                assert payload["event"] == "startup_down" and payload["failure"] == "unexpected_result"
                assert payload["http"] == 200
            else:
                assert not alerts
            assert c.get(PATH).status_code == 401
            snap = c.get(PATH, headers=AUTH).json()
            assert all(m["requests"] == 0 for m in snap["lookups"].values())
            assert {n: x["requests"] for n, x in snap["providers"].items()} == previous
            assert snap["network"]["file_enabled"] is True
            measured = [x for x in snap["network"]["recent"] if x["event"] == "attempt"]
            assert len(measured) == 4 and all("tls_ms" in x for x in measured)
            assert len({x["request_id"] for x in measured}) == 4
            assert all(x["attempts"] == 1 for x in runtime.checks["results"].values())
        disk = (tmp_path / "audit/kcpa-events.jsonl").read_text()
        assert "startup_complete" in disk
        assert not any(x in str(snap) + disk for x in ("private-", "test-health-control",
                       "127.0.0.1", "삼성전자", "민법", "005930", "00126380"))


def test_alert_delivery_failure_is_isolated(tmp_path, monkeypatch, caplog):
    with local_https(tmp_path, monkeypatch) as (url, _, alerts, _):
        monkeypatch.setenv("KCPA_ALERT_WEBHOOK_URL", url+"/redirect-alert")
        monitor = events.Events()
        monitor.start()
        try:
            for _ in range(10):
                monitor.incident("circuit", "origin-1", True)
            monitor.incident("circuit", "origin-1", False)
            until(lambda: monitor.snapshot()["delivery"]["failed"] == 2)
            assert [x[0] for x in alerts] == ["/redirect-alert"]*2
            assert len(monitor.snapshot()["incidents"]) == 2
            assert "redirect-alert" not in caplog.text
        finally:
            monitor.close()


def test_render_defaults_and_override(monkeypatch):
    assert not mon.Runtime().startup
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.setenv("RENDER_INSTANCE_ID", "srv-local-123")
    monkeypatch.setenv("RENDER_GIT_COMMIT", "a"*40)
    rt = mon.Runtime()
    assert rt.startup and rt.phases and rt.breaker
    assert rt.snapshot()["identity"]["instance"] == "srv-local-123"
    for name in ("STARTUP_CHECKS", "TRACE_PHASES", "CIRCUIT_BREAKER"):
        monkeypatch.setenv("KCPA_"+name, "false")
    rt = mon.Runtime()
    assert not rt.startup and not rt.phases and not rt.breaker


def test_private_webhook_disabled_and_buffer_bounded():
    assert not events._post("http://not-an-https-receiver.invalid", "", b"{}")
    assert not events._post("https://user:password@bad.invalid", "", b"{}")
    output = events.Events()
    for i in range(102):
        output.record("attempt", attempt=i)
    assert len(output.snapshot()["recent"]) == 96
    assert output.snapshot()["recent"][0]["attempt"] == 6


def test_file_survives_new_runtime_and_is_private(monkeypatch, tmp_path):
    directory = tmp_path / "dedicated"
    monkeypatch.setenv("KCPA_EVENT_DIR", str(directory))
    for num in [1, 2]:
        runtime = events.Events()
        runtime.start()
        runtime.record("process_start", sequence=num)
        runtime.close()
    lines = (directory / "kcpa-events.jsonl").read_text().splitlines()
    assert [json.loads(x)["sequence"] for x in lines] == [1, 2]
    directory.chmod(0o755)
    instance = events.Events()
    instance.start()
    assert not instance.snapshot()["file_enabled"]
    instance.close()


def test_alert_worker_never_blocks_queries(monkeypatch):
    from threading import Event
    blocked, release = Event(), Event()

    def hang(*args):
        blocked.set()
        release.wait(3)
        return True

    monkeypatch.setattr(events, "_post", hang)
    monkeypatch.setenv("KCPA_ALERT_WEBHOOK_URL", "https://unused.invalid/path")
    instance = events.Events()
    instance.start()
    try:
        instance.incident("provider", "law", True)
        assert blocked.wait(1)
        for _ in range(20):
            instance.incident("provider", "law", False)
            instance.incident("provider", "law", True)
        state = instance.snapshot()["delivery"]
        assert state["sent"] == 0 and state["dropped"] == 8
        assert state["queued"] == 32
    finally:
        release.set()
        instance.close()


def test_startup_recheck_only_failed_connection(monkeypatch, local_server):
    import asyncio
    import startup_checks
    rt = local_server.app.state.network
    rt.startup = True
    waiting, calls = [], []

    async def delay(n):
        waiting.append(n)

    async def run_check(client, name):
        calls.append(name)
        if len(calls) == 1:
            return {"status": "failed", "failure": "connect_timeout"}
        if name == "fsc":
            return {"status": "failed", "failure": "http_429"}
        return {"status": "passed"}

    monkeypatch.setattr(startup_checks, "check", run_check)
    monkeypatch.setattr(startup_checks.asyncio, "sleep", delay)
    asyncio.run(startup_checks.run(local_server.app, rt, 5))
    assert waiting == [5, 30]
    assert calls == ["law", "fsc", "krx", "dart", "law"]
    assert rt.checks["status"] == "failed" and rt.checks["results"]["law"]["status"] == "passed"
    assert [i["event"] for i in rt.events.snapshot()["incidents"]] == [
        "startup_down", "startup_down", "startup_recovered"]
