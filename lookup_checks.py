"""Small, dependency-free checks for K-CPAs public lookup data."""
from html.parser import HTMLParser
import re


def account_collisions(accounts):
    """Never discard rows or add values for an ambiguous account."""
    groups = {}
    for pos, row in enumerate(accounts):
        key = tuple(row.get(field) for field in ("fs_div", "sj_div", "account_nm", "thstrm_nm"))
        groups.setdefault(key, []).append(pos)
    return [
        {"indices": indices, "account_nm": key[2], "fs_div": key[0], "sj_div": key[1],
         "same_current_amount": len({accounts[i].get("thstrm_amount") for i in indices}) == 1,
         "status": "HOLD"}
        for key, indices in groups.items() if len(indices) > 1
    ]


def positive_ids(value):
    ids = str(value or "").strip().split(",")
    if (len(ids) > 100 or len(set(ids)) != len(ids)
            or any(not re.fullmatch(r"[0-9]{1,16}", i) or int(i) == 0 for i in ids)):
        raise ValueError("유효한 법령용어 일련번호를 확인하세요.")
    return ids


def term_url(value):
    # Rebuild only the official public URL. Never follow a caller-supplied URL.
    return "https://www.law.go.kr/LSW/lsTrmInfoR.do?trmSeqs=" + ",".join(positive_ids(value)) + "&mobile="


class _Dictionary(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = []
        self.code = self.label = self.active = ""
        self.row = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "input" and a.get("id") == "dicClsCd":
            self.code = a.get("value")
        elif tag == "h3" and "h_dic" in (a.get("class") or "").split():
            self.active, self.label = "h3", ""
        elif tag == "dl" and "dic" in (a.get("class") or "").split():
            self.row = {"dictionary": self.label.strip(), "code": self.code, "term": "",
                        "text": "", "source": ""}
        elif self.row is not None:
            if tag == "input" and a.get("id") == "lsTrmTitle":
                self.row["term"] = (a.get("value") or "").strip()
            elif tag == "dd":
                self.active = "source" if "b1" in (a.get("class") or "").split() else "text"

    def handle_data(self, value):
        if self.active == "h3":
            self.label += value
        elif self.active and self.row is not None:
            self.row[self.active] += " " + value

    def handle_endtag(self, tag):
        if tag in ("dd", "h3"):
            self.active = ""
        if tag == "dl" and self.row is not None:
            for key in ("text", "source"):
                self.row[key] = " ".join(self.row[key].split())
            self.rows.append(self.row)
            self.row = None
            self.active = ""


def read_term_page(html, value, query=""):
    """Keep entries and dictionary types separate, including translations."""
    parser = _Dictionary()
    parser.feed(html)
    parser.close()
    rows = parser.rows
    if (len(rows) != len(positive_ids(value)) or len({r["term"] for r in rows}) != 1
            or any(not r["term"] or not r["text"] or not r["dictionary"]
                   or r["code"] not in ("011401", "011402", "011403") for r in rows)
            or (query and rows[0]["term"] != query.strip())):
        raise ValueError("원문과 요청한 용어명·건수·사전 구분을 대조할 수 없습니다.")
    return {"source": term_url(value), "term_ids": positive_ids(value), "entries": rows}


def related_rows(data, name, expected_id, page, display):
    """lsRlt has no upstream pagination. Count relations, not base laws."""
    root = data.get("lsRltSearch") if isinstance(data, dict) else None
    if not isinstance(root, dict):
        raise ValueError("관련법령 검색 응답 형식 미확인")
    laws = root.get("법령")
    if str(root.get("검색결과개수")) == "0" and not laws:
        return {"total_count": 0, "page": page, "count": 0, "items": []}
    if isinstance(laws, dict):
        laws = [laws]
    if not isinstance(laws, list) or len(laws) != 1 or not isinstance(laws[0], dict):
        raise ValueError("관련법령 기준법령이 모호합니다.")
    base = laws[0]
    ident = str(base.get("기준법령ID") or "")
    if (not ident or not base.get("기준법령명") or (name and base["기준법령명"] != name)
            or (expected_id and ident != str(expected_id))):
        raise ValueError("기준법령명 또는 ID 불일치")
    items = base.get("관련법령") or []
    if isinstance(items, dict):
        items = [items]
    if not isinstance(items, list) or any(
        not isinstance(r, dict) or not r.get("관련법령ID") or not r.get("관련법령명") for r in items
    ):
        raise ValueError("관련법령 식별 정보가 불완전합니다.")
    part = items[(page-1)*display:page*display]
    return {"total_count": len(items), "page": page, "count": len(part),
            "base_law_id": ident, "base_law_name": base["기준법령명"],
            "items": [{"id": str(r["관련법령ID"]), "title": r["관련법령명"],
                       "category": r.get("법령간관계"), "raw": r} for r in part]}
