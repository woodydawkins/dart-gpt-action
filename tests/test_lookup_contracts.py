from types import SimpleNamespace

from fastapi import HTTPException
from fastapi.testclient import TestClient
import pytest

import main
import lookup_checks as checks
import lookup_runtime as runtime


@pytest.fixture
def http():
    return TestClient(main.app, base_url="http://localhost")


@pytest.mark.parametrize("root,key", [
    ("Expc", "expc"), ("CgmExpc", "cgmExpc"), ("Decc", "decc"), ("licBylSearch", "licbyl")
])
def test_single_result_and_counts(root, key):
    data = {root: {"totalCnt": "17", "page": "2", key: {"id": "1", "법령해석례일련번호": "344569",
            "회신기관명": "법제처", "질의기관명": "민원인", "안건번호": "26-0684"}}}
    result = main.normalize_generic_legal_search_response(data)
    assert (result["total_count"], result["page"], result["count"]) == ("17", "2", 1)
    assert result["items"][0]["id"] == "344569"
    assert result["items"][0]["court_or_authority"] == "법제처"


@pytest.mark.parametrize("kind", [1, 2])
def test_compare(monkeypatch, http, kind):
    def lookup(**kwargs):
        assert kwargs["target"] == "thdCmp"
        assert kwargs["extra_params"] == {"MST": "280349", "knd": kind}
        key, group = (("ThdCmpLawXService", "인용조문삼단비교") if kind == 1
                      else ("LspttnThdCmpLawXService", "위임조문삼단비교"))
        article = {"조번호": "0055", "조제목": "제55조" if kind == 1 else "", "조내용": "자료"}
        return {"data": {key: {"기본정보": {"법령명": "법인세법"}, group: {"법률조문": article}}}}
    monkeypatch.setattr(main, "call_law_service_target", lookup)
    params = {"law_name": "법인세법", "mst": "280349"}
    if kind != 1:
        params["knd"] = kind
    out = http.get("/tax/laws/three-way-compare", params=params)
    assert out.status_code == 200 and out.json()["three_way_compare"]["data"]
    assert (out.json()["three_way_compare"].get("detail_status") == "REFERENCES_ONLY") == (kind == 2)


def test_compare_empty(monkeypatch, http):
    monkeypatch.setattr(main, "call_law_service_target", lambda **kw: {"data": {}})
    assert http.get("/tax/laws/three-way-compare", params={"law_name": "법인세법", "mst": "1"}).status_code == 502


@pytest.mark.parametrize("endpoint", ["law", "tax"])
def test_related(monkeypatch, http, endpoint):
    rows = [{"id": str(i), "관련법령ID": "00"+str(i), "관련법령명": "연관"+str(i)} for i in (1, 2)]
    def lookup(**kwargs):
        assert kwargs["target"] == "lsRlt"
        return {"data": {"lsRltSearch": {"검색결과개수": "1", "법령": {
            "기준법령명": "법인세법", "기준법령ID": "001563", "관련법령": rows}}}}
    monkeypatch.setattr(main, "call_law_search_target", lookup)
    params = {"law_name": "법인세법", "page": 2, "display": 1}
    path = "/"+endpoint+"/related-laws/search"
    n = http.get(path, params=params).json()["normalized"]
    assert (n["total_count"], n["count"], n["items"][0]["id"]) == (2, 1, "002")
    assert http.get(path, params=dict(params,law_id="wrong")).status_code == 502


def test_one_relation():
    base = {"기준법령명": "상법", "기준법령ID": "1", "관련법령": {"관련법령ID": "9", "관련법령명": "가"}}
    assert checks.related_rows({"lsRltSearch":{"법령":base}}, "상법", None, 1, 10)["count"] == 1


@pytest.mark.parametrize("endpoint", ["law", "tax"])
def test_term_by_name(monkeypatch, http, endpoint):
    def lookup(**kwargs):
        assert kwargs["extra_params"] == {"query":"경과실"}
        assert kwargs["target"] == "lstrm"
        return {"data":{"법령용어정의":"사전 내용"}}
    monkeypatch.setattr(main, "call_law_service_target", lookup)
    resp = http.get("/"+endpoint+"/terms/detail", params={"query": "경과실"})
    assert resp.json()["detail"]["data"]["법령용어정의"]


