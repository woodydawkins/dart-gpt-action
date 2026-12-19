"""Fixed read-only ASGI smoke checks. Nothing here is callable by an HTTP client."""
import asyncio
from contextlib import asynccontextmanager, suppress
import os
from time import monotonic

import httpx

from api_monitor import probe_context
from network_events import utc


CASES = {
    "law": ("/law/search", {"query": "민법", "display": 5}),
    "fsc": ("/fsc/company-overview", {"company_name": "삼성전자", "num_of_rows": 15}),
    "krx": ("/krx/search-stock", {"query": "005930", "market": "KOSPI", "base_date": "20250311"}),
    "dart": ("/dart/search-company", {"query": "005930"}),
}


def matches(name, data):
    if not isinstance(data, dict):
        return False
    if name == "law":
        return (data.get("best_law") or {}).get("law_id") == "001706"
    if name == "fsc":
        return (str((data.get("api_result") or {}).get("result_code")) in {"0", "00", "0000"}
                and any(c.get("company_name") == "삼성전자(주)" for c in data.get("companies", [])))
    if name == "krx":
        return (data.get("best_stock") or {}).get("stock_code") == "005930"
    company = data.get("best_company") or {}
    return company.get("stock_code") == "005930" and company.get("corp_code") == "00126380"


async def check(client, name):
    path, params = CASES[name]
    started = monotonic()
    result = {}
    token = probe_context.set(result)
    try:
        response = await client.get(path, params=params)
        result["http"] = response.status_code
        if not response.is_success:
            result.setdefault("failure", "lookup_error")
        elif not matches(name, response.json()):
            result["failure"] = "unexpected_result"
        elif name == "dart" and result.get("attempts") == 0:
            result["cached"] = True
    except Exception:
        # An upstream response may contain credentials. Never forward its text.
        result["failure"] = "check_error"
    finally:
        probe_context.reset(token)
    return dict(result, at=utc(), duration_ms=round((monotonic()-started)*1000),
                status="failed" if "failure" in result else "passed")


async def run(app, runtime, delay):
    try:
        await asyncio.sleep(delay)
        results = {}
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost",
                                     trust_env=False) as client:
            pending = list(CASES)
            # One follow-up only for connection failures. Never poll rejected
            # requests, replay business POSTs or override a Retry-After response.
            for round_no in (1, 2):
                if not pending:
                    break
                if round_no == 2:
                    runtime.checks = dict(status="rechecking", results=dict(results))
                    await asyncio.sleep(30)
                retry = []
                for name in pending:
                    runtime.checks = dict(status="running", current=name, results=dict(results))
                    row = await check(client, name)
                    results[name] = dict(row, round=round_no)
                    runtime.events.record("startup_check", provider=name, **results[name])
                    runtime.events.incident("startup", name, row["status"] == "failed",
                                            failure=row.get("failure"), http=row.get("http"),
                                            request_id=row.get("request_id"))
                    if row.get("failure") in {"connect_timeout", "connection_error"}:
                        retry.append(name)
                pending = retry
        failed = sum(v["status"] == "failed" for v in results.values())
        runtime.checks = dict(status="failed" if failed else "passed", results=results, at=utc())
        runtime.events.record("startup_complete", failed=failed, total=len(results))
    except Exception:
        runtime.checks = dict(status="failed", results={}, at=utc())
        runtime.events.incident("startup", "checks", True, failure="internal")


def install_lifespan(app, runtime):
    original = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(application):
        async with original(application) as state:
            runtime.events.start()
            runtime.events.record("process_start", phases=runtime.phases,
                                  breaker=runtime.breaker, checks=runtime.startup)
            task = None
            if runtime.startup:
                try:
                    delay = min(120, max(0, int(os.getenv("KCPA_STARTUP_DELAY_SECONDS", "5"))))
                except ValueError:
                    delay = 5
                task = asyncio.create_task(run(application, runtime, delay))
            try:
                yield state
            finally:
                if task is not None:
                    task.cancel()
                    with suppress(asyncio.CancelledError):
                        await task
                await asyncio.to_thread(runtime.events.close)

    app.router.lifespan_context = lifespan
