"""Synthetic MOLEG responses. Never contact the external service in unit tests."""
import copy
from fastapi.testclient import TestClient
import pytest
import main


def record(mst="100001", date="20251223", jo="005500"):
    return {"법령ID": "001563", "법령명한글": "법인세법", "법령일련번호": mst, "공포번호": "21217",
            "공포일자": date, "시행일자": "20260101", "조문번호": jo, "조문변경일": date,
            "조문링크": "/example?OC=never-return", "현행연혁코드": "연혁"}


@pytest.fixture(scope="module")
def http():
    with TestClient(main.app, base_url="http://localhost") as client:
        yield client


@pytest.fixture
def app(monkeypatch, http):
    state = {"ids": [{"law_id": "003608", "law_name": "법인세법 시행령"},
                     {"law_id": "001563", "law_name": "법인세법"}],
             "rows": [record(), record("100002", "20241022")], "called": []}
    monkeypatch.setattr(main, "search_law_items", lambda **kw: state["ids"])

    def service(**kw):
        state["called"].append(kw)
        params = kw["extra_params"]
        assert kw["target"] == "lsJoHstInf" and kw["item_id"] == "001563"
        assert set(params) == {"JO", "display", "page"}
        n = params["page"]
        rows = state["rows"]
        return xml_response(rows[(n-1)*100:n*100], state.get("total", len(rows)), n)

    def search(**kw):
        state["called"].append(kw)
        assert kw["target"] == "eflaw" and kw["extra_params"] == {"LID": "001563", "nw": "1,3"}
        return {"data": {"LawSearch": {"law": state["rows"], "totalCnt": "2", "page": 1}}}

    monkeypatch.setattr(main, "call_law_service_target", service)
    monkeypatch.setattr(main, "call_law_search_target", search)
    state["client"] = http
    return state


def get(app, endpoint="article-history", **params):
    if endpoint == "article-history":
        params.setdefault("article_no", "55")
    return app["client"].get("/tax/laws/" + endpoint, params={"law_name": "법인세법", **params})


def test_editions(app):
    result = get(app, "history")
    assert result.status_code == 200 and result.json()["normalized"]["total_count"] == 2
    assert "never-return" not in result.text


def test_changes(app):
    result = get(app, start_date="20251223", end_date="20251223")
    assert result.status_code == 200 and result.json()["jo"] == "005500"
    assert result.json()["normalized"]["total_count"] == 1 and "never-return" not in result.text
    assert app["called"][0]["extra_params"]["JO"] == "005500"


@pytest.mark.parametrize("params", [{"start_date": "20250101"}, {"end_date": "20250101"}])
def test_open_date_bound(app, params):
    assert get(app, **params).json()["normalized"]["total_count"] == 1


def test_branch(app):
    app["rows"] = [record(jo="제55조의2")]
    assert get(app, article_no="55-2").json()["jo"] == "005502"


def test_article_required(app):
    r = app["client"].get("/tax/laws/article-history", params={"law_name": "법인세법"})
    assert r.json()["status"] == "NEED_ARTICLE" and not app["called"]


@pytest.mark.parametrize("params", [
    {"start_date": "20250229"}, {"end_date": "xyz"},
    {"start_date": "20250101", "end_date": "20240101"}, {"article_no": "0"},
    {"article_no": "55-0"}, {"article_no": "55-120"}, {"article_no": "10000"},
    {"article_no": "55-"}, {"display": 101}, {"page": 0},
])
def test_bad_inputs(app, params):
    assert get(app, **params).status_code in (400, 422) and not app["called"]


@pytest.mark.parametrize("field,value", [
    ("법령명한글", "법인세법 시행령"), ("법령ID", "003608"), ("법령일련번호", ""),
    ("시행일자", "20250231"), ("조문번호", "005502"), ("조문변경일", "invalid"),
])
def test_mismatch(app, field, value):
    app["rows"][0][field] = value
    assert get(app).status_code == 502


def test_different_ids(app):
    app["ids"].append({"law_id": "004321", "law_name": "법인세법"})
    assert get(app).status_code == 422 and not app["called"]


def test_missing_page(app):
    app["total"] = 5
    assert get(app).status_code == 502


def test_duplicate(app):
    app["rows"].append(copy.deepcopy(app["rows"][0]))
    assert get(app).status_code == 502


def test_more_than_one_page(app):
    app["rows"] = [record(str(100+i)) for i in range(101)]
    result = get(app, display=10, page=11).json()
    assert len(app["called"]) == 2 and len(result["normalized"]["items"]) == 1