@pytest.mark.parametrize("value", ["0", "2,2", "3&x=1", "-4", "test", ",", "1,"])
def test_term_input(value):
    with pytest.raises(ValueError):
        checks.term_url(value)


def test_term_members_and_sources(monkeypatch, http):
    head = '<input id="dicClsCd" value="011402"><h3 class="h_dic">법령정의사전</h3>'
    item = '<dl class="dic"><input id="lsTrmTitle" value="경과실"><dd>뜻</dd><dd class="b1">출처</dd></dl>'
    content = (head+2*item).encode()
    def get(url, **kwargs):
        assert "trmSeqs=4,5&mobile=" in url
        assert kwargs["allow_redirects"] is False
        return SimpleNamespace(content=content, status_code=200)
    monkeypatch.setattr(runtime.requests, "get", get)
    out = http.get("/law/terms/detail", params={"term_id":"4,5", "query":"경과실"})
    assert len(out.json()["detail"]["data"]["entries"]) == 2
    with pytest.raises(ValueError):
        checks.read_term_page(head+item, "4,5")
    with pytest.raises(ValueError):
        checks.read_term_page(head+item, "4", "과실")


def test_preserve_financial_rows_and_flag_collisions():
    row = dict(fs_div="CFS", sj_div="IS", account_nm="순손익", thstrm_nm="제56기", thstrm_amount="100")
    accounts = [row, row.copy(), dict(row, fs_div="OFS"), dict(row, thstrm_nm="제55기")]
    collision, = checks.account_collisions(accounts)
    assert collision["indices"] == [0,1] and collision["status"] == "HOLD"
    assert len(accounts) == 4


@pytest.mark.parametrize("bad", ["total", "size", "repeat", "page", "short", "limit", "error", None])
def test_collect_periods(bad):
    def fetch(params):
        n = params["pageNo"]
        meta = {"page_no":n,"num_of_rows":1, "total_count":11 if bad == "limit" else 2, "result_code":"00"}
        if n == 2:
            meta.update({"total":{"total_count":1}, "size":{"num_of_rows":2}, "page":{"page_no":1},
                         "error":{"result_code":"99"}}.get(bad, {}))
        value = 1 if bad=="repeat" else n
        return (meta, [] if bad=="short" else [value]), {"fallback_used":False}
    args = (fetch, {"pageNo":1}, "pageNo", lambda d:d[0], lambda d:d[1], True)
    if bad:
        with pytest.raises(HTTPException):
            runtime.collect_financials(*args)
    else:
        _, status, rows = runtime.collect_financials(*args)
        assert status["pages_read"] == 2 and rows == [1,2]


def test_conflicting_editions(monkeypatch, http):
    rows = [{"법령ID":"001563","법령명한글":"법인세법","법령일련번호":str(i),
             "공포일자":"20241231","시행일자":"20250101","공포번호":str(j)}
            for i,j in [(267551,20613),(267533,20609)]]
    def lookup(**kwargs):
        return {"data":{"LawSearch":{"totalCnt":2, "page":1, "law":rows}}}
    monkeypatch.setattr(main, "call_law_search_target", lookup)
    monkeypatch.setattr(main,"call_law_service_target",lambda **kw:pytest.fail("ambiguous selection"))
    params = {"law_name":"법인세법","article_no":"55","effective_date":"20250101"}
    out = http.get("/tax/laws/effective-article", params=params).json()
    assert out["status"] == "HOLD" and out["detail"] is None and out["selected_law"] is None
    assert {x["mst"] for x in out["candidates"]} == {"267551","267533"}


@pytest.mark.parametrize("target,data,expected", [
    ("expc", {"Law":"일치하는 법령해석례가 없습니다."}, "HOLD"),
    ("prec", {"text":'<iframe src="unused"></iframe>'}, "LINK_ONLY"),
    ("prec", {"PrecService":{"판례내용":"본문", "판례정보일련번호":"2"}}, "HOLD"),
    ("prec", {"PrecService":{"판례내용":"본문", "판례정보일련번호":"1"}}, None),
    ("ttSpecialDecc", {"SpecialDeccService":{"특별행정심판재결례일련번호":"1","이유":"내용"}}, "CHECK_SEARCH"),
    ("thdCmp", {"text":'<IFRAME src="unused"></IFRAME>'}, "LINK_ONLY"),
])
def test_content_contract(target, data, expected):
    assert runtime.detail_flags(target, data, "1").get("detail_status") == expected


