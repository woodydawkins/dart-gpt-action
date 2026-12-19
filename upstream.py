"""Bounded retries for read-only provider calls. Never replay application-level errors."""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from random import uniform
from time import monotonic, sleep

import requests

import api_monitor
from circuit import CircuitOpen
import network_trace

MAX_RETRIES = 2
RETRY_WINDOW = 30.0
MAX_DELAY = 3.0
TRANSIENT = frozenset((408, 429, 500, 502, 503, 504))


def reason(exc):
    """Safe for public HTTP errors. Never interpolate a request URL or response."""
    if isinstance(exc, requests.ConnectTimeout):
        return "connect_timeout"
    if isinstance(exc, requests.ReadTimeout):
        return "read_timeout"
    if isinstance(exc, requests.Timeout):
        return "timeout"
    if isinstance(exc, requests.exceptions.SSLError):
        return "tls_error"
    if isinstance(exc, requests.exceptions.ProxyError):
        return "proxy_error"
    if isinstance(exc, requests.ConnectionError):
        return "connection_error"
    if isinstance(exc, requests.HTTPError) and exc.response is not None:
        return f"http_{exc.response.status_code}"
    return "request_error"


def _delay(attempt, header):
    # A long or unparseable server directive stops this lookup's retries.
    # Never truncate a wait so as to retry earlier than instructed.
    wait = 0
    if header is not None:
        value = header.strip()
        try:
            if value.isascii() and value.isdecimal():
                wait = int(value)
            else:
                date = parsedate_to_datetime(value)
                if date.tzinfo is None:
                    return None
                wait = (date - datetime.now(timezone.utc)).total_seconds()
        except (ValueError, TypeError, OverflowError, IndexError):
            return None
        if wait > MAX_DELAY:
            return None
    base = 0.25 * 2**attempt
    return max(wait, uniform(base / 2, base))


def _attempt_timeout(original, retry, remaining):
    # Preserve the caller's first timeout outside the web stack and for large
    # downloads. Within an interactive lookup reserve room for recovery.
    if not retry and api_monitor.window.get() is None:
        return original
    connect, read = original if isinstance(original, tuple) else (4, min(12, original))
    if not retry:
        return connect, read
    connect = min(connect, remaining / 3)
    return connect, min(read, remaining - connect)


def get(provider, url, *, timeout=30, history=False, **kwargs):
    return _request(provider, url, kwargs, timeout, history=history, post=False)


def post_business(url, *, timeout=30, **kwargs):
    # Never replay a body containing registration numbers or names, even via 307/308.
    kwargs["allow_redirects"] = False
    return _request("nts_business", url, kwargs, timeout, history=False, post=True)


def _request(provider, url, kwargs, timeout, *, history, post):
    start = monotonic()
    budget = api_monitor.window.get() or api_monitor.RequestWindow(start)
    runtime = budget.runtime
    metric = (api_monitor.Series("provider", provider) if budget.probe
              else api_monitor.providers[provider])
    permit = None
    if runtime.breaker:
        try:
            permit = runtime.circuits.admit(provider, url)
        except CircuitOpen:
            metric.block()
            budget.blocked += 1
            budget.upstream_failed = True
            raise
    result = "aborted"
    try:
        with metric.active():
            response, error, result = _send(metric, url, kwargs, timeout, start, budget,
                                            permit, history=history, post=post)
    finally:
        if permit:
            runtime.circuits.finish(permit, provider, result, budget.request_id)
    if not budget.probe:
        status = metric.snapshot()["status"]
        if status == "down" and (result != "connect" or not runtime.breaker):
            runtime.events.incident("provider", provider, True, request_id=budget.request_id)
        elif result == "ok":
            runtime.events.incident("provider", provider, False, request_id=budget.request_id)
    if error is not None:
        raise error
    if post and 300 <= response.status_code < 400:
        raise requests.HTTPError("Unexpected redirect", response=response)
    return response


def _outcome(code, failure, trace):
    if code is not None:
        return "ok" if 200 <= code < 300 else "response"
    # A connection dropped while reading the body, a TLS error or a
    # redirected failure must not be treated as an unreachable origin.
    if (failure in ("connect_timeout", "connection_error")
            and trace.get("phase") in (None, "dns", "tcp")
            and not trace.get("received_http") and not trace.get("redirects")):
        return "connect"
    return "other"


def _send(metric, url, kwargs, timeout, start, budget, permit, *, history, post):
    deadline = budget.started + RETRY_WINDOW
    retries = 0
    last_retry = None
    runtime = budget.runtime
    while True:
        cause = error = response = code = header = label = None
        limit = timeout if history or post else _attempt_timeout(timeout, retries, deadline - monotonic())
        budget.attempts += 1
        trace = {}
        began = network_trace.monotonic()
        try:
            response = network_trace.send("POST" if post else "GET", url, trace,
                                          phases=runtime.phases, timeout=limit, **kwargs)
            code = response.status_code
            if code in TRANSIENT and not history and not post:
                cause = f"http_{code}"
                header = response.headers.get("Retry-After")
        except requests.RequestException as exc:
            error = exc
            label = reason(exc)
            if history:
                if isinstance(exc, requests.ConnectTimeout) and retries == 0:
                    cause = label
            elif not post and label in ("connect_timeout", "read_timeout", "timeout", "connection_error"):
                cause = label

        result = _outcome(code, label, trace)
        if code is not None:
            trace["phase"] = "complete"
        runtime.events.record("attempt", request_id=budget.request_id, lookup=budget.lookup,
                              provider=metric.name, destination=permit.target.label if permit else None,
                              startup=budget.probe, trial=bool(permit and permit.probe),
                              sequence=budget.attempts, attempt=retries + 1,
                              duration_ms=network_trace.ms(began), http=code,
                              failure=label or (f"http_{code}" if code and code >= 400 else None),
                              **trace)

        # A half-open connection test and each startup sample spend one attempt.
        if (cause and not budget.probe and not (permit and permit.probe)
                and budget.retries < MAX_RETRIES):
            wait = _delay(retries, header)
            if wait is not None and monotonic() + wait + 1 < deadline:
                sleep(wait)
                if monotonic() + 1 < deadline:
                    if response is not None:
                        response.close()
                    budget.last_retry_cause = last_retry = cause
                    retries += 1
                    budget.retries += 1
                    continue

        if budget.probe and result != "ok":
            budget.last_retry_cause = label or f"http_{code}"
        metric.record(start, code, failure=label, retries=retries, retry_cause=last_retry)
        return response, error, result
