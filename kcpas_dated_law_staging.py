"""Isolated Render entry point. Exposes no application or provider data."""
from contextlib import asynccontextmanager
import os

from fastapi import FastAPI, HTTPException
from starlette.concurrency import run_in_threadpool

from main import get_tax_law_effective_article, search_tax_law_article_history, search_tax_law_history


def verify_history():
    # Fixed public-law checks only. Never return requests, rows or provider errors.
    checks = {}
    vat = "부가가치세법 시행령"

    def check(label, probe):
        try:
            checks[label] = "verified" if probe() else "mismatch"
        except HTTPException as exc:
            reasons = {
                "연혁의 법령명 또는 ID가 일치하지 않습니다.": "row_identity",
                "기준일 검색 결과의 법령명 또는 ID가 일치하지 않습니다.": "search_identity",
                "반환된 본문이 선택한 법령 및 시행일과 일치하지 않습니다.": "body_identity",
                "조문 이력 중복": "duplicate_event",
                "법령 연혁 중복": "duplicate_edition",
                "해당 시행본에서 요청한 조문을 확인하지 못했습니다.": "no_article",
                "요청 조문의 시행일이 누락되었거나 기준일보다 늦습니다.": "article_date",
                "법령 연혁 페이지 또는 건수가 일치하지 않습니다.": "page_count",
            }
            checks[label] = reasons.get(str(exc.detail), f"rejected_{exc.status_code}")
        except Exception:
            checks[label] = "unexpected_error"

    def history(name, article, expected):
        response = search_tax_law_article_history(
            name, article, None, None, 100, 1, "ddes", "JSON", None)
        return (response["source_count"] == response["source_total"] == expected
                and len(response["normalized"]["items"]) == expected)

    def editions():
        records = []
        for page in (1, 2):
            response = search_tax_law_history(vat, 100, page, "efdes", "JSON", "eflaw")
            if response["normalized"]["total_count"] != 188 or response["page"] != page:
                return False
            records.extend(response["normalized"]["items"])
        dates = [r["시행일자"] for r in records]
        keys = {(r["법령일련번호"], r["시행일자"]) for r in records}
        return (dates == sorted(dates, reverse=True) and len(keys) == len(records) == 188
                and all(r["법령ID"] == "003666" and r["법령명한글"] == vat for r in records)
                and ("191565", "20170207") in keys and ("191565", "20170401") in keys
                and records[120]["법령일련번호"] == "72558")

    def point(day, expected=None):
        result = get_tax_law_effective_article(vat, "61", day, "JSON")
        law = result["selected_law"]
        return (law["law_id"] == "003666" and law["enforcement_date"] <= day
                and result["jo"] == "006100" and (not expected or law["mst"] == expected))

    check("vat_events", lambda: history(vat, "61", 31))
    check("cit_events", lambda: history("법인세법 시행령", "19", 54))
    check("vat_pages", editions)
    for day, expected in (("19970101", None), ("20030101", None), ("20050101", None),
                          ("20051229", None), ("20051230", "72558"),
                          ("20170331", "192942"), ("20170401", "191565")):
        check("vat_" + day, lambda: point(day, expected))
    print("KCPAS_HISTORY_CHECK", checks, flush=True)
    return checks


def check_provider():
    results = {}
    for case, article, date, expected in (
        ("baseline", "55", "20230101", "247467"),
        ("historical", "55", "20221231", "237497"),
        ("phased", "163-3", "20230701", "247467"),
    ):
        results[case] = {}
        for fmt in ("JSON", "XML", "HTML"):
            try:
                result = get_tax_law_effective_article("소득세법", article, date, fmt)
                actual = str(result.get("selected_law", {}).get("mst", ""))
                outcome = "verified" if actual == expected else "unexpected_version"
            except HTTPException as exc:
                outcome = f"rejected_{exc.status_code}"
            except Exception:
                outcome = "unexpected_error"
            results[case][fmt] = outcome
    results["history"] = verify_history()
    return results


@asynccontextmanager
async def lifespan(app):
    if not os.getenv("LAW_OC", "").strip():
        app.state.checks = {"status": "awaiting_test_provider_configuration"}
    else:
        app.state.checks = {"status": "complete", "cases": await run_in_threadpool(check_provider)}
    yield


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)


@app.get("/healthz")
def health():
    return {"status": "ok"}


@app.get("/checks")
def checks():
    return app.state.checks
