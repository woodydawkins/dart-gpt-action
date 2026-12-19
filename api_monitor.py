"""Process-local HTTP observations. Only fixed labels and numeric/timing data leave this module."""
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from uuid import uuid4

from circuit import Circuits
from network_events import Events, enabled
from datetime import datetime, timezone
import hmac
import logging
import os
from threading import Lock
from time import monotonic

from fastapi import Request
from fastapi.responses import JSONResponse


logger = logging.getLogger("kcpa.http")
STALE_SECONDS = 900
DOWN_AFTER = 3
PROVIDERS = ("law", "law_dictionary", "dart", "krx", "fsc", "fsc_fin",
             "nts_business", "nts_asset", "bok", "reb")


class Runtime:
    def __init__(self):
        self.events = Events()
        self.circuits = Circuits(self.events)
        render = enabled("RENDER") or bool(os.getenv("RENDER_INSTANCE_ID"))
        self.phases = enabled("KCPA_TRACE_PHASES", render)
        self.breaker = enabled("KCPA_CIRCUIT_BREAKER", True)
        self.startup = enabled("KCPA_STARTUP_CHECKS", render)
        self.checks = {"status": "pending" if self.startup else "disabled", "results": {}}

    def snapshot(self):
        return dict(phases=self.phases, breaker_enabled=self.breaker, startup=self.checks,
                    circuits=self.circuits.snapshot(), **self.events.snapshot())


direct = Runtime()
probe_context = ContextVar("kcpa_startup_check", default=None)


@dataclass
class RequestWindow:
    started: float
    retries: int = 0
    attempts: int = 0
    last_retry_cause: str | None = None
    upstream_failed: bool = False
    runtime: Runtime = field(default_factory=lambda: direct)
    lookup: str = "internal"
    request_id: str = field(default_factory=lambda: uuid4().hex)
    probe: bool = False
    blocked: int = 0


# FastAPI copies context into its synchronous workers. Keep the counter on the
# request object so different pages in one lookup share the retry allowance.
window: ContextVar[RequestWindow | None] = ContextVar("kcpa_http_window", default=None)


def _utc():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


STARTED_AT = _utc()


class Series:
    """One fixed-size series per provider or registered lookup. Count completed requests."""

    def __init__(self, kind, name):
        self._lock = Lock()
        self.kind, self.name = kind, name
        self.counts = dict(requests=0, attempts=0, retries=0, recovered=0, partial=0,
                           successes=0, failures=0, rejected=0, consecutive_failures=0, blocked=0)
        self.latest = dict(last_at=None, last_http_status=None, last_ms=None,
                           last_failure_at=None, last_failure=None, last_retry_cause=None,
                           last_success_at=None)
        self._total_ms = 0
        self._status = "unknown"
        self._signal_at = None
        self._in_flight = 0

    @contextmanager
    def active(self):
        with self._lock:
            self._in_flight += 1
        try:
            yield
        finally:
            with self._lock:
                self._in_flight -= 1

    def _state(self, now):
        if self._signal_at is not None and now - self._signal_at >= STALE_SECONDS:
            return "stale"
        return self._status

    def block(self):
        # No upstream request took place. Keep its actual last result intact.
        with self._lock:
            self.counts["blocked"] += 1

    def record(self, start, code, *, failure=None, retries=0, retry_cause=None, lookup=None):
        # Application input errors / missing records are not service outages.
        rejected = code is not None and 400 <= code < 500 and (
            self.kind == "lookup" or code not in (401, 403, 408, 429))
        ok = code is not None and 200 <= code < 300
        partial = False
        if lookup is not None:
            retries, retry_cause = lookup.retries, lookup.last_retry_cause
            partial = ok and lookup.upstream_failed
        elif not ok and not rejected:
            context = window.get()
            if context is not None:
                context.upstream_failed = True
        with self._lock:
            now, stamp = monotonic(), _utc()
            before = self._state(now)
            elapsed = max(0, round((now - start) * 1000))
            self._total_ms += elapsed
            c = self.counts
            if lookup is not None and lookup.blocked:
                c["blocked"] += 1
                failure = "circuit_open"
            c["requests"] += 1
            c["attempts"] += lookup.attempts if lookup is not None else 1 + retries
            c["retries"] += retries
            self.latest.update(last_at=stamp, last_http_status=code, last_ms=elapsed)
            if retries:
                self.latest["last_retry_cause"] = retry_cause
            if rejected:
                c["rejected"] += 1
                return
            if before == "stale":
                c["consecutive_failures"] = 0
            self._signal_at = now
            if partial:
                # Some multi-date requests return HTTP 200 with per-day errors.
                c["partial"] += 1
                c["consecutive_failures"] = 0
                self._status = "degraded"
            elif ok:
                c["successes"] += 1
                c["recovered"] += int(retries > 0)
                c["consecutive_failures"] = 0
                self.latest["last_success_at"] = stamp
                self._status = "degraded" if retries else "healthy"
            else:
                c["failures"] += 1
                c["consecutive_failures"] += 1
                self.latest.update(last_failure_at=stamp, last_failure=failure or f"http_{code}")
                self._status = "down" if c["consecutive_failures"] >= DOWN_AFTER else "degraded"
            after = self._status
        if after != before and (after != "healthy" or before in ("down", "degraded")):
            level = logging.INFO if after == "healthy" else logging.WARNING
            logger.log(level, "http_state kind=%s name=%s state=%s status=%s retries=%d cause=%s",
                       self.kind, self.name, after, code, retries, failure or retry_cause or "-")

    def snapshot(self):
        with self._lock:
            count = self.counts["requests"]
            status = self._state(monotonic())
            c = dict(self.counts)
            if status == "stale":
                c["consecutive_failures"] = 0
            return dict(status=status, in_flight=self._in_flight, **c, **self.latest,
                        mean_ms=round(self._total_ms / count, 1) if count else None)


