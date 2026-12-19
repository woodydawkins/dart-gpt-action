"""Provider-specific adaptations for the existing K-CPAs lookup endpoints."""
import json
import re

from fastapi import HTTPException
import requests

import upstream

from lookup_checks import read_term_page, related_rows, term_url


def collect_financials(fetch, params, page_field, result, extract, aggregate):
    """Scan only for a first-page period request. Never rank an incomplete population."""
    first, status = fetch(params)
    first_rows = extract(first)
    if not aggregate:
        return first, status, first_rows
    meta = result(first)
    try:
        total, size = int(meta["total_count"]), int(meta["num_of_rows"])
        if total < 0 or size <= 0 or total > 10*size:
            raise ValueError
    except (TypeError, KeyError, ValueError) as exc:
        raise HTTPException(502, "재무정보 조회 범위 미확인. 회사 식별번호와 결산일로 범위를 좁히세요.") from exc
    pages = max(1, (total + size - 1)//size)
    items, seen = [], set()
    status = dict(status, pages_read=pages, total_rows=total, raw_scope="first_page")
    for number in range(1, pages+1):
        if number == 1:
            rows, page_meta = first_rows, meta
        else:
            data, other = fetch({**params, page_field: number})
            rows, page_meta = extract(data), result(data)
            status["fallback_used"] = bool(status.get("fallback_used") or other.get("fallback_used"))
        ok = (str(page_meta.get("page_no")) == str(number)
              and str(page_meta.get("total_count")) == str(total)
              and str(page_meta.get("num_of_rows")) == str(size)
              and str(page_meta.get("result_code")) in {"0", "00", "0000"}
              and len(rows) == min(size, total-len(items)))
        signatures = {json.dumps(r, sort_keys=True, ensure_ascii=False) for r in rows}
        if not ok or signatures & seen:
            raise HTTPException(502, "재무정보 페이지 번호·건수·중복을 확인하세요. 전체 기간을 확정할 수 없습니다.")
        items.extend(rows)
        seen.update(signatures)
    return first, status, items


def related(api, name, ident, mst, display, page, fmt, target):
    # lsRltGuide accepts query or ID and does not support MST or pagination.
    if target and target not in ("lsRlt", "relatedLs"):
        return api.call_law_search_target(target=target, query=name, search=None, display=display,
            page=page, sort=None, response_type=fmt, extra_params={"ID": ident, "MST": mst})
    if not name and not ident and not mst:
        raise HTTPException(400, "기준법령명이나 법령 식별자가 필요합니다.")
    if mst:
        detail = api.call_law_service_target(target="law", response_type="JSON",
                                              extra_params={"MST": mst, "JO": "000100"})
        basic = detail.get("data", {}).get("법령", {}).get("기본정보", {})
        resolved = basic.get("법령ID")
        if (not resolved or (ident and str(ident) != str(resolved))
                or (name and name != basic.get("법령명_한글"))):
            raise HTTPException(409, "기준법령 MST의 법령명 또는 ID 불일치")
        ident = str(resolved)
    if fmt.upper() not in {"XML", "JSON"}:
        raise HTTPException(400, "관련법령은 XML 또는 JSON을 지원합니다.")
    out = api.call_law_search_target(target="lsRlt", query=name, search=None, display=display,
        page=page, sort=None, response_type=fmt, extra_params={"ID": ident})
    if fmt.upper() == "JSON":
        try:
            out["normalized"] = related_rows(out["data"], name, ident, page, display)
        except ValueError as exc:
            raise HTTPException(502, str(exc)) from exc
    elif not out["data"].get("text", "").strip():
        raise HTTPException(502, "관련법령 원문 미수신")
    return out


def _exact_term_id(api, query):
    """Some multi-word terms are indexed by name but absent from the detail lookup."""
    search = api.call_law_search_target(target="lstrm", query=query, search=None, display=100,
                                        page=1, sort="lasc", response_type="JSON")
    result = search.get("normalized") or {}
    rows = result.get("items") or []
    if (not isinstance(rows, list) or str(result.get("total_count")) != str(len(rows))
            or str(result.get("page")) != "1"):
        return None
    exact = [row for row in rows if row.get("title") == query]
    if len(exact) != 1:
        return None
    raw = exact[0].get("raw") or {}
    if raw.get("법령용어명") != query:
        return None
    return str(raw.get("법령용어ID") or "").strip()


def term(api, ident, query, fmt, target="lstrm"):
    """lsTrmInfoGuide uses the term text. Preserve the ID route via its official dictionary page."""
    query = (query or "").strip()
    ident = (ident or "").strip()
    if not query and not ident:
        raise HTTPException(400, "용어명 또는 일련번호가 필요합니다.")
    if target != "lstrm":
        return {"selected_item": None, "detail": api.call_law_service_target(
            target=target, response_type=fmt, item_id=ident, extra_params={"query": query})}
    if fmt.upper() not in {"JSON", "XML", "HTML"}:
        raise HTTPException(400, "지원하지 않는 형식입니다.")
    if ident:
        try:
            url = term_url(ident)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        try:
            res = upstream.get("law_dictionary", url, timeout=(4, 12), allow_redirects=False)
            if res.status_code != 200 or len(res.content) > 2_000_000:
                raise ValueError
            evidence = read_term_page(res.content.decode("utf-8"), ident, query)
        except (ValueError, requests.RequestException) as exc:
            raise HTTPException(502, "법령용어 원문과 일련번호 대조 실패. 정확한 용어명으로 재조회하세요.") from exc
        query = evidence["entries"][0]["term"]
        if fmt.upper() == "JSON":
            return {"selected_item": {"id": ident, "title": query},
                    "detail": {"target": target, "id": ident, "response_type": "JSON",
                               "params_used": {"trmSeqs": ident}, "data": evidence}}
    out = api.call_law_service_target(target=target, response_type=fmt,
                                      extra_params={"query": query})
    data = out["data"]
    if not data or (isinstance(data, dict) and ("Law" in data or data.get("text") == "")):
        if fmt.upper() == "JSON" and not ident:
            resolved = _exact_term_id(api, query)
            if resolved:
                # ID + JSON terminates at the checked public dictionary page above.
                found = term(api, resolved, query, fmt)
                found["detail"]["lookup_method"] = "exact_term_search"
                return found
        raise HTTPException(404, "일치하는 용어 본문이 없습니다. 목록에서 사전 구분과 일련번호를 확인하세요.")
    return {"selected_item": {"title": query}, "detail": out}


def comparison(api, name, ident, mst, fmt, target, kind, jo=None):
    if jo is not None and (fmt.upper() != "JSON" or target not in (None, "", "threeWay", "thdCmp")
                           or not re.fullmatch(r"[0-9]{6}", jo) or not int(jo[:4])):
        raise HTTPException(400, "유효한 본법 조문과 JSON 3단비교를 지정하세요.")
    # thdCmpInfoGuide. knd=1 citation or knd=2 delegation.
    selected = None
    if not ident and not mst:
        laws = api.search_law_items(query=name, search=1, display=10, page=1, sort="lasc", target="law")
        selected = api.find_first_law(laws, name)
        if not selected or selected.get("law_name") != name:
            raise HTTPException(404, "3단비교의 기준법령을 정확히 식별할 수 없습니다.")
        ident, mst = selected.get("law_id"), selected.get("mst")
    if not (ident or mst) or kind not in (1, 2):
        raise HTTPException(400, "3단비교의 식별자 또는 종류를 확인하세요.")
    extra = {k: v for k, v in {"ID": ident, "MST": mst}.items() if v}
    if not target or target in ("threeWay", "thdCmp"):
        target, extra["knd"] = "thdCmp", kind
    else:
        extra["LM"] = name
    out = api.call_law_service_target(target=target, response_type=fmt, extra_params=extra)
    data = out["data"]
    if not data or (isinstance(data, dict) and ("Law" in data or data.get("text") == "")):
        raise HTTPException(502, "3단비교 본문 미수신. 별도 법령·하위법령 확인 필요")
    if target == "thdCmp" and fmt.upper() == "JSON":
        out = comparison_detail(out, kind, jo, ident)
    return selected, out


def comparison_detail(out, kind, jo, ident):
    """Keep citation and delegation modes separate. Section headers share article codes."""
    envelope, group = (("ThdCmpLawXService", "인용조문삼단비교") if kind == 1
                       else ("LspttnThdCmpLawXService", "위임조문삼단비교"))
    data = out["data"]
    service = data.get(envelope) if isinstance(data, dict) else None
    if not isinstance(service, dict):
        raise HTTPException(502, "3단비교 응답 형식 미확인")
    basic = service.get("기본정보") or {}
    if ident and str(basic.get("법령ID")) != str(ident):
        raise HTTPException(502, "3단비교 기준 법령ID 불일치")
    block = service.get(group)
    rows = block.get("법률조문") if isinstance(block, dict) else None
    if isinstance(rows, dict):
        rows = [rows]
    if not isinstance(rows, list) or not rows or not all(isinstance(x, dict) for x in rows):
        raise HTTPException(502, "3단비교 법률조문 미수신")
    if jo is not None:
        rows = [x for x in rows if str(x.get("조번호")).zfill(4) == jo[:4]
                and str(x.get("조가지번호") or "00").zfill(2) == jo[4:]
                and (kind == 2 or str(x.get("조제목") or "").strip())]
        if not rows:
            raise HTTPException(404, "요청한 조문과 가지번호의 대조 자료가 없습니다.")
        if kind == 1 and len(rows) != 1:
            raise HTTPException(409, "동일한 조문번호에 복수의 인용조문 후보가 있습니다.")
        service = {**service, group: {**block, "법률조문": rows}}
        out = {**out, "article_filter": jo, "data": {**data, envelope: service}}
    if not any(str(x.get("조제목") or "").strip() and str(x.get("조내용") or "").strip() for x in rows):
        return {**out, "detail_status": "REFERENCES_ONLY", "reason": "article_text_unavailable"}
    return out


def detail_flags(target, data, requested_id):
    """Flag navigation shells and missing or inconsistent identifiers without changing raw data."""
    if target not in {"prec", "ttSpecialDecc", "expc", "thdCmp"}:
        return {}
    if not data or not isinstance(data, dict) or data.get("Law"):
        return {"detail_status": "HOLD", "reason": "no_detail"}
    text = data.get("text")
    if isinstance(text, str):
        if not text.strip() or "일치하는 판례가 없습니다" in text:
            return {"detail_status": "HOLD", "reason": "no_detail"}
        if re.search(r"<iframe\b", text, flags=re.I):
            return {"detail_status": "LINK_ONLY", "reason": "read_official_document"}
        return {}
    spec = {
        "prec": ("PrecService", "판례정보일련번호", "판례내용"),
        "ttSpecialDecc": ("SpecialDeccService", "특별행정심판재결례일련번호", "이유"),
        "expc": ("ExpcService", "법령해석례일련번호", "회답"),
    }
    if target in spec:
        name, serial, content = spec[target]
        body = data.get(name)
        if not isinstance(body, dict) or not body.get(content):
            return {"detail_status": "HOLD", "reason": "missing_body"}
        if requested_id and str(body.get(serial)) != str(requested_id):
            return {"detail_status": "HOLD", "reason": "serial_mismatch"}
        if target == "ttSpecialDecc" and not (body.get("청구번호") or body.get("사건번호")):
            return {"detail_status": "CHECK_SEARCH", "reason": "missing_case_number"}
    return {}
