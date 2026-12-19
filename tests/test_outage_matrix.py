"""One local MCP dispatch for each registered tool under a simulated provider outage."""
import json

from fastapi.testclient import TestClient
import requests

import mcp_bridge
import upstream

CASES = {
    "compareTaxLawOldAndNew": {'law_name': '법인세법', 'response_type': 'JSON'},
    "compareTaxLawThreeWay": {'law_name': '법인세법', 'response_type': 'JSON'},
    "getBokKeyStatistics": {'start': 1, 'end': 5},
    "getBokStatisticItems": {'stat_code': '722Y001', 'start': 1, 'end': 8},
    "getBokStatisticTables": {'query': '기준금리', 'start': 1, 'end': 110},
    "getBusinessRegistrationStatus": {'business_numbers': ['0000000000']},
    "getConstitutionalCaseDetail": {'case_id': '193183'},
    "getDisclosures": {'company_name': '005930', 'start_date': '20250310', 'end_date': '20250312', 'page_count': 40},
    "getFinancials": {'company_name': '005930', 'year': '2024', 'report_code': '11011'},
    "getFscCompanyOverview": {'company_name': '삼성전자', 'num_of_rows': 15},
    "getFscFinancialBalanceSheet": {'corporate_registration_number': '0000000000000', 'business_year': '2024', 'num_of_rows': 5, 'latest_only': False},
    "getFscFinancialIncomeStatement": {'corporate_registration_number': '0000000000000', 'business_year': '2024', 'num_of_rows': 5, 'latest_only': False},
    "getFscFinancialSummary": {'corporate_registration_number': '0000000000000', 'business_year': '2024', 'num_of_rows': 5, 'latest_only': False},
    "getKrxDailyPrice": {'stock_code': '005930', 'market': 'KOSPI', 'start_date': '20250310', 'end_date': '20250312'},
    "getLawArticle": {'law_name': '민법', 'article_no': '750', 'response_type': 'JSON'},
    "getLawDetail": {'mst': '284415', 'article_no': '750', 'response_type': 'JSON'},
    "getLawTermDetail": {'term_id': '5068618,4887619'},
    "getLegalInterpretationDetail": {'interpretation_id': '344569'},
    "getNtsAssetStandardValue": {'year': '2020', 'page': 1, 'per_page': 5},
    "getNtsAssetValueEndpoints": {},
    "getRebStatisticData": {'STATBL_ID': 'A_2024_00900', 'DTACYCLE_CD': 'YY', 'CLS_ID': '500001', 'START_WRTTIME': '2024', 'END_WRTTIME': '2024', 'pSize': 5},
    "getRebStatisticItems": {'STATBL_ID': 'A_2024_00900', 'pSize': 5, 'pIndex': 1},
    "getRebStatisticTables": {'pIndex': 1, 'pSize': 25},
    "getTaxAdminRuleDetail": {'rule_id': '2100000280350'},
    "getTaxAppealDetail": {'appeal_id': '2105383'},
    "getTaxCaseDetail": {'case_id': '626057'},
    "getTaxLawArticle": {'law_name': '법인세법', 'response_type': 'JSON', 'article_no': '55'},
    "getTaxLawCatalog": {},
    "getTaxLawEffectiveArticle": {'law_name': '법인세법', 'response_type': 'JSON', 'article_no': '55', 'effective_date': '20260101'},
    "getTaxLawPackage": {'law_name': '법인세법'},
    "getTaxTermDetail": {'term_id': '5582386'},
    "getTreatyDetail": {'treaty_id': '8757', 'language': 'ko'},
    "searchBokStatistics": {'stat_code': '722Y001', 'item_code1': '0101000', 'period': 'D', 'start_time': '20251231', 'end_time': '20251231'},
    "searchCompany": {'query': '005930'},
    "searchConstitutionalCases": {'query': '종합부동산세', 'page': 1, 'display': 5, 'response_type': 'JSON'},
    "searchKrxStock": {'query': '005930', 'market': 'KOSPI', 'base_date': '20250311'},
    "searchLaw": {'query': '민법', 'page': 1, 'display': 5, 'search': 1},
    "searchLawTerms": {'query': '과실', 'page': 1, 'display': 5, 'response_type': 'JSON'},
    "searchLegalInterpretations": {'query': '건축법', 'page': 1, 'display': 5, 'response_type': 'JSON'},
    "searchNtsInterpretations": {'query': '부가가치세', 'page': 1, 'display': 5, 'response_type': 'JSON'},
    "searchRelatedLaws": {'law_name': '민법', 'response_type': 'JSON', 'page': 1, 'display': 5},
    "searchTaxAdminRules": {'query': '법인세', 'page': 1, 'display': 5, 'response_type': 'JSON'},
    "searchTaxAppeals": {'query': '부가가치세', 'page': 1, 'display': 5, 'response_type': 'JSON'},
    "searchTaxAttachments": {'query': '법인세법', 'page': 1, 'display': 5, 'response_type': 'JSON'},
    "searchTaxCases": {'query': '법인세', 'page': 1, 'display': 5, 'response_type': 'JSON'},
    "searchTaxLawArticleHistory": {'law_name': '법인세법', 'response_type': 'JSON', 'article_no': '55', 'display': 100, 'page': 1},
    "searchTaxLawHistory": {'law_name': '법인세법', 'response_type': 'JSON', 'display': 100, 'page': 1, 'sort': 'efdes'},
    "searchTaxLaws": {'query': '법인세법', 'page': 1, 'display': 5, 'tax_only': True},
    "searchTaxRelatedLaws": {'law_name': '법인세법', 'response_type': 'JSON', 'page': 1, 'display': 5},
    "searchTaxTerms": {'query': '부가가치세', 'page': 1, 'display': 5, 'response_type': 'JSON'},
    "searchTreaties": {'query': '이중과세', 'page': 1, 'display': 5},
    "validateBusinessRegistration": {'businesses': [{'b_no': '0000000000', 'start_dt': '20000101', 'p_nm': 'fixture-name'}]},
}
LOCAL = {"getTaxLawCatalog", "getNtsAssetValueEndpoints"}
SINGLE = {"getBusinessRegistrationStatus", "validateBusinessRegistration",
          "getTaxLawEffectiveArticle", "searchTaxLawArticleHistory", "searchTaxLawHistory"}
