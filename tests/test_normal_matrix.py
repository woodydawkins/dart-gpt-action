"""Run all registered tools against deterministic successful transport fixtures.
This checks application contracts, not the availability of public data sources.
"""
import io
import json
from urllib.parse import urlsplit, parse_qsl
from zipfile import ZipFile

from fastapi.testclient import TestClient
import requests

from mcp_bridge import TOOL_SPECS
from test_outage_matrix import CASES, LOCAL
from test_tax_history import record, xml_response


def law_payload(path, params):
    query = params.get("query", "법인세법").strip('"')
    target = params.get("target")
    if path.endswith("lsTrmInfoR.do"):
        count = len(params["trmSeqs"].split(","))
        head = '<input id="dicClsCd" value="011402"><h3 class="h_dic">법령정의사전</h3>'
        row = '<dl class="dic"><input id="lsTrmTitle" value="임시용어"><dd>뜻</dd><dd class="b1">출처</dd></dl>'
        return (head + row*count).encode()
    if target == "lsJoHstInf":
        row = record()
        row.pop("조문링크")
        return xml_response([row], 1, 1)["data"]["text"].encode()
    if target == "lsRlt":
        return {"lsRltSearch": {"검색결과개수": 1, "법령": {"기준법령명": query,
                "기준법령ID": "001563" if query == "법인세법" else "001706",
                "관련법령": [{"관련법령명": "시행령", "관련법령ID": "003608"}]}}}
    if path.endswith("lawSearch.do"):
        row = record()
        row.pop("조문링크")
        if query == "민법":
            row.update(법령ID="001706", 법령명한글=query)
        if target in {"law", "eflaw"}:
            return {"LawSearch": {"page": 1, "totalCnt": 1, "law": [row]}}
        return {"Search": {"totalCnt": 1, "page": 1, "item": [{"id": "1", "title": "모의 검색"}]}}
    if target == "thdCmp":
        return {"ThdCmpLawXService": {"기본정보": {"법령ID": "001563"},
                "인용조문삼단비교": {"법률조문": [{"조번호": "0055", "조제목": "조문", "조내용": "모의"}]}}}
    if target in {"eflaw", "law"}:
        return {"법령": {"기본정보": dict(법령명_한글="법인세법", 법령ID="001563",
                         공포일자="20251223", 공포번호="21217", 시행일자="20260101"),
                       "조문": {"조문단위": dict(조문여부="조문", 조문번호="55",
                                            조문시행일자="20260101", 조문내용="본문")}}}
    detail = {"prec": ("PrecService", "판례정보일련번호", "판례내용"),
              "ttSpecialDecc": ("SpecialDeccService", "특별행정심판재결례일련번호", "이유"),
              "expc": ("ExpcService", "법령해석례일련번호", "회답")}
    if target in detail:
        key, field, text = detail[target]
        return {key: {field: params.get("ID"), text: "모의 본문"}}
    return {"document": {"id": "1", "content": "모의 본문"}}


def fixture(request):
    url = urlsplit(request.url)
    params = dict(parse_qsl(url.query))
    if url.hostname == "www.law.go.kr":
        return law_payload(url.path, params)
    if url.hostname == "opendart.fss.or.kr":
        if url.path.endswith("corpCode.xml"):
            out = io.BytesIO()
            with ZipFile(out, "w") as z:
                z.writestr("CORPCODE.xml", "<result><list><corp_code>00126380</corp_code>"
                           "<corp_name>삼성전자</corp_name><stock_code>005930</stock_code></list></result>")
            return out.getvalue()
        return {"status": "000", "list": [{"account_nm": "매출액", "thstrm_amount": "100",
                          "corp_name": "삼성전자", "rcept_no": "20250311000000"}]}
    if url.hostname == "krx.invalid":
        return {"OutBlock_1": [{"ISU_SRT_CD": "005930", "ISU_ABBRV": "삼성전자", "TDD_CLSPRC": "100"}]}
    if url.hostname == "apis.data.go.kr":
        row = {"crno": "0000000000000", "corpNm": "삼성전자(주)", "bizYear": "2024",
               "basDt": "20241231", "acntNm": "자산", "crtmAcitAmt": "100"}
        return {"response": {"header": {"resultCode": "00"}, "body": {
                "totalCount": 1, "numOfRows": 5, "pageNo": 1, "items": {"item": [row]}}}}
    if url.hostname == "api.odcloud.kr":
        return {"status_code": "OK", "data": [{"b_no": "0000000000", "valid": "02"}]}
    return {"data": [{"value": "100", "name": "모의 지표"}]}


def exercise_normal(monkeypatch, app):
    for name in ("DART_API_KEY", "FSC_FIN_SERVICE_KEY", "FSC_SERVICE_KEY", "KRX_API_KEY",
                 "LAW_OC", "NTS_SERVICE_KEY", "NTS_ASSET_VALUE_SERVICE_KEY", "REB_API_KEY", "BOK_API_KEY"):
        monkeypatch.setattr(app, name, "fixture-key")
    for kind in ("STOCK_INFO", "DAILY_PRICE"):
        monkeypatch.setattr(app, f"KRX_KOSPI_{kind}_API_URL", "https://krx.invalid/test")
    sent = []

    def send(session, request, **kwargs):
        sent.append(request.method)
        obj = fixture(request)
        res = requests.Response()
        res.request, res.url, res.status_code = request, request.url, 200
        res._content = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
        res._content_consumed = True
        res.encoding = "utf-8"
        return res

    app.load_corp_codes.cache_clear()
    monkeypatch.setattr(requests.Session, "send", send)
    monkeypatch.setenv("NO_PROXY", "*")
    monkeypatch.setenv("no_proxy", "*")
    if hasattr(app.app.state, "network"):
        app.app.state.network.phases = True
    results = {}
    with TestClient(app.app, base_url="http://localhost") as client:
        assert set(CASES) == {s["name"] for s in TOOL_SPECS}
        for n, (name, args) in enumerate(CASES.items(), 1):
            sent.clear()
            rpc = {"jsonrpc": "2.0", "id": n, "method": "tools/call",
                   "params": {"name": name, "arguments": args}}
            result = client.post("/mcp", headers={"Accept": "application/json, text/event-stream"},
                                 json=rpc).json()["result"]
            results[name] = {"result": result, "sent": list(sent)}
    return results


def test_success_contracts(monkeypatch, local_server):
    rows = exercise_normal(monkeypatch, local_server)
    failures = {k: v["result"]["content"][0]["text"][:120] for k, v in rows.items()
                if v["result"].get("isError")}
    assert not failures, failures
    assert len(rows) == 52
    for k, entry in rows.items():
        assert isinstance(entry["result"]["structuredContent"], dict), k
        if k in LOCAL:
            assert not entry["sent"]
        if k in {"getBusinessRegistrationStatus", "validateBusinessRegistration"}:
            assert entry["sent"] == ["POST"]
    data = {k: v["result"]["structuredContent"] for k, v in rows.items()}
    assert data["searchCompany"]["best_company"]["stock_code"] == "005930"
    assert data["getTaxLawEffectiveArticle"]["selected_law"]["law_id"] == "001563"
    assert data["searchLaw"]["best_law"]["law_id"] == "001706"
    assert data["searchKrxStock"]["best_stock"]["stock_code"] == "005930"
    assert data["getFscCompanyOverview"]["companies"][0]["company_name"] == "삼성전자(주)"
