"""Offline checks for law identity, edition pages, article XML and dated selection."""
import copy

import pytest
from fastapi import HTTPException

import main
import tax_history as history


NAME = "부가가치세법 시행령"
OLD = "부가가치세법시행령"
ID = "003666"


def identify(monkeypatch, ident=ID):
    monkeypatch.setattr(main, "search_law_items", lambda **kw: [{"law_name": NAME, "law_id": ident}])


def edition(title=OLD, mst="67029", when="20050318"):
    return dict(법령ID=ID, 법령일련번호=mst, 법령명한글=title, 공포번호="18740",
                공포일자=when, 시행일자=when, 현행연혁코드="연혁")


def packet(laws, total=None, page=1):
    return {"data": {"LawSearch": {"law": laws, "page": page,
                                   "totalCnt": len(laws) if total is None else total}}}


@pytest.mark.parametrize("name, ident, alias", [
    (NAME, ID, OLD), ("법인세법 시행령", "003608", "법인세법시행령")])
def test_verified_names(name, ident, alias):
    assert history.same_law(name, ident, name, ident)
    assert history.same_law(alias, ident, name, ident)
    assert not history.same_law(alias, "003609", name, ident)


@pytest.mark.parametrize("title, ident", [
    (OLD, "003608"), (OLD, ""), (NAME, "0003666"), ("부가가치세법", ID),
    ("부가가치세법시행규칙", ID), ("부가가치세법·시행령", ID), ("부가가치세법  시행령", ID)])
def test_unapproved_variants(title, ident):
    with pytest.raises(HTTPException):
        history._record(dict(edition(title), 법령ID=ident), NAME, ID)


def test_original_title_remains():
    row = edition()
    saved = row.copy()
    item = history._record(row, NAME, ID)
    assert row == saved
    assert item["법령명한글"] == NAME and item["원천법령명"] == OLD


def test_wrong_resolved_id_stops_before_search(monkeypatch):
    identify(monkeypatch, "003608")
    monkeypatch.setattr(main, "call_law_search_target", lambda **kw: pytest.fail("unexpected search"))
    with pytest.raises(HTTPException):
        main._select_dated_tax_law(NAME, "20051229")


def test_188_across_pages(monkeypatch):
    identify(monkeypatch)
    rows = [edition(NAME if i < 121 else OLD, str(i+1)) for i in range(188)]

    def search(**kw):
        assert kw["extra_params"]["LID"] == ID
        p = kw["page"]
        return packet(rows[(p-1)*100:p*100], 188, p)

    monkeypatch.setattr(main, "call_law_search_target", search)
    all_rows = []
    for p in (1, 2):
        result = history.editions(main, NAME, 100, p, "efdes", "JSON")
        all_rows.extend(result["normalized"]["items"])
    assert len(all_rows) == len({r["법령일련번호"] for r in all_rows}) == 188
    assert sum(r.get("원천법령명") == OLD for r in all_rows) == 67


def test_xml_source_nested_spelling():
    xml = ("<LawService><target>lsJoHstInf</target><totalCnt>1</totalCnt>"
           "<법령ID>003666</법령ID><법령명한글>부가가치세법시행령</법령명한글>"
           "<law><법령정보><법령명한글>부가가치세법 시행령</법령명한글>"
           "<법령일련번호>191565</법령일련번호><공포일자>20170207</공포일자>"
           "<공포번호>27838</공포번호><시행일자>20170207</시행일자></법령정보>"
           "<조문정보><조문번호>006100</조문번호><조문변경일>20170401</조문변경일>"
           "</조문정보></law></LawService>")
    rows, count, _ = history._article_page({"text": xml}, NAME, ID)
    item = history._record(rows[0], NAME, ID, "006100")
    assert count == 1 and item["조문변경일"] != item["시행일자"] and item["원천법령명"] == OLD
    with pytest.raises(HTTPException):
        history._article_page({"text": xml.replace(NAME, "법인세법 시행령")}, NAME, ID)


def select(monkeypatch, rows, day):
    identify(monkeypatch)

    def lookup(**kw):
        assert kw["query"] == NAME
        assert kw["extra_params"] == {"LID": ID, "nw": "1,2,3", "efYd": "19000101~"+day}
        return packet(rows)

    monkeypatch.setattr(main, "call_law_search_target", lookup)
    return main._select_dated_tax_law(NAME, day)


@pytest.mark.parametrize("day,mst", [("20051229","67029"), ("20051230","72558")])
def test_dated_boundary(monkeypatch, day, mst):
    source = [edition(NAME, "72558", "20051230"), edition()]
    original = copy.deepcopy(source)
    picked = select(monkeypatch, source, day)
    assert picked["mst"] == mst and picked["law_name"] == NAME
    assert source == original
    if day == "20051229":
        assert picked["raw"]["법령명한글"] == OLD


@pytest.mark.parametrize("other", [
    dict(edition(), 법령ID="003608"), edition("부가가치세법 시행규칙"), edition(),
    edition(OLD, "67030"), dict(edition(), 시행일자="20051301")])
def test_ambiguous_dated_candidate(monkeypatch, other):
    with pytest.raises(HTTPException) as exc:
        select(monkeypatch, [edition(), other], "20051229")
    assert exc.value.status_code == 502


def body():
    return {"data": {"법령": {
        "기본정보": dict(법령명_한글=OLD, 법령ID=ID, 공포일자="20050318", 공포번호="18740", 시행일자="20050318"),
        "조문": {"조문단위": dict(조문여부="조문", 조문번호="61", 조문시행일자="20050318", 조문내용="본문")}
    }}}


@pytest.mark.parametrize("name", [OLD, NAME])
def test_dated_metadata(monkeypatch, name):
    picked = select(monkeypatch, [edition()], "20051229")
    detail = body()
    detail["data"]["법령"]["기본정보"]["법령명_한글"] = name
    main._validate_dated_tax_article(detail, picked, "006100", "20051229")


@pytest.mark.parametrize("key,value", [
    ("법령ID","003608"), ("법령명_한글","부가가치세법"), ("공포번호","100"),
    ("공포일자","20050319"), ("시행일자","20051230")])
def test_dated_metadata_guard(monkeypatch, key, value):
    picked = select(monkeypatch, [edition()], "20051229")
    detail = body()
    detail["data"]["법령"]["기본정보"][key] = value
    with pytest.raises(HTTPException):
        main._validate_dated_tax_article(detail, picked, "006100", "20051229")


def test_unrelated_law_unchanged(monkeypatch):
    def search(**kw):
        assert kw["query"] == '"소득세법"' and "LID" not in kw["extra_params"]
        return packet([dict(edition("소득세법"), 법령ID="001565")])

    monkeypatch.setattr(main, "call_law_search_target", search)
    assert main._select_dated_tax_law("소득세법", "20250101")["law_name"] == "소득세법"
