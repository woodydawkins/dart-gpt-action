"""Read-only MOLEG edition and article history. No caller credentials in output."""
import re
import xml.etree.ElementTree as ET
import requests
from contextvars import ContextVar
from datetime import datetime
from fastapi import HTTPException

# https://open.law.go.kr/LSO/openApi/guideResult.do?htmlName=lsEfYdListGuide
# https://open.law.go.kr/LSO/openApi/guideResult.do?htmlName=lsJoChgListGuide
EDITION = "eflaw"
ARTICLE = "lsJoHstInf"


def _require(ok, message, code=502):
    if not ok:
        raise HTTPException(code, message)


def _date(value, param=False):
    s = str(value or "").strip()
    if not param:
        s = re.sub(r"[.\-/\s]", "", s)
    try:
        if re.fullmatch(r"[0-9]{8}", s):
            datetime.strptime(s, "%Y%m%d")
            return s
    except ValueError:
        pass
    _require(False, "유효한 YYYYMMDD 날짜가 필요합니다.", 400 if param else 502)


# Request-local policy, including the preliminary exact-name search. Never
# replay an HTTP response, read timeout, parse failure or validation error.
in_lookup = ContextVar("tax_history_lookup", default=False)


class Unavailable(HTTPException):
    def __init__(self):
        super().__init__(504, "법제처 연결 시간 초과. 연혁은 미확인 상태입니다.")


def history_get(url, params):
    for attempt in range(2):
        try:
            return requests.get(url, params=params, timeout=(5, 30))
        except requests.ConnectTimeout:
            if attempt:
                raise Unavailable() from None


def _lookup(call, **kwargs):
    token = in_lookup.set(True)
    try:
        return call(**kwargs)
    except Unavailable:
        raise
    except (HTTPException, ValueError, TypeError, KeyError):
        # Upstream diagnostics and detail URLs may include OC or API keys.
        raise HTTPException(502, "법제처 연혁 서비스 응답을 확인할 수 없습니다. 자료 부재로 판단하지 마세요.") from None
    finally:
        in_lookup.reset(token)


# Explicit source spellings only. Never use the broad user-input alias
# normalizer to decide whether two official records are the same law.
HISTORICAL_NAMES = {
    "부가가치세법 시행령": ("003666", "부가가치세법시행령"),
    "법인세법 시행령": ("003608", "법인세법시행령"),
}


def same_law(title, raw_id, name, ident):
    value = str(raw_id or "")
    if not re.fullmatch(r"[0-9]{1,6}", value) or value.zfill(6) != ident:
        return False
    pair = HISTORICAL_NAMES.get(name)
    if pair is None:
        return bool(name) and title == name
    return ident == pair[0] and title in (name, pair[1])


def _identify(name, search):
    _require(bool(name), "법령명을 지정해 주세요.", 400)
    rows = _lookup(search, query=name, target="law", search=1, display=100, page=1, sort="lasc")
    exact = {str(x.get("law_id") or "") for x in rows if x.get("law_name") == name}
    _require(len(exact) == 1, "동명·미확인 법령입니다. 정식 명칭과 법령 ID를 확인하세요.", 422)
    ident = exact.pop()
    _require(re.fullmatch(r"[0-9]{1,6}", ident) and int(ident), "법령 ID 확인 필요")
    ident = ident.zfill(6)
    if name in HISTORICAL_NAMES:
        _require(ident == HISTORICAL_NAMES[name][0], "정식 법령명과 확인된 ID가 일치하지 않습니다.")
    return ident


def _integer(value):
    _require(re.fullmatch(r"[0-9]+", str(value)), "연혁 결과의 페이지·건수를 확인할 수 없습니다.")
    return int(value)


def _collect(data):
    """Walk only the response object. Recognize singleton and array records."""
    rows, totals, pages = [], set(), set()
    def visit(node):
        if isinstance(node, list):
            for item in node:
                visit(item)
        elif isinstance(node, dict):
            if "법령일련번호" in node or "조문변경일" in node:
                rows.append(node)
                return
            for k, v in node.items():
                if k in ("totalCnt", "totalCount", "총건수"):
                    totals.add(_integer(v))
                elif k in ("page", "pageNo"):
                    pages.add(_integer(v))
                elif isinstance(v, (list, dict)):
                    visit(v)
    visit(data)
    _require(len(totals) <= 1 and len(pages) <= 1, "연혁 페이지 정보가 상충합니다.")
    total = next(iter(totals), None)
    _require(rows or total == 0, "법제처 연혁 결과 구조를 확인할 수 없습니다.")
    return rows, total, next(iter(pages), None)