HEADERS = {"Authorization": "Bearer local-monitor-fixture"}


def exercise(monkeypatch, main):
    for name in ("DART_API_KEY", "FSC_FIN_SERVICE_KEY", "FSC_SERVICE_KEY", "KRX_API_KEY",
                 "LAW_OC", "NTS_SERVICE_KEY", "NTS_ASSET_VALUE_SERVICE_KEY", "REB_API_KEY", "BOK_API_KEY"):
        monkeypatch.setattr(main, name, "fixture-key")
    for kind in ("STOCK_INFO", "DAILY_PRICE"):
        monkeypatch.setattr(main, f"KRX_KOSPI_{kind}_API_URL", "https://krx.invalid/test")
    monkeypatch.setenv("KCPA_MONITOR_TOKEN", "local-monitor-fixture")
    monkeypatch.setattr(upstream, "sleep", lambda seconds: None)
    main.load_corp_codes.cache_clear()
    observed = []

    def outage(session, request, **kwargs):
        observed.append(request.method)
        response = requests.Response()
        response.status_code = 503
        response._content, response._content_consumed = b"fixture-body", True
        response.url, response.request = request.url, request
        return response

    monkeypatch.setattr(requests.Session, "send", outage)
    with TestClient(main.app, base_url="http://localhost") as client:
        def stats():
            resp = client.get("/health/upstreams", headers=HEADERS)
            assert resp.status_code == 200
            return resp.json()

        assert set(CASES) == {s["name"] for s in mcp_bridge.TOOL_SPECS}
        before = stats()
        results = {}
        for index, (name, args) in enumerate(CASES.items(), 1):
            observed.clear()
            rpc = {"jsonrpc": "2.0", "id": index, "method": "tools/call",
                   "params": {"name": name, "arguments": args}}
            response = client.post("/mcp", headers={"Accept": "application/json, text/event-stream"}, json=rpc)
            result = response.json()["result"]
            assert not any(word in response.text for word in ("fixture-key", "fixture-name", "fixture-body")), name
            results[name] = dict(attempts=len(observed), mcp_error=result.get("isError", False))
            if name == "getKrxDailyPrice":
                days = result["structuredContent"]["api_status"]
                assert len(days) == 3 and all(item["status"] == "error" for item in days)
        after = stats()
    assert not any(v in json.dumps(after) for v in ["fixture-", "0000000000", "http://", "https://"])
    for name, row in results.items():
        prev, cur = before["lookups"][name], after["lookups"][name]
        row.update(retries=cur["retries"] - prev["retries"], http=cur["last_http_status"],
                   partial=cur["partial"] - prev["partial"])
        assert cur["requests"] - prev["requests"] == 1, (name, row)
        assert cur["attempts"] - prev["attempts"] == row["attempts"], (name, row)
        expected = 0 if name in LOCAL else 1 if name in SINGLE else 5 if name == "getKrxDailyPrice" else 3
        assert row["attempts"] == expected, (name, row)
        assert row["retries"] == (0 if name in LOCAL | SINGLE else 2), (name, row)
        assert row["mcp_error"] == (name not in LOCAL | {"getKrxDailyPrice"}), (name, row)
        assert row["partial"] == int(name == "getKrxDailyPrice"), (name, row)
    assert all(m["requests"] > before["providers"][p]["requests"] for p, m in after["providers"].items())
    return results, after


def test_outage_matrix(monkeypatch, local_server):
    exercise(monkeypatch, local_server)