def test_no_matching_dates(app):
    assert get(app, end_date="19991231").json()["normalized"]["items"] == []


def test_upstream_error_is_not_a_zero(app, monkeypatch):
    def fail(**kw):
        raise main.HTTPException(502, "OC=never-return")
    monkeypatch.setattr(main, "call_law_service_target", fail)
    r = get(app)
    assert r.status_code == 502 and "never-return" not in r.text


def test_mcp_dispatch(app):
    for name, args in [("searchTaxLawHistory", {}), ("searchTaxLawArticleHistory", {"article_no": "55"})]:
        r = app["client"].post("/mcp", headers={"Accept": "application/json, text/event-stream"},
            json={"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                  "params": {"name": name, "arguments": {"law_name": "법인세법", **args}}})
        result = r.json()["result"]
        assert result["isError"] is False and "never-return" not in str(result)
        assert result["structuredContent"]["normalized"]["total_count"] == 2



def test_connection_timeout_one_retry_only(monkeypatch):
    import tax_history
    calls = []
    response = main.requests.Response()
    response.status_code = 200
    def flaky(url, **kw):
        calls.append(kw["timeout"])
        if len(calls) == 1:
            raise main.requests.ConnectTimeout()
        return response
    monkeypatch.setattr(main.requests, "get", flaky)
    assert tax_history._lookup(main.call_law_api, url="https://example.invalid/", params={}) is response
    assert calls == [(5, 30)] * 2 and not tax_history.in_lookup.get()
    assert main.call_law_api("https://example.invalid/", {}) is response
    assert calls[-1] == 30


@pytest.mark.parametrize("exception,count,status", [
    (main.requests.ConnectTimeout, 2, 504),
    (main.requests.ReadTimeout, 1, 502),
    (main.requests.HTTPError, 1, 502),
])
def test_unavailable_is_not_empty(monkeypatch, exception, count, status):
    import tax_history
    calls = []
    def unavailable(url, **kw):
        calls.append(kw["timeout"])
        raise exception("OC=private-sample")
    monkeypatch.setattr(main.requests, "get", unavailable)
    with pytest.raises(main.HTTPException) as err:
        tax_history._lookup(main.call_law_api, url="https://example.invalid/", params={})
    assert err.value.status_code == status and "private-sample" not in err.value.detail
    assert len(calls) == count and not tax_history.in_lookup.get()


def xml_response(rows, total, page):
    import xml.etree.ElementTree as ET
    root = ET.Element("LawService")
    for k, v in (("target", "lsJoHstInf"), ("법령ID", rows[0]["법령ID"] if rows else "001563"),
                 ("법령명한글", rows[0]["법령명한글"] if rows else "법인세법"), ("totalCnt", total), ("page", page)):
        ET.SubElement(root, k).text = str(v)
    for r in rows:
        item = ET.SubElement(root, "law")
        a = ET.SubElement(item, "법령정보")
        b = ET.SubElement(item, "조문정보")
        for k, v in r.items():
            if k not in ("법령ID", "법령명한글"):
                ET.SubElement(b if k.startswith("조문") else a, k).text = v
    return {"data": {"text": ET.tostring(root, encoding="unicode")}}


def test_siblings_are_one_event(app):
    result = get(app).json()
    assert result["source_count"] == result["source_total"] == 2
    assert result["normalized"]["items"][0]["조문번호"] == "005500"
    assert app["called"][0]["response_type"] == "XML"


def test_distinct_dates(app):
    result = get(app, start_date="20260101").json()
    assert result["normalized"]["total_count"] == 0 and result["date_field"] == "조문변경일"


@pytest.mark.parametrize("bad", ["<bad>", "<LawService/>", "<!DOCTYPE foo><foo/>"])
def test_bad_history_format(app, monkeypatch, bad):
    monkeypatch.setattr(main, "call_law_service_target", lambda **kwargs: {"data": {"text": bad}})
    assert get(app).status_code == 502


@pytest.mark.parametrize("tag", ["법령정보", "조문정보", "조문변경일"])
def test_broken_pair(app, monkeypatch, tag):
    import xml.etree.ElementTree as ET
    root = ET.fromstring(xml_response(app["rows"], 2, 1)["data"]["text"])
    hit = root.find(".//" + tag)
    hit.tag = "누락"
    monkeypatch.setattr(main, "call_law_service_target", lambda **kwargs:
                        {"data": {"text": ET.tostring(root, encoding="unicode")}})
    assert get(app).status_code == 502