def _jo(value):
    raw = re.sub(r"\s+", "", str(value or ""))
    if re.fullmatch(r"[0-9]{6}", raw):
        return raw
    match = re.fullmatch(r"제?([0-9]{1,4})조?(?:[-의]([0-9]{1,2}))?", raw)
    _require(match, "조문번호 형식을 확인할 수 없습니다.")
    return f"{int(match[1]):04d}{int(match[2] or '0'):02d}"


def _record(raw, name, ident, jo=None):
    title = raw.get("법령명한글") or raw.get("법령명")
    _require(same_law(title, raw.get("법령ID"), name, ident),
             "연혁의 법령명 또는 ID가 일치하지 않습니다.")
    _require(re.fullmatch(r"[0-9]+", str(raw.get("법령일련번호") or "")), "연혁 판본 확인 필요")
    fields = ("법령ID", "법령일련번호", "현행연혁코드", "공포일자", "공포번호", "제개정구분명",
              "법령구분명", "소관부처명", "시행일자", "조문번호", "조문변경일", "변경사유")
    row = {k: raw[k] for k in fields if k in raw and isinstance(raw[k], (str, int))}
    row.update(법령명한글=name, 법령ID=ident)
    if title != name:
        row["원천법령명"] = title
    for k in ("시행일자", "공포일자"):
        row[k] = _date(row.get(k))
    if jo:
        _require(_jo(row.get("조문번호")) == jo, "본조 또는 가지조문이 일치하지 않습니다.")
        row["조문변경일"] = _date(row.get("조문변경일"))
    return row


def _reply(name, ident, items, total, page, display, sort, jo=None, **extra):
    target = ARTICLE if jo else EDITION
    return {
        "target": target, "query": name, "law_id": ident, "jo": jo,
        "page": page, "display": display, "sort": sort, "response_type": "JSON",
        "normalized": {"total_count": total, "page": page, "items": items},
        "data": {"LawSearch" if not jo else "ArticleHistory": {
            "totalCnt": total, "page": page, "law" if not jo else "article": items}},
        "note": "법령 판본과 조문 변경을 구별하고 실제 적용은 기준일 본문·부칙·적용례로 재검증하세요.",
        **extra,
    }


def editions(api, name, display, page, sort, response_type):
    ident = _identify(name, api.search_law_items)
    _require(sort in ("ddes", "dasc", "efdes", "efasc", "lasc", "ldes", "nasc", "ndes"),
             "법령 연혁 정렬 기준을 확인하세요.", 400)
    args = dict(target=EDITION, query=name, search=1, display=display, page=page,
                sort=sort, extra_params={"LID": ident, "nw": "1,3"})
    response = _lookup(api.call_law_search_target, **args, response_type="JSON")
    raw, total, received = _collect(response.get("data"))
    _require(total is not None and received == page and
             len(raw) == min(display, max(0, total-(page-1)*display)), "법령 연혁 페이지 또는 건수가 일치하지 않습니다.")
    items = [_record(r, name, ident) for r in raw]
    _require(all(r.get("현행연혁코드") != "시행예정" for r in items), "시행예정 판본이 혼입되었습니다.")
    _require(len({(r["법령일련번호"], r["시행일자"]) for r in items}) == len(items), "법령 연혁 중복")
    if response_type.upper() != "JSON":
        return _lookup(api.call_law_search_target, **args, response_type=response_type)
    return _reply(name, ident, items, total, page, display, sort, scope="현행·연혁")