@pytest.mark.parametrize("article,branch", [("55","00"),("제55조의2","02"),("55-2","02"),("55-4",None)])
def test_three_way_exact_article(http, monkeypatch, article, branch):
    rows = [{"조번호":"0055","조가지번호":"00","조제목":"","조내용":"제2절 세액의 계산"},
            {"조번호":"0055","조가지번호":"00","조제목":"세율","조내용":"본문","시행령조문목록":{"a":1}},
            {"조번호":"0055","조가지번호":"02","조제목":"특례","조내용":"별문","시행령조문목록":{"b":2}}]
    raw = {"data":{"ThdCmpLawXService":{"기본정보":{"법령ID":"001563"},
                                      "인용조문삼단비교":{"법률조문":rows}}}}
    monkeypatch.setattr(main,"call_law_service_target",lambda **kwargs:raw)
    params = {"law_name":"법인세법", "law_id":"001563", "article_no":article}
    out = http.get("/tax/laws/three-way-compare",params=params)
    if branch is None:
        assert out.status_code == 404
    else:
        detail = out.json()["three_way_compare"]
        selected, = detail["data"]["ThdCmpLawXService"]["인용조문삼단비교"]["법률조문"]
        assert selected["조가지번호"] == branch and selected["조제목"] and selected["시행령조문목록"]
        assert detail["article_filter"] == "0055"+branch
    assert len(rows) == 3


@pytest.mark.parametrize("payload", [{}, {"ThdCmpLawXService":{}},
    {"ThdCmpLawXService":{"기본정보":{"법령ID":"2"},"인용조문삼단비교":{"법률조문":[{}]}}}])
def test_bad_comparison(payload):
    with pytest.raises(HTTPException):
        runtime.comparison_detail({"data":payload},1,None,"1")


@pytest.mark.parametrize("endpoint", ["law", "tax"])
def test_exact_phrase_resolves_dictionary_id(http, monkeypatch, endpoint):
    title = "대통령령으로 정하는 부가가치세 신고"
    def search(**kw):
        assert kw["query"] == title and kw["target"] == "lstrm"
        return {"normalized":main.normalize_generic_legal_search_response({
            "LsTrmSearch":{"totalCnt":"1","page":"1","lstrm":{
                "법령용어명":title,"id":"1","법령용어ID":"5582386"}}})}
    def fetch(url, **kwargs):
        assert "trmSeqs=5582386&mobile=" in url
        doc = ('<input id="dicClsCd" value="011402"><h3 class="h_dic">법령정의사전</h3>'
               f'<dl class="dic"><input id="lsTrmTitle" value="{title}"><dd>신고의 정의</dd></dl>')
        return SimpleNamespace(content=doc.encode(),status_code=200)
    monkeypatch.setattr(main, "call_law_service_target", lambda **kw: {"data":{"Law":"일치하는 용어 없음"}})
    monkeypatch.setattr(main, "call_law_search_target", search)
    monkeypatch.setattr(runtime.requests,"get",fetch)
    out = http.get(f"/{endpoint}/terms/detail", params={"query":title}).json()
    assert out["detail"]["lookup_method"] == "exact_term_search"
    assert out["detail"]["data"]["entries"][0]["term"] == title
    assert out["selected_item"]["id"] == "5582386"


@pytest.mark.parametrize("number,repeat,title,ident", [(2,1,"용어","4"),(2,2,"용어","4"),
                                                       (1,1,"유사용어","4"),(1,1,"용어","")])
def test_never_pick_an_approximate_or_incomplete_result(number, repeat, title, ident):
    row = {"id":"1","title":title, "raw":{"법령용어명":title, "법령용어ID":ident}}
    api = SimpleNamespace(call_law_search_target=lambda **kw: {
        "normalized":{"page":"1","total_count":number,"items":[row]*repeat}})
    assert not runtime._exact_term_id(api,"용어")