providers = {p: Series("provider", p) for p in PROVIDERS}


class LookupMiddleware:
    """Observe the inner REST dispatch for MCP exactly once, never the /mcp envelope."""

    def __init__(self, app, routes, runtime):
        self.app, self.routes, self.runtime = app, routes, runtime

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        metric = self.routes.get((scope["method"], scope["path"]))
        if metric is None and scope["path"] in ("/", "/mcp", "/health/upstreams"):
            return await self.app(scope, receive, send)
        start = monotonic()
        sample = probe_context.get()
        lookup = RequestWindow(start, runtime=self.runtime, probe=sample is not None,
                               lookup=metric.name if metric else "internal")
        if lookup.probe:
            metric = None  # A startup check must not inflate business traffic.
        token = window.set(lookup)
        code = 500

        async def observed_send(message):
            nonlocal code
            if message["type"] == "http.response.start":
                code = message["status"]
            await send(message)

        try:
            # Ancillary REST routes share the same retry limit, but only
            # the registered lookup paths can create metric labels.
            if metric is None:
                return await self.app(scope, receive, send)
            with metric.active():
                await self.app(scope, receive, observed_send)
        finally:
            if sample is not None:
                sample.update(request_id=lookup.request_id, attempts=lookup.attempts)
                if lookup.blocked:
                    sample["failure"] = "circuit_open"
                elif lookup.upstream_failed:
                    sample["failure"] = lookup.last_retry_cause or "upstream_error"
            window.reset(token)
            if metric is not None:
                metric.record(start, code, lookup=lookup)


def install(app, specs):
    routes = {(s["method"], s["path"]): Series("lookup", s["name"]) for s in specs}
    from startup_checks import install_lifespan

    runtime = app.state.network = Runtime()
    app.add_middleware(LookupMiddleware, routes=routes, runtime=runtime)
    install_lifespan(app, runtime)

    @app.get("/health/upstreams", include_in_schema=False)
    async def health(request: Request):
        headers = {"Cache-Control": "no-store"}
        key = os.getenv("KCPA_MONITOR_TOKEN", "").strip()
        if not key:
            return JSONResponse({"detail": "Not found"}, status_code=404, headers=headers)
        auth = request.headers.get("authorization", "")
        if not hmac.compare_digest(auth.encode(), ("Bearer " + key).encode()):
            return JSONResponse({"detail": "Unauthorized"}, status_code=401,
                                headers={**headers, "WWW-Authenticate": "Bearer"})
        by_source = {name: m.snapshot() for name, m in providers.items()}
        by_tool = {m.name: m.snapshot() for m in routes.values()}
        return JSONResponse({
            "observed_at": _utc(), "started_at": STARTED_AT, "scope": "process_http_only",
            "stale_seconds": STALE_SECONDS, "down_after": DOWN_AFTER,
            "provider_counts": dict(Counter(x["status"] for x in by_source.values())),
            "lookup_counts": dict(Counter(x["status"] for x in by_tool.values())),
            "providers": by_source, "lookups": by_tool,
            "network": runtime.snapshot(),
        }, headers=headers)