def _article_page(data, name, ident):
    """The LawService parent identifies the law. Each law node is ONE event.
    Its sibling sections are metadata and article details, not separate rows.
    XML keeps leading zeros in IDs and article/branch numbers.
    """
    raw = data.get("text") if isinstance(data, dict) else None
    _require(isinstance(raw, str) and not re.search(r"<!DOCTYPE|<!ENTITY", raw, re.I),
             "조문 이력 XML 확인 필요")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        raise HTTPException(502, "조문 이력 XML을 해석할 수 없습니다.") from None
    _require(root.tag == "LawService" and root.findtext("target") == ARTICLE, "조문 이력 응답 종류 확인 필요")
    def field(node, key):
        found = node.findall(key)
        _require(len(found) == 1, "조문 변경 이력의 식별 필드 누락 또는 중복")
        return (found[0].text or "").strip()
    source_name = field(root, "법령명한글")
    _require(same_law(source_name, field(root, "법령ID"), name, ident),
             "조문 변경 이력의 법령 식별 정보 불일치")
    total = _integer(field(root, "totalCnt"))
    page = _integer(field(root, "page")) if root.find("page") is not None else None
    rows = []
    for node in root.findall("law"):
        _require(len(node.findall("법령정보")) == len(node.findall("조문정보")) == 1, "이력 행의 법령·조문 쌍 확인 필요")
        row = {"법령ID": ident, "법령명한글": source_name}
        for section, keys in (("법령정보", ("법령일련번호", "공포일자", "공포번호", "시행일자")),
                              ("조문정보", ("조문번호", "조문변경일"))):
            block = node.find(section)
            for k in keys:
                row[k] = field(block, k)
            for child in block:
                if child.tag == "법령ID":
                    _require(field(block, child.tag) == ident, "이력 행 법령 불일치")
                if child.tag == "법령명한글":
                    _require(same_law(field(block, child.tag), ident, name, ident), "이력 행 법령 불일치")
                if child.tag in ("소관부처명", "제개정구분명", "법령구분명", "변경사유"):
                    row[child.tag] = (child.text or "").strip()
        rows.append(row)
    return rows, total, page


def articles(api, name, article_no, start, end, display, page, sort, response_type):
    start = _date(start, True) if start is not None else None
    end = _date(end, True) if end is not None else None
    _require(not (start and end) or start <= end, "시작일이 종료일보다 늦습니다.", 400)
    if not article_no:
        return {"status": "NEED_ARTICLE", "query": name, "target": ARTICLE,
                "note": "조문번호를 지정하세요. 전체 법령 연혁은 searchTaxLawHistory로 조회하세요."}
    _require(re.fullmatch(r"제?\s*[0-9]{1,4}\s*조?\s*(?:[-의]\s*[0-9]{1,2})?", str(article_no).strip()),
             "조문번호와 가지번호를 확인하세요.", 400)
    jo = api.format_jo(article_no)
    _require(len(jo) == 6 and not (jo.endswith("00") and re.search(r"[-의]", str(article_no))),
             "가지번호를 확인하세요.", 400)
    _require(sort in ("ddes", "dasc", "efdes", "efasc"), "조문 이력 정렬 기준 확인 필요", 400)
    ident = _identify(name, api.search_law_items)
    if response_type.upper() != "JSON":
        _require(response_type.upper() == "XML" and not start and not end,
                 "조문 이력의 날짜 필터는 JSON을 사용하세요. 원천 형식은 JSON 또는 XML입니다.", 400)
        return _lookup(api.call_law_service_target, target=ARTICLE, item_id=ident, response_type="XML",
                       extra_params={"JO": jo, "page": page, "display": display})
    rows, seen, total = [], set(), None
    # This service takes ID and JO, not an efYd range. Filter after pagination.
    for n in range(1, 21):
        response = _lookup(api.call_law_service_target, target=ARTICLE, item_id=ident, response_type="XML",
                           extra_params={"JO": jo, "page": n, "display": 100})
        raw, count, received = _article_page(response.get("data"), name, ident)
        _require(received in (None, n) and (n == 1 or count == total), "조문 이력 페이지 변경")
        total = count
        if count is not None:
            _require(count <= 2000 and len(raw) == min(100, max(0, count-(n-1)*100)), "조문 이력 건수 불일치")
        for record in raw:
            row = _record(record, name, ident, jo)
            key = (row["법령일련번호"], row["시행일자"], row["조문변경일"])
            _require(key not in seen, "조문 이력 중복")
            seen.add(key)
            if (not start or row["조문변경일"] >= start) and (not end or row["조문변경일"] <= end):
                rows.append(row)
        if (total is not None and len(seen) == total) or (total is None and len(raw) < 100):
            break
    else:
        raise HTTPException(502, "조문 이력 페이지 한도 초과")
    field = "시행일자" if sort.startswith("ef") else "조문변경일"
    rows.sort(key=lambda r: (r[field], r["공포일자"], r["법령일련번호"]), reverse=sort.endswith("des"))
    items = rows[(page-1)*display:page*display]
    return _reply(name, ident, items, len(rows), page, display, sort, jo, date_field="조문변경일",
                  start_date=start, end_date=end, source_count=len(seen), source_total=total)
