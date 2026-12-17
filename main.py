import os
import sys
import tax_history
import io
import zipfile
import requests
import re
import xml.etree.ElementTree as ET
from functools import lru_cache
from datetime import datetime, timedelta
from fastapi import FastAPI, Query, HTTPException, Body
from dotenv import load_dotenv
from typing import Any, Optional
from html.parser import HTMLParser
from urllib.parse import parse_qs, unquote, urlsplit

load_dotenv()

app = FastAPI(
    title="DART·KRX·NTS·LAW·FSC·FSC_FIN·REB·BOK·NTS_ASSET_VALUE Disclosure & Market Research API",
    version="1.13.3",
    description=(
        "API server for connecting Custom GPT Actions to OpenDART, KRX Open API, "
        "Korea Law Open API, NTS Business Registration API, and FSC company information APIs. It supports DART-registered companies, including listed and non-listed disclosure companies, "
        "KRX market data for KOSPI, KOSDAQ, KONEX, and ETFs, NTS business registration status/validation, FSC company overview/affiliates/subsidiaries lookup, legal search/article lookup, "
        "treaty search/detail lookup, tax-law research endpoints for cases, appeals, interpretations, administrative rules, attachments, histories, comparisons, terms, and related laws, Korea Real Estate Board R-ONE statistics lookup, and Bank of Korea ECOS economic statistics lookup, and NTS commercial building/officetel standard value lookup."
    )
)

# =========================================================
# Environment variables
# =========================================================

DART_API_KEY = os.getenv("DART_API_KEY")

KRX_API_KEY = os.getenv("KRX_API_KEY")
KRX_AUTH_HEADER_NAME = os.getenv("KRX_AUTH_HEADER_NAME", "AUTH_KEY")

# KRX 종목기본정보 API URL
KRX_KOSPI_STOCK_INFO_API_URL = os.getenv("KRX_KOSPI_STOCK_INFO_API_URL")
KRX_KOSDAQ_STOCK_INFO_API_URL = os.getenv("KRX_KOSDAQ_STOCK_INFO_API_URL")
KRX_KONEX_STOCK_INFO_API_URL = os.getenv("KRX_KONEX_STOCK_INFO_API_URL")

# KRX 일별매매정보 API URL
KRX_KOSPI_DAILY_PRICE_API_URL = os.getenv("KRX_KOSPI_DAILY_PRICE_API_URL")
KRX_KOSDAQ_DAILY_PRICE_API_URL = os.getenv("KRX_KOSDAQ_DAILY_PRICE_API_URL")
KRX_KONEX_DAILY_PRICE_API_URL = os.getenv("KRX_KONEX_DAILY_PRICE_API_URL")
KRX_ETF_DAILY_PRICE_API_URL = os.getenv("KRX_ETF_DAILY_PRICE_API_URL")

# KRX API 요청 파라미터명
# 현재 KRX 일별매매정보는 BAS_DD 기준일자 방식일 가능성이 높으므로,
# 기본적으로 BAS_DD를 사용합니다.
KRX_PARAM_BASE_DATE = os.getenv("KRX_PARAM_BASE_DATE", "BAS_DD")

# 일부 KRX API가 종목코드 파라미터를 지원하는 경우에만 사용
KRX_PARAM_STOCK_CODE = os.getenv("KRX_PARAM_STOCK_CODE", "ISU_CD")

# 기본값 false: KRX 일별매매정보 API에는 종목코드를 보내지 않고,
# 기준일 전체 시장 데이터를 받아온 뒤 서버에서 종목코드로 필터링합니다.
KRX_SEND_STOCK_CODE_PARAM = os.getenv("KRX_SEND_STOCK_CODE_PARAM", "false").lower() == "true"


LAW_OC = os.getenv("LAW_OC")

LAW_SEARCH_URL = "https://www.law.go.kr/DRF/lawSearch.do"
LAW_SERVICE_URL = "https://www.law.go.kr/DRF/lawService.do"

# NTS 사업자등록정보 진위확인 및 상태조회 API
# 공공데이터포털: 국세청_사업자등록정보 진위확인 및 상태조회 서비스
NTS_SERVICE_KEY = os.getenv("NTS_SERVICE_KEY")
NTS_BUSINESS_STATUS_URL = "https://api.odcloud.kr/api/nts-businessman/v1/status"
NTS_BUSINESS_VALIDATE_URL = "https://api.odcloud.kr/api/nts-businessman/v1/validate"


# NTS 기준시가 API: 상업용건물/오피스텔 기준시가
# 공공데이터포털 ODCloud: 국세청_상업용건물/오피스텔 기준시가
# Swagger host/basePath: https://api.odcloud.kr/api
# 실제 데이터는 연도별 UDDI endpoint로 나뉘므로, Base URL + 코드상 endpoint 매핑으로 호출합니다.
NTS_ASSET_VALUE_SERVICE_KEY = os.getenv("NTS_ASSET_VALUE_SERVICE_KEY") or NTS_SERVICE_KEY
NTS_ASSET_VALUE_BASE_URL = os.getenv(
    "NTS_ASSET_VALUE_BASE_URL",
    "https://api.odcloud.kr/api",
).rstrip("/")
NTS_ASSET_VALUE_RESPONSE_TYPE = os.getenv("NTS_ASSET_VALUE_RESPONSE_TYPE", "json")

# FSC 기업기본정보 API
# 공공데이터포털: 금융위원회_기업기본정보
# 활용가이드 기준 service URL: https://apis.data.go.kr/1160100/service/GetCorpBasicInfoService_V2
# 상세기능명: getCorpOutline_V2, getAffiliate_V2, getConsSubsComp_V2
FSC_SERVICE_KEY = os.getenv("FSC_SERVICE_KEY")
FSC_BASE_SERVICE_URL = os.getenv(
    "FSC_BASE_SERVICE_URL",
    "https://apis.data.go.kr/1160100/service/GetCorpBasicInfoService_V2",
).rstrip("/")
FSC_COMPANY_OVERVIEW_URL = os.getenv(
    "FSC_COMPANY_OVERVIEW_URL",
    f"{FSC_BASE_SERVICE_URL}/getCorpOutline_V2",
)
FSC_AFFILIATES_URL = os.getenv(
    "FSC_AFFILIATES_URL",
    f"{FSC_BASE_SERVICE_URL}/getAffiliate_V2",
)
FSC_SUBSIDIARIES_URL = os.getenv(
    "FSC_SUBSIDIARIES_URL",
    f"{FSC_BASE_SERVICE_URL}/getConsSubsComp_V2",
)

# 금융위 API 파라미터명. 활용가이드 기준 공통 파라미터는 pageNo, numOfRows, resultType, serviceKey.
# 회사명 검색은 요청 예제에서 fnccmpNm을 사용하므로 기본값을 fnccmpNm으로 둡니다.
# 개별 상세기능별 공식 항목명도 함께 전송하도록 build_fsc_query_params에서 보완합니다.
FSC_PARAM_BASE_DATE = os.getenv("FSC_PARAM_BASE_DATE", "basDt")
FSC_PARAM_COMPANY_NAME = os.getenv("FSC_PARAM_COMPANY_NAME", "fnccmpNm")
FSC_PARAM_CORP_REG_NO = os.getenv("FSC_PARAM_CORP_REG_NO", "crno")
FSC_PARAM_BUSINESS_NO = os.getenv("FSC_PARAM_BUSINESS_NO", "bzno")
FSC_PARAM_PAGE_NO = os.getenv("FSC_PARAM_PAGE_NO", "pageNo")
FSC_PARAM_NUM_OF_ROWS = os.getenv("FSC_PARAM_NUM_OF_ROWS", "numOfRows")
FSC_PARAM_RESULT_TYPE = os.getenv("FSC_PARAM_RESULT_TYPE", "resultType")
FSC_RESULT_TYPE_VALUE = os.getenv("FSC_RESULT_TYPE_VALUE", "json")

# FSC 기업 재무정보 API
# 공공데이터포털: 금융위원회_기업 재무정보
# End Point: https://apis.data.go.kr/1160100/service/GetFinaStatInfoService_V2
# 상세기능명:
# - getSummFinaStat_V2: 요약재무제표조회
# - getBs_V2: 재무상태표조회
# - getIncoStat_V2: 손익계산서조회
FSC_FIN_SERVICE_KEY = os.getenv("FSC_FIN_SERVICE_KEY") or FSC_SERVICE_KEY
FSC_FIN_BASE_SERVICE_URL = os.getenv(
    "FSC_FIN_BASE_SERVICE_URL",
    "https://apis.data.go.kr/1160100/service/GetFinaStatInfoService_V2",
).rstrip("/")
FSC_FIN_SUMMARY_URL = os.getenv(
    "FSC_FIN_SUMMARY_URL",
    f"{FSC_FIN_BASE_SERVICE_URL}/getSummFinaStat_V2",
)
FSC_FIN_BALANCE_SHEET_URL = os.getenv(
    "FSC_FIN_BALANCE_SHEET_URL",
    f"{FSC_FIN_BASE_SERVICE_URL}/getBs_V2",
)
FSC_FIN_INCOME_STATEMENT_URL = os.getenv(
    "FSC_FIN_INCOME_STATEMENT_URL",
    f"{FSC_FIN_BASE_SERVICE_URL}/getIncoStat_V2",
)
FSC_FIN_PARAM_PAGE_NO = os.getenv("FSC_FIN_PARAM_PAGE_NO", "pageNo")
FSC_FIN_PARAM_NUM_OF_ROWS = os.getenv("FSC_FIN_PARAM_NUM_OF_ROWS", "numOfRows")
FSC_FIN_PARAM_RESULT_TYPE = os.getenv("FSC_FIN_PARAM_RESULT_TYPE", "resultType")
FSC_FIN_RESULT_TYPE_VALUE = os.getenv("FSC_FIN_RESULT_TYPE_VALUE", "json")

# 한국부동산원 R-ONE 부동산통계 Open API
# R-ONE Open API 명세 기준:
# - 서비스 통계목록: https://www.reb.or.kr/r-one/openapi/SttsApiTbl.do
# - 통계 세부항목 목록: https://www.reb.or.kr/r-one/openapi/SttsApiTblItm.do
# - 통계 조회 조건 설정/자료 조회: https://www.reb.or.kr/r-one/openapi/SttsApiTblData.do
# 기본인자: KEY, Type, pIndex, pSize
REB_API_KEY = os.getenv("REB_API_KEY")
REB_AUTH_PARAM_NAME = os.getenv("REB_AUTH_PARAM_NAME", "KEY")
REB_RESPONSE_TYPE = os.getenv("REB_RESPONSE_TYPE", "json")

REB_STAT_TABLE_LIST_URL = os.getenv(
    "REB_STAT_TABLE_LIST_URL",
    "https://www.reb.or.kr/r-one/openapi/SttsApiTbl.do",
)
REB_STAT_ITEM_LIST_URL = os.getenv(
    "REB_STAT_ITEM_LIST_URL",
    "https://www.reb.or.kr/r-one/openapi/SttsApiTblItm.do",
)
REB_STAT_DATA_URL = os.getenv(
    "REB_STAT_DATA_URL",
    "https://www.reb.or.kr/r-one/openapi/SttsApiTblData.do",
)

# 한국은행 ECOS Open API
# ECOS API URL 구조:
# https://ecos.bok.or.kr/api/{서비스명}/{인증키}/{요청형식}/{언어}/{시작건수}/{종료건수}/...
BOK_API_KEY = os.getenv("BOK_API_KEY")
BOK_API_BASE_URL = os.getenv("BOK_API_BASE_URL", "https://ecos.bok.or.kr/api").rstrip("/")
BOK_DEFAULT_LANG = os.getenv("BOK_DEFAULT_LANG", "kr")
BOK_DEFAULT_FORMAT = os.getenv("BOK_DEFAULT_FORMAT", "json")
BOK_DEFAULT_START = int(os.getenv("BOK_DEFAULT_START", "1"))
BOK_DEFAULT_END = int(os.getenv("BOK_DEFAULT_END", "100"))

# =========================================================
# Root / debug
# =========================================================

@app.get("/")
def root():
    return {
        "status": "ok",
        "message": "DART·KRX·LAW·NTS·FSC·REB·BOK Disclosure, Market & Legal Research API is running.",
        "scope": {
            "dart": "DART-registered companies, including listed and non-listed disclosure companies.",
            "krx": "KRX market data for KOSPI, KOSDAQ, KONEX, and ETF if API URLs and key are configured.",
            "law": "Korea Law Open API search, article lookup, and treaty lookup if LAW_OC is configured.",
            "nts": "NTS business registration status and validation lookup if NTS_SERVICE_KEY is configured.",
            "nts_asset_value": "NTS commercial building/officetel standard value lookup if NTS_ASSET_VALUE_SERVICE_KEY or NTS_SERVICE_KEY is configured.",
            "fsc": "FSC company overview, affiliates, and subsidiaries lookup if FSC_SERVICE_KEY and FSC API URLs are configured.",
            "fsc_financial": "FSC company financial statement data lookup if FSC_FIN_SERVICE_KEY or FSC_SERVICE_KEY is configured.",
            "real_estate": "Korea Real Estate Board R-ONE statistics lookup if REB_API_KEY is configured.",
            "bok": "Bank of Korea ECOS economic statistics lookup if BOK_API_KEY is configured."
        },
        "endpoints": {
            "dart": [
                "/dart/search-company",
                "/dart/disclosures",
                "/dart/financials"
            ],
            "krx": [
                "/krx/search-stock",
                "/krx/daily-price",
                "/krx/raw"
            ],
            "nts": [
                "/nts/business-status",
                "/nts/business-validate"
            ],
            "nts_asset_value": [
                "/nts/asset-value/endpoints",
                "/nts/asset-value/standard-value",
                "/nts/asset-value/classification-codes",
                "/nts/asset-value/raw"
            ],
            "fsc": [
                "/fsc/company-overview",
                "/fsc/company-affiliates",
                "/fsc/company-subsidiaries",
                "/fsc/company-profile",
                "/fsc/raw"
            ],
            "fsc_financial": [
                "/fsc/financial/summary",
                "/fsc/financial/balance-sheet",
                "/fsc/financial/income-statement",
                "/fsc/financial/raw"
            ],
            "real_estate": [
                "/real-estate/reb/tables",
                "/real-estate/reb/items",
                "/real-estate/reb/data",
                "/real-estate/reb/raw"
            ],
            "bok": [
                "/bok/statistics/tables",
                "/bok/statistics/items",
                "/bok/statistics/search",
                "/bok/statistics/top100",
                "/bok/statistics/metadata",
                "/bok/statistics/raw"
            ],
            "law": [
                "/law/search",
                "/law/detail",
                "/law/article",
                "/law/treaties/search",
                "/law/treaties/detail",
                "/law/interpretations/search",
                "/law/interpretations/detail",
                "/law/constitutional-cases/search",
                "/law/constitutional-cases/detail",
                "/law/terms/search",
                "/law/terms/detail",
                "/law/related-laws/search"
            ],
            "tax": [
                "/tax/laws/catalog",
                "/tax/laws/search",
                "/tax/laws/article",
                "/tax/laws/package",
                "/tax/laws/effective-article",
                "/tax/laws/history",
                "/tax/laws/article-history",
                "/tax/laws/compare",
                "/tax/laws/three-way-compare",
                "/tax/cases/search",
                "/tax/cases/detail",
                "/tax/appeals/search",
                "/tax/appeals/detail",
                "/tax/nts-interpretations/search",
                "/tax/admin-rules/search",
                "/tax/admin-rules/detail",
                "/tax/attachments/search",
                "/tax/terms/search",
                "/tax/terms/detail",
                "/tax/related-laws/search"
            ]
        }
    }


@app.get("/debug/env")
def debug_env():
    return {
        "has_dart_api_key": bool(DART_API_KEY),
        "dart_api_key_length": len(DART_API_KEY) if DART_API_KEY else 0,

        "has_krx_api_key": bool(KRX_API_KEY),
        "krx_api_key_length": len(KRX_API_KEY) if KRX_API_KEY else 0,
        "krx_auth_header_name": KRX_AUTH_HEADER_NAME,

        "has_krx_kospi_stock_info_api_url": bool(KRX_KOSPI_STOCK_INFO_API_URL),
        "has_krx_kosdaq_stock_info_api_url": bool(KRX_KOSDAQ_STOCK_INFO_API_URL),
        "has_krx_konex_stock_info_api_url": bool(KRX_KONEX_STOCK_INFO_API_URL),

        "has_krx_kospi_daily_price_api_url": bool(KRX_KOSPI_DAILY_PRICE_API_URL),
        "has_krx_kosdaq_daily_price_api_url": bool(KRX_KOSDAQ_DAILY_PRICE_API_URL),
        "has_krx_konex_daily_price_api_url": bool(KRX_KONEX_DAILY_PRICE_API_URL),
        "has_krx_etf_daily_price_api_url": bool(KRX_ETF_DAILY_PRICE_API_URL),

        "krx_param_base_date": KRX_PARAM_BASE_DATE,
        "krx_param_stock_code": KRX_PARAM_STOCK_CODE,
        "krx_send_stock_code_param": KRX_SEND_STOCK_CODE_PARAM,

        "has_law_oc": bool(LAW_OC),
        "law_oc_length": len(LAW_OC) if LAW_OC else 0,
        "law_search_url": LAW_SEARCH_URL,
        "law_service_url": LAW_SERVICE_URL,

        "has_nts_service_key": bool(NTS_SERVICE_KEY),
        "nts_service_key_length": len(NTS_SERVICE_KEY) if NTS_SERVICE_KEY else 0,
        "nts_business_status_url": NTS_BUSINESS_STATUS_URL,
        "nts_business_validate_url": NTS_BUSINESS_VALIDATE_URL,

        "has_nts_asset_value_service_key": bool(NTS_ASSET_VALUE_SERVICE_KEY),
        "nts_asset_value_service_key_length": len(NTS_ASSET_VALUE_SERVICE_KEY) if NTS_ASSET_VALUE_SERVICE_KEY else 0,
        "nts_asset_value_base_url": NTS_ASSET_VALUE_BASE_URL,
        "nts_asset_value_response_type": NTS_ASSET_VALUE_RESPONSE_TYPE,
        "nts_asset_value_available_years": sorted(NTS_ASSET_VALUE_ENDPOINTS.keys()) if "NTS_ASSET_VALUE_ENDPOINTS" in globals() else [],

        "has_fsc_service_key": bool(FSC_SERVICE_KEY),
        "fsc_service_key_length": len(FSC_SERVICE_KEY) if FSC_SERVICE_KEY else 0,
        "has_fsc_company_overview_url": bool(FSC_COMPANY_OVERVIEW_URL),
        "has_fsc_affiliates_url": bool(FSC_AFFILIATES_URL),
        "has_fsc_subsidiaries_url": bool(FSC_SUBSIDIARIES_URL),
        "fsc_param_base_date": FSC_PARAM_BASE_DATE,
        "fsc_param_company_name": FSC_PARAM_COMPANY_NAME,
        "fsc_param_corp_reg_no": FSC_PARAM_CORP_REG_NO,
        "fsc_param_business_no": FSC_PARAM_BUSINESS_NO,
        "fsc_param_page_no": FSC_PARAM_PAGE_NO,
        "fsc_param_num_of_rows": FSC_PARAM_NUM_OF_ROWS,
        "fsc_param_result_type": FSC_PARAM_RESULT_TYPE,
        "fsc_result_type_value": FSC_RESULT_TYPE_VALUE,

        "has_fsc_fin_service_key": bool(FSC_FIN_SERVICE_KEY),
        "fsc_fin_service_key_length": len(FSC_FIN_SERVICE_KEY) if FSC_FIN_SERVICE_KEY else 0,
        "fsc_fin_base_service_url": FSC_FIN_BASE_SERVICE_URL,
        "has_fsc_fin_summary_url": bool(FSC_FIN_SUMMARY_URL),
        "has_fsc_fin_balance_sheet_url": bool(FSC_FIN_BALANCE_SHEET_URL),
        "has_fsc_fin_income_statement_url": bool(FSC_FIN_INCOME_STATEMENT_URL),
        "fsc_fin_income_statement_url": FSC_FIN_INCOME_STATEMENT_URL,
        "fsc_fin_param_page_no": FSC_FIN_PARAM_PAGE_NO,
        "fsc_fin_param_num_of_rows": FSC_FIN_PARAM_NUM_OF_ROWS,
        "fsc_fin_param_result_type": FSC_FIN_PARAM_RESULT_TYPE,
        "fsc_fin_result_type_value": FSC_FIN_RESULT_TYPE_VALUE,

        "has_reb_api_key": bool(REB_API_KEY),
        "reb_api_key_length": len(REB_API_KEY) if REB_API_KEY else 0,
        "reb_auth_param_name": REB_AUTH_PARAM_NAME,
        "reb_response_type": REB_RESPONSE_TYPE,
        "reb_stat_table_list_url": REB_STAT_TABLE_LIST_URL,
        "reb_stat_item_list_url": REB_STAT_ITEM_LIST_URL,
        "reb_stat_data_url": REB_STAT_DATA_URL,

        "has_bok_api_key": bool(BOK_API_KEY),
        "bok_api_key_length": len(BOK_API_KEY) if BOK_API_KEY else 0,
        "bok_api_base_url": BOK_API_BASE_URL,
        "bok_default_lang": BOK_DEFAULT_LANG,
        "bok_default_format": BOK_DEFAULT_FORMAT,
        "bok_default_start": BOK_DEFAULT_START,
        "bok_default_end": BOK_DEFAULT_END,
    }


# =========================================================
# Common helpers
# =========================================================

def normalize_text(value):
    if value is None:
        return ""
    return str(value).strip()


def normalize_stock_code(stock_code):
    return normalize_text(stock_code)


def normalize_number(value):
    if value is None:
        return ""
    return str(value).strip()


def yyyymmdd_today_kst():
    """
    서버가 UTC 기준이어도 한국 날짜에 맞추기 위해 UTC+9 기준 오늘 날짜를 반환합니다.
    """
    return (datetime.utcnow() + timedelta(hours=9)).strftime("%Y%m%d")


def parse_yyyymmdd(date_str: str) -> datetime:
    try:
        return datetime.strptime(date_str, "%Y%m%d")
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail=f"날짜 형식이 올바르지 않습니다: {date_str}. YYYYMMDD 형식으로 입력하세요."
        )


def date_range_yyyymmdd(start_date: str, end_date: str):
    """
    start_date~end_date 사이의 모든 날짜를 YYYYMMDD 문자열 리스트로 반환합니다.
    주말/휴일도 포함합니다. KRX에서 데이터가 없으면 빈 결과로 처리합니다.
    """
    start = parse_yyyymmdd(start_date)
    end = parse_yyyymmdd(end_date)

    if start > end:
        raise HTTPException(
            status_code=400,
            detail="start_date는 end_date보다 늦을 수 없습니다."
        )

    # 너무 긴 기간 호출 방지
    if (end - start).days > 370:
        raise HTTPException(
            status_code=400,
            detail="KRX 일별 조회 기간은 370일 이하로 입력하세요."
        )

    dates = []
    cur = start
    while cur <= end:
        dates.append(cur.strftime("%Y%m%d"))
        cur += timedelta(days=1)

    return dates



# =========================================================
# REB / Korea Real Estate Board R-ONE helpers / endpoints
# =========================================================

def require_reb_api_key() -> str:
    """
    한국부동산원 R-ONE Open API 인증키 확인.
    Render 환경변수 또는 .env 파일에 REB_API_KEY를 설정해야 합니다.
    """
    if not REB_API_KEY:
        raise HTTPException(
            status_code=500,
            detail="REB_API_KEY가 설정되어 있지 않습니다. Render 환경변수 또는 .env 파일을 확인하세요."
        )
    return REB_API_KEY


def parse_reb_response(res: requests.Response, response_type: str):
    """
    한국부동산원 R-ONE API 응답 파싱.
    Type=json이면 JSON 파싱을 우선하고, 실패하면 XML/text fallback을 반환합니다.
    """
    response_type_lower = normalize_text(response_type).lower()

    if response_type_lower == "json":
        try:
            return res.json()
        except ValueError:
            pass

    try:
        root = ET.fromstring(res.content)
        return {root.tag: xml_element_to_dict(root)}
    except ET.ParseError:
        return {
            "content_type": res.headers.get("content-type"),
            "text": res.text[:5000],
            "note": "한국부동산원 API 응답이 JSON/XML로 파싱되지 않았습니다. Type, KEY, 요청 파라미터를 확인하세요."
        }


def call_reb_api(api_url: str, params: dict[str, Any], response_type: Optional[str] = None):
    """
    한국부동산원 R-ONE Open API 공통 호출 함수.
    명세서 기준 기본인자는 KEY, Type, pIndex, pSize입니다.
    """
    if not api_url:
        raise HTTPException(
            status_code=500,
            detail="한국부동산원 API URL이 설정되어 있지 않습니다. Render 환경변수를 확인하세요."
        )

    response_type_value = response_type or REB_RESPONSE_TYPE or "json"

    clean_params = {
        key: value
        for key, value in params.items()
        if value is not None and str(value).strip() != ""
    }

    clean_params[REB_AUTH_PARAM_NAME] = require_reb_api_key()
    clean_params.setdefault("Type", response_type_value)

    try:
        res = requests.get(api_url, params=clean_params, timeout=30)
        res.raise_for_status()
    except requests.RequestException as e:
        raise HTTPException(
            status_code=502,
            detail=f"한국부동산원 R-ONE API 요청 실패: {str(e)}"
        )

    return {
        "request_url": api_url,
        "params_used": {k: v for k, v in clean_params.items() if k != REB_AUTH_PARAM_NAME},
        "data": parse_reb_response(res, response_type_value),
    }


def get_reb_api_url(api_type: str) -> str:
    api_type_upper = normalize_text(api_type).upper()

    api_map = {
        "TABLES": REB_STAT_TABLE_LIST_URL,
        "TABLE_LIST": REB_STAT_TABLE_LIST_URL,
        "STAT_TABLE_LIST": REB_STAT_TABLE_LIST_URL,
        "ITEMS": REB_STAT_ITEM_LIST_URL,
        "ITEM_LIST": REB_STAT_ITEM_LIST_URL,
        "STAT_ITEM_LIST": REB_STAT_ITEM_LIST_URL,
        "DATA": REB_STAT_DATA_URL,
        "STAT_DATA": REB_STAT_DATA_URL,
    }

    api_url = api_map.get(api_type_upper)

    if not api_url:
        raise HTTPException(
            status_code=400,
            detail="api_type은 TABLES, ITEMS, DATA 중 하나여야 합니다."
        )

    return api_url


@app.get("/real-estate/reb/tables")
def reb_stat_tables(
    statbl_id: Optional[str] = Query(None, alias="STATBL_ID", description="통계표ID. 미입력 시 전체 서비스 통계목록 조회"),
    pIndex: int = Query(1, ge=1, description="페이지 위치"),
    pSize: int = Query(100, ge=1, le=1000, description="페이지당 요청 숫자"),
    response_type: str = Query("json", description="호출 문서 형식: json 또는 xml")
):
    """
    한국부동산원 R-ONE 서비스 통계목록 조회.
    내부적으로 SttsApiTbl.do를 호출합니다.
    """
    params = {
        "pIndex": pIndex,
        "pSize": pSize,
        "STATBL_ID": statbl_id,
    }

    return {
        "api": "Korea Real Estate Board R-ONE",
        "endpoint": "/real-estate/reb/tables",
        "description": "서비스 통계목록 조회",
        **call_reb_api(REB_STAT_TABLE_LIST_URL, params=params, response_type=response_type),
    }


@app.get("/real-estate/reb/items")
def reb_stat_items(
    statbl_id: str = Query(..., alias="STATBL_ID", description="통계표ID"),
    pIndex: int = Query(1, ge=1, description="페이지 위치"),
    pSize: int = Query(100, ge=1, le=1000, description="페이지당 요청 숫자"),
    response_type: str = Query("json", description="호출 문서 형식: json 또는 xml")
):
    """
    한국부동산원 R-ONE 통계 세부항목 목록 조회.
    내부적으로 SttsApiTblItm.do를 호출하며, STATBL_ID가 필요합니다.
    """
    params = {
        "pIndex": pIndex,
        "pSize": pSize,
        "STATBL_ID": statbl_id,
    }

    return {
        "api": "Korea Real Estate Board R-ONE",
        "endpoint": "/real-estate/reb/items",
        "description": "통계 세부항목 목록 조회",
        "statbl_id": statbl_id,
        **call_reb_api(REB_STAT_ITEM_LIST_URL, params=params, response_type=response_type),
    }


@app.get("/real-estate/reb/data")
def reb_stat_data(
    statbl_id: str = Query(..., alias="STATBL_ID", description="통계표 ID"),
    dtacycle_cd: str = Query(..., alias="DTACYCLE_CD", description="주기코드"),
    wrttime_idtfr_id: Optional[str] = Query(None, alias="WRTTIME_IDTFR_ID", description="자료작성 시점"),
    grp_id: Optional[str] = Query(None, alias="GRP_ID", description="그룹ID"),
    cls_id: Optional[str] = Query(None, alias="CLS_ID", description="분류ID"),
    itm_id: Optional[str] = Query(None, alias="ITM_ID", description="항목ID"),
    start_wrttime: Optional[str] = Query(None, alias="START_WRTTIME", description="자료작성 시점 시작일"),
    end_wrttime: Optional[str] = Query(None, alias="END_WRTTIME", description="자료작성 시점 종료일"),
    pIndex: int = Query(1, ge=1, description="페이지 위치"),
    pSize: int = Query(100, ge=1, le=1000, description="페이지당 요청 숫자"),
    response_type: str = Query("json", description="호출 문서 형식: json 또는 xml")
):
    """
    한국부동산원 R-ONE 통계자료 조회.
    내부적으로 SttsApiTblData.do를 호출합니다.
    명세서 기준 STATBL_ID, DTACYCLE_CD는 필수입니다.
    """
    params = {
        "pIndex": pIndex,
        "pSize": pSize,
        "STATBL_ID": statbl_id,
        "DTACYCLE_CD": dtacycle_cd,
        "WRTTIME_IDTFR_ID": wrttime_idtfr_id,
        "GRP_ID": grp_id,
        "CLS_ID": cls_id,
        "ITM_ID": itm_id,
        "START_WRTTIME": start_wrttime,
        "END_WRTTIME": end_wrttime,
    }

    return {
        "api": "Korea Real Estate Board R-ONE",
        "endpoint": "/real-estate/reb/data",
        "description": "통계자료 조회",
        "statbl_id": statbl_id,
        "dtacycle_cd": dtacycle_cd,
        **call_reb_api(REB_STAT_DATA_URL, params=params, response_type=response_type),
        "note": (
            "R-ONE 통계자료 조회 결과입니다. STATBL_ID, DTACYCLE_CD, ITM_ID, CLS_ID 등은 "
            "/real-estate/reb/tables 및 /real-estate/reb/items로 먼저 확인하세요."
        ),
    }


@app.get("/real-estate/reb/raw")
def reb_raw(
    api_type: str = Query(..., description="API 유형: TABLES, ITEMS, DATA"),
    statbl_id: Optional[str] = Query(None, alias="STATBL_ID", description="통계표 ID"),
    dtacycle_cd: Optional[str] = Query(None, alias="DTACYCLE_CD", description="주기코드"),
    wrttime_idtfr_id: Optional[str] = Query(None, alias="WRTTIME_IDTFR_ID", description="자료작성 시점"),
    grp_id: Optional[str] = Query(None, alias="GRP_ID", description="그룹ID"),
    cls_id: Optional[str] = Query(None, alias="CLS_ID", description="분류ID"),
    itm_id: Optional[str] = Query(None, alias="ITM_ID", description="항목ID"),
    start_wrttime: Optional[str] = Query(None, alias="START_WRTTIME", description="자료작성 시점 시작일"),
    end_wrttime: Optional[str] = Query(None, alias="END_WRTTIME", description="자료작성 시점 종료일"),
    pIndex: int = Query(1, ge=1, description="페이지 위치"),
    pSize: int = Query(10, ge=1, le=1000, description="페이지당 요청 숫자"),
    response_type: str = Query("json", description="호출 문서 형식: json 또는 xml")
):
    """
    한국부동산원 R-ONE API 응답 구조 확인용 원시 endpoint.
    GPT 스키마에는 일반적으로 넣지 않아도 됩니다.
    """
    api_url = get_reb_api_url(api_type)
    api_type_upper = normalize_text(api_type).upper()

    if api_type_upper in ["ITEMS", "ITEM_LIST", "STAT_ITEM_LIST"] and not statbl_id:
        raise HTTPException(status_code=400, detail="ITEMS 조회에는 STATBL_ID가 필요합니다.")

    if api_type_upper in ["DATA", "STAT_DATA"]:
        if not statbl_id or not dtacycle_cd:
            raise HTTPException(status_code=400, detail="DATA 조회에는 STATBL_ID와 DTACYCLE_CD가 필요합니다.")

    params = {
        "pIndex": pIndex,
        "pSize": pSize,
        "STATBL_ID": statbl_id,
        "DTACYCLE_CD": dtacycle_cd,
        "WRTTIME_IDTFR_ID": wrttime_idtfr_id,
        "GRP_ID": grp_id,
        "CLS_ID": cls_id,
        "ITM_ID": itm_id,
        "START_WRTTIME": start_wrttime,
        "END_WRTTIME": end_wrttime,
    }

    return {
        "api_type": api_type_upper,
        **call_reb_api(api_url, params=params, response_type=response_type),
    }





# =========================================================
# BOK / Bank of Korea ECOS helpers / endpoints
# =========================================================

def require_bok_api_key() -> str:
    """
    한국은행 ECOS Open API 인증키 확인.
    Render 환경변수 또는 .env 파일에 BOK_API_KEY를 설정해야 합니다.
    """
    if not BOK_API_KEY:
        raise HTTPException(
            status_code=500,
            detail="BOK_API_KEY가 설정되어 있지 않습니다. Render 환경변수 또는 .env 파일을 확인하세요."
        )
    return BOK_API_KEY


def parse_bok_response(res: requests.Response, response_format: str):
    """
    한국은행 ECOS API 응답 파싱.
    기본은 JSON이며, XML/text 응답도 fallback으로 반환합니다.
    """
    fmt = normalize_text(response_format).lower()

    if fmt == "json":
        try:
            return res.json()
        except ValueError:
            pass

    try:
        root = ET.fromstring(res.content)
        return {root.tag: xml_element_to_dict(root)}
    except ET.ParseError:
        return {
            "content_type": res.headers.get("content-type"),
            "text": res.text[:5000],
            "note": "한국은행 ECOS API 응답이 JSON/XML로 파싱되지 않았습니다. BOK_DEFAULT_FORMAT, 서비스명, 통계코드, 항목코드를 확인하세요."
        }


def build_bok_url(
    service_name: str,
    path_parts: list[Any],
    response_format: Optional[str] = None,
    language: Optional[str] = None,
) -> str:
    """
    ECOS URL 생성.
    구조: {base}/{service}/{key}/{format}/{lang}/{path_parts...}
    """
    api_key = require_bok_api_key()
    fmt = normalize_text(response_format or BOK_DEFAULT_FORMAT or "json")
    lang = normalize_text(language or BOK_DEFAULT_LANG or "kr")
    service = normalize_text(service_name)

    if not service:
        raise HTTPException(status_code=400, detail="service_name은 필수입니다.")

    clean_parts = [
        str(part).strip()
        for part in path_parts
        if part is not None and str(part).strip() != ""
    ]

    return "/".join([BOK_API_BASE_URL, service, api_key, fmt, lang, *clean_parts])


def call_bok_api(
    service_name: str,
    path_parts: list[Any],
    response_format: Optional[str] = None,
    language: Optional[str] = None,
):
    """
    한국은행 ECOS Open API 공통 호출 함수.
    """
    fmt = normalize_text(response_format or BOK_DEFAULT_FORMAT or "json")
    url = build_bok_url(
        service_name=service_name,
        path_parts=path_parts,
        response_format=fmt,
        language=language,
    )

    try:
        res = requests.get(url, timeout=30)
        res.raise_for_status()
    except requests.RequestException as e:
        raise HTTPException(
            status_code=502,
            detail=f"한국은행 ECOS API 요청 실패: {str(e)}"
        )

    return {
        "request_url_masked": url.replace(require_bok_api_key(), "***"),
        "service_name": service_name,
        "response_format": fmt,
        "language": normalize_text(language or BOK_DEFAULT_LANG or "kr"),
        "data": parse_bok_response(res, fmt),
    }


def find_bok_first_root(data: Any) -> tuple[str, Any]:
    """
    ECOS JSON 응답은 보통 {서비스명: {...}} 구조입니다.
    첫 번째 루트 key/value를 반환합니다.
    """
    if isinstance(data, dict) and data:
        first_key = next(iter(data.keys()))
        return first_key, data.get(first_key)
    return "", data


def extract_bok_rows(data: Any) -> list[Any]:
    """
    ECOS 응답에서 row 목록을 유연하게 추출합니다.
    """
    if isinstance(data, list):
        return data

    if not isinstance(data, dict):
        return []

    root_key, root_value = find_bok_first_root(data)

    if isinstance(root_value, dict):
        row = root_value.get("row")
        if isinstance(row, list):
            return row
        if isinstance(row, dict):
            return [row]

    for key in ["row", "items", "item", "data", "list", "result", "results"]:
        value = data.get(key)
        if isinstance(value, list):
            return value
        if isinstance(value, dict):
            return [value]

    for value in data.values():
        if isinstance(value, dict):
            nested = extract_bok_rows(value)
            if nested:
                return nested

    return []


def filter_bok_rows_by_query(rows: list[Any], query: Optional[str]) -> list[Any]:
    """
    통계표 목록 등 ECOS row에서 간단한 문자열 필터링을 수행합니다.
    ECOS API 자체의 검색 파라미터가 없는 경우 서버에서 보조 필터링합니다.
    """
    q = normalize_text(query).lower()
    if not q:
        return rows

    filtered = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        haystack = " ".join(str(v) for v in row.values() if v is not None).lower()
        if q in haystack:
            filtered.append(row)

    return filtered


@app.get("/bok/statistics/tables")
def bok_statistic_tables(
    query: Optional[str] = Query(None, description="통계표명/코드 검색어. 예: 환율, 금리, 물가"),
    stat_code: Optional[str] = Query(None, description="통계표코드. 선택값"),
    start: int = Query(1, ge=1, description="시작건수"),
    end: int = Query(100, ge=1, le=10000, description="종료건수"),
    language: Optional[str] = Query(None, description="언어. kr 또는 en. 미입력 시 BOK_DEFAULT_LANG 사용"),
    response_format: Optional[str] = Query(None, description="응답 형식. json 또는 xml. 미입력 시 BOK_DEFAULT_FORMAT 사용")
):
    """
    한국은행 ECOS 통계표 목록 조회.
    내부적으로 StatisticTableList를 호출합니다.
    """
    path_parts = [start, end]
    if stat_code:
        path_parts.append(stat_code)

    result = call_bok_api(
        service_name="StatisticTableList",
        path_parts=path_parts,
        response_format=response_format,
        language=language,
    )

    rows = extract_bok_rows(result.get("data"))
    filtered_rows = filter_bok_rows_by_query(rows, query)

    return {
        "api": "Bank of Korea ECOS",
        "endpoint": "/bok/statistics/tables",
        "service": "StatisticTableList",
        "query": query,
        "stat_code": stat_code,
        "start": start,
        "end": end,
        "row_count": len(rows),
        "filtered_count": len(filtered_rows),
        "filtered_rows": filtered_rows[: min(len(filtered_rows), 200)],
        **result,
        "note": "통계표코드와 통계표명 검색용입니다. query는 API 응답 row에 대해 서버에서 보조 필터링합니다."
    }


@app.get("/bok/statistics/items")
def bok_statistic_items(
    stat_code: str = Query(..., description="통계표코드. 예: 731Y001"),
    start: int = Query(1, ge=1, description="시작건수"),
    end: int = Query(100, ge=1, le=10000, description="종료건수"),
    language: Optional[str] = Query(None, description="언어. kr 또는 en. 미입력 시 BOK_DEFAULT_LANG 사용"),
    response_format: Optional[str] = Query(None, description="응답 형식. json 또는 xml. 미입력 시 BOK_DEFAULT_FORMAT 사용")
):
    """
    한국은행 ECOS 통계 세부항목 목록 조회.
    내부적으로 StatisticItemList를 호출합니다.
    """
    result = call_bok_api(
        service_name="StatisticItemList",
        path_parts=[start, end, stat_code],
        response_format=response_format,
        language=language,
    )

    rows = extract_bok_rows(result.get("data"))

    return {
        "api": "Bank of Korea ECOS",
        "endpoint": "/bok/statistics/items",
        "service": "StatisticItemList",
        "stat_code": stat_code,
        "start": start,
        "end": end,
        "row_count": len(rows),
        "rows": rows[: min(len(rows), 500)],
        **result,
        "note": "통계자료 조회에 필요한 ITEM_CODE1~ITEM_CODE4를 확인하는 용도입니다."
    }


@app.get("/bok/statistics/search")
def bok_statistic_search(
    stat_code: str = Query(..., description="통계표코드. 예: 731Y001"),
    period: str = Query(..., description="주기. A=년, S=반년, Q=분기, M=월, SM=반월, D=일"),
    start_time: str = Query(..., description="시작시점. 예: 202401 또는 20240101"),
    end_time: str = Query(..., description="종료시점. 예: 202412 또는 20241231"),
    item_code1: Optional[str] = Query(None, description="통계항목코드1"),
    item_code2: Optional[str] = Query(None, description="통계항목코드2"),
    item_code3: Optional[str] = Query(None, description="통계항목코드3"),
    item_code4: Optional[str] = Query(None, description="통계항목코드4"),
    start: int = Query(1, ge=1, description="시작건수"),
    end: int = Query(1000, ge=1, le=10000, description="종료건수"),
    language: Optional[str] = Query(None, description="언어. kr 또는 en. 미입력 시 BOK_DEFAULT_LANG 사용"),
    response_format: Optional[str] = Query(None, description="응답 형식. json 또는 xml. 미입력 시 BOK_DEFAULT_FORMAT 사용")
):
    """
    한국은행 ECOS 통계자료 조회.
    내부적으로 StatisticSearch를 호출합니다.
    """
    path_parts = [
        start,
        end,
        stat_code,
        normalize_text(period).upper(),
        start_time,
        end_time,
        item_code1,
        item_code2,
        item_code3,
        item_code4,
    ]

    result = call_bok_api(
        service_name="StatisticSearch",
        path_parts=path_parts,
        response_format=response_format,
        language=language,
    )

    rows = extract_bok_rows(result.get("data"))

    return {
        "api": "Bank of Korea ECOS",
        "endpoint": "/bok/statistics/search",
        "service": "StatisticSearch",
        "stat_code": stat_code,
        "period": normalize_text(period).upper(),
        "start_time": start_time,
        "end_time": end_time,
        "item_codes": [item_code1, item_code2, item_code3, item_code4],
        "start": start,
        "end": end,
        "row_count": len(rows),
        "rows": rows,
        **result,
        "note": (
            "한국은행 ECOS 통계조회 결과입니다. 통계표코드와 항목코드는 "
            "/bok/statistics/tables 및 /bok/statistics/items로 먼저 확인하세요."
        )
    }


@app.get("/bok/statistics/top100")
def bok_key_statistics(
    start: int = Query(1, ge=1, description="시작건수"),
    end: int = Query(100, ge=1, le=1000, description="종료건수"),
    language: Optional[str] = Query(None, description="언어. kr 또는 en. 미입력 시 BOK_DEFAULT_LANG 사용"),
    response_format: Optional[str] = Query(None, description="응답 형식. json 또는 xml. 미입력 시 BOK_DEFAULT_FORMAT 사용")
):
    """
    한국은행 ECOS 100대 통계지표 조회.
    내부적으로 KeyStatisticList를 호출합니다.
    """
    result = call_bok_api(
        service_name="KeyStatisticList",
        path_parts=[start, end],
        response_format=response_format,
        language=language,
    )

    rows = extract_bok_rows(result.get("data"))

    return {
        "api": "Bank of Korea ECOS",
        "endpoint": "/bok/statistics/top100",
        "service": "KeyStatisticList",
        "start": start,
        "end": end,
        "row_count": len(rows),
        "rows": rows,
        **result,
    }


@app.get("/bok/statistics/metadata")
def bok_statistic_metadata(
    stat_code: str = Query(..., description="통계표코드"),
    start: int = Query(1, ge=1, description="시작건수"),
    end: int = Query(100, ge=1, le=1000, description="종료건수"),
    service_name: str = Query("StatisticMeta", description="ECOS 메타데이터 서비스명. 필요 시 조정"),
    language: Optional[str] = Query(None, description="언어. kr 또는 en. 미입력 시 BOK_DEFAULT_LANG 사용"),
    response_format: Optional[str] = Query(None, description="응답 형식. json 또는 xml. 미입력 시 BOK_DEFAULT_FORMAT 사용")
):
    """
    한국은행 ECOS 통계 메타데이터 조회.
    ECOS 서비스명은 운영 중 API 응답에 맞춰 service_name으로 조정할 수 있습니다.
    """
    result = call_bok_api(
        service_name=service_name,
        path_parts=[start, end, stat_code],
        response_format=response_format,
        language=language,
    )

    rows = extract_bok_rows(result.get("data"))

    return {
        "api": "Bank of Korea ECOS",
        "endpoint": "/bok/statistics/metadata",
        "service": service_name,
        "stat_code": stat_code,
        "start": start,
        "end": end,
        "row_count": len(rows),
        "rows": rows,
        **result,
        "note": "메타데이터 서비스명은 ECOS API 제공 범위에 따라 StatisticMeta 등으로 조정할 수 있습니다."
    }


@app.get("/bok/statistics/raw")
def bok_raw(
    service_name: str = Query(..., description="ECOS 서비스명. 예: StatisticTableList, StatisticItemList, StatisticSearch"),
    path: str = Query("", description="서비스명 뒤에 붙일 경로. 예: 1/100/731Y001/D/20250101/20250131/0000001"),
    language: Optional[str] = Query(None, description="언어. kr 또는 en. 미입력 시 BOK_DEFAULT_LANG 사용"),
    response_format: Optional[str] = Query(None, description="응답 형식. json 또는 xml. 미입력 시 BOK_DEFAULT_FORMAT 사용")
):
    """
    한국은행 ECOS API 원시 호출 endpoint.
    GPT 스키마에는 일반적으로 넣지 않아도 됩니다.
    """
    path_parts = [part for part in path.split("/") if part.strip()] if path else []

    result = call_bok_api(
        service_name=service_name,
        path_parts=path_parts,
        response_format=response_format,
        language=language,
    )

    rows = extract_bok_rows(result.get("data"))

    return {
        "api": "Bank of Korea ECOS",
        "endpoint": "/bok/statistics/raw",
        "service": service_name,
        "path": path,
        "row_count": len(rows),
        "sample_rows": rows[:5],
        **result,
    }





# =========================================================
# FSC helpers / endpoints
# =========================================================

def require_fsc_service_key() -> str:
    """
    금융위원회 기업기본정보 API 인증키 확인.
    Render 환경변수 또는 .env 파일에 FSC_SERVICE_KEY를 설정해야 합니다.
    """
    if not FSC_SERVICE_KEY:
        raise HTTPException(
            status_code=500,
            detail="FSC_SERVICE_KEY가 설정되어 있지 않습니다. Render 환경변수 또는 .env 파일을 확인하세요."
        )

    # 공공데이터포털 Encoding 키를 넣은 경우를 대비해 1회 decode합니다.
    return unquote(FSC_SERVICE_KEY)


def normalize_corporate_registration_number(value: Any) -> str:
    """
    법인등록번호에서 숫자만 남깁니다.
    예: 110111-1234567 -> 1101111234567
    """
    if value is None:
        return ""
    return "".join(ch for ch in str(value) if ch.isdigit())


def normalize_fsc_base_date(value: Any) -> str:
    """
    금융위 API 기준일자 YYYYMMDD 형식 보정.
    미입력 시 빈 문자열을 반환합니다.
    """
    if value is None:
        return ""
    return "".join(ch for ch in str(value) if ch.isdigit())


def fsc_clean_params(params: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value
        for key, value in params.items()
        if value is not None and str(value).strip() != ""
    }


def xml_element_to_dict(element: ET.Element) -> Any:
    """
    공공데이터포털 XML 응답을 JSON과 유사한 dict/list 구조로 변환합니다.
    JSON 요청이 XML로 반환되는 예외 케이스를 방어하기 위한 fallback입니다.
    """
    children = list(element)
    if not children:
        return element.text or ""

    result: dict[str, Any] = {}
    for child in children:
        child_value = xml_element_to_dict(child)
        if child.tag in result:
            if not isinstance(result[child.tag], list):
                result[child.tag] = [result[child.tag]]
            result[child.tag].append(child_value)
        else:
            result[child.tag] = child_value
    return result


def parse_fsc_response(res: requests.Response) -> dict[str, Any]:
    """
    FSC API 응답 파싱. resultType=json이 정상 동작하면 JSON을 반환하고,
    JSON 파싱 실패 시 XML fallback을 시도합니다.
    """
    try:
        data = res.json()
        if isinstance(data, dict):
            return data
        return {"data": data}
    except ValueError:
        pass

    try:
        root = ET.fromstring(res.content)
        return {root.tag: xml_element_to_dict(root)}
    except ET.ParseError:
        raise HTTPException(
            status_code=502,
            detail=f"FSC API 응답이 JSON/XML이 아닙니다. 응답 앞부분: {res.text[:500]}"
        )


def call_fsc_api(api_url: str, params: dict[str, Any]) -> dict[str, Any]:
    """
    금융위원회 기업기본정보 API 공통 호출 함수.
    """
    if not api_url:
        raise HTTPException(
            status_code=500,
            detail="FSC API URL이 설정되어 있지 않습니다. Render 환경변수를 확인하세요."
        )

    clean_params = fsc_clean_params(params)
    clean_params["serviceKey"] = require_fsc_service_key()

    # 공공데이터포털 JSON 응답 요청 파라미터. 활용가이드 기준 resultType=xml/json.
    if FSC_PARAM_RESULT_TYPE:
        clean_params.setdefault(FSC_PARAM_RESULT_TYPE, FSC_RESULT_TYPE_VALUE)

    try:
        res = requests.get(api_url, params=clean_params, timeout=30)
        res.raise_for_status()
    except requests.RequestException as e:
        raise HTTPException(
            status_code=502,
            detail=f"FSC API 요청 실패: {str(e)}"
        )

    return parse_fsc_response(res)


def extract_public_data_items(data: Any) -> list[Any]:
    """
    공공데이터포털 계열 API의 response.body.items.item 구조와
    data/list/result 등 여러 응답 구조에서 item 목록을 유연하게 추출합니다.
    JSON/XML 변환 결과를 모두 방어합니다.
    """
    if isinstance(data, list):
        return data

    if not isinstance(data, dict):
        return []

    response = data.get("response")
    if isinstance(response, dict):
        body = response.get("body")
        if isinstance(body, dict):
            items = body.get("items")
            if isinstance(items, dict):
                item = items.get("item")
                if isinstance(item, list):
                    return item
                if isinstance(item, dict):
                    return [item]
            if isinstance(items, list):
                return items

    for key in ["items", "item", "data", "list", "result", "results", "output", "OutBlock_1", "OutBlock"]:
        value = data.get(key)
        if isinstance(value, list):
            return value
        if isinstance(value, dict):
            return [value]

    for value in data.values():
        if isinstance(value, dict):
            nested = extract_public_data_items(value)
            if nested:
                return nested

    return []


def get_public_data_result(data: Any) -> dict[str, Any]:
    """공공데이터포털 표준 응답의 header/body 메타데이터를 정리합니다."""
    if not isinstance(data, dict):
        return {}

    response = data.get("response")
    if not isinstance(response, dict):
        return {}

    header = response.get("header") or {}
    body = response.get("body") or {}

    return {
        "result_code": header.get("resultCode"),
        "result_message": header.get("resultMsg"),
        "page_no": body.get("pageNo"),
        "num_of_rows": body.get("numOfRows"),
        "total_count": body.get("totalCount"),
    }


def build_fsc_query_params(
    company_name: Optional[str],
    corporate_registration_number: Optional[str],
    business_registration_number: Optional[str],
    base_date: Optional[str],
    page_no: int,
    num_of_rows: int,
    api_kind: str = "overview",
    extra_params: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """
    금융위 기업기본정보 API 요청 파라미터 생성.

    활용가이드상 공통 필수값: pageNo, numOfRows, resultType, serviceKey.
    검색조건은 모두 선택값이며, 상세기능별로 아래 항목을 사용합니다.
    - 기업개요조회: crno, corpNm / 요청 예제: fnccmpNm
    - 계열회사조회: basDt, crno, afilCmpyNm / 요청 예제: fnccmpNm
    - 연결대상종속기업조회: basDt, crno, sbrdEnpNm / 요청 예제: fnccmpNm

    호환성을 높이기 위해 회사명은 기본 fnccmpNm과 상세기능별 공식 명칭을 함께 전송합니다.
    """
    corp_reg_no = normalize_corporate_registration_number(corporate_registration_number)
    business_no = normalize_business_number(business_registration_number)
    company_name_clean = normalize_text(company_name)
    base_date_clean = normalize_fsc_base_date(base_date)

    params: dict[str, Any] = {
        FSC_PARAM_PAGE_NO: page_no,
        FSC_PARAM_NUM_OF_ROWS: num_of_rows,
        FSC_PARAM_RESULT_TYPE: FSC_RESULT_TYPE_VALUE,
    }

    if base_date_clean:
        params[FSC_PARAM_BASE_DATE] = base_date_clean
    if corp_reg_no:
        params[FSC_PARAM_CORP_REG_NO] = corp_reg_no
    if business_no:
        params[FSC_PARAM_BUSINESS_NO] = business_no

    if company_name_clean:
        # 활용가이드 요청 예제의 회사명 파라미터
        params[FSC_PARAM_COMPANY_NAME] = company_name_clean
        params.setdefault("fnccmpNm", company_name_clean)

        # 상세기능별 공식 요청 항목명도 함께 전송해 API 버전/문서 차이를 흡수
        if api_kind == "overview":
            params.setdefault("corpNm", company_name_clean)
        elif api_kind == "affiliates":
            params.setdefault("afilCmpyNm", company_name_clean)
        elif api_kind == "subsidiaries":
            params.setdefault("sbrdEnpNm", company_name_clean)

    if extra_params:
        params.update(extra_params)

    return fsc_clean_params(params)


def normalize_fsc_company_item(item: dict[str, Any]) -> dict[str, Any]:
    """
    금융위 기업기본정보 기업개요 응답의 주요 필드를 표준화하고 raw를 보존합니다.
    활용가이드 기준 주요 필드: crno, corpNm, corpEnsnNm, enpRprFnm, bzno,
    enpBsadr, enpDtadr, sicNm, enpEstbDt, enpStacMm, 상장일자, 종업원수,
    회계감사인, 감사의견, 주요사업, fssCorpUnqNo 등.
    """
    if not isinstance(item, dict):
        return {"raw": item}

    return {
        "base_date": pick_first(item, "basDt", "baseDate", "기준일자", "기준일"),
        "company_name": pick_first(item, "corpNm", "enpPbanCmpyNm", "corpName", "crpNm", "기업명", "회사명", "법인명"),
        "company_english_name": pick_first(item, "corpEnsnNm", "corpEnNm", "companyEnglishName"),
        "corporate_registration_number": pick_first(item, "crno", "jurirno", "corpRegNo", "법인등록번호"),
        "business_registration_number": pick_first(item, "bzno", "bzrno", "bizrNo", "brno", "사업자등록번호"),
        "representative": pick_first(item, "enpRprFnm", "rprsvNm", "reprNm", "ceoNm", "대표자명", "대표자"),
        "market_registration_code": pick_first(item, "corpRegMrktDcd", "marketRegistrationCode"),
        "market_registration_name": pick_first(item, "corpRegMrktDcdNm", "marketRegistrationName"),
        "corporation_type_code": pick_first(item, "corpDcd", "corporationTypeCode"),
        "corporation_type_name": pick_first(item, "corpDcdNm", "corporationTypeName"),
        "postal_code": pick_first(item, "enpOzpno", "postalCode"),
        "address": pick_first(item, "enpBsadr", "address", "기본주소"),
        "detail_address": pick_first(item, "enpDtadr", "detailAddress", "상세주소"),
        "homepage_url": pick_first(item, "enpHmpgUrl", "homepageUrl"),
        "phone_number": pick_first(item, "enpTlno", "phoneNumber"),
        "fax_number": pick_first(item, "enpFxno", "faxNumber"),
        "industry": pick_first(item, "sicNm", "indutyNm", "indutyCdNm", "업종명", "업종"),
        "establishment_date": pick_first(item, "enpEstbDt", "estbDt", "fndnDt", "설립일자", "설립일"),
        "fiscal_year_end_month": pick_first(item, "enpStacMm", "settlementMonth"),
        "exchange_listing_date": pick_first(item, "enpXchgLstgDt"),
        "exchange_delisting_date": pick_first(item, "enpXchgLstgAbolDt"),
        "kosdaq_listing_date": pick_first(item, "enpKosdaqLstgDt"),
        "kosdaq_delisting_date": pick_first(item, "enpKosdaqLstgAbolDt"),
        "konex_listing_date": pick_first(item, "enpKrxLstgDt"),
        "konex_delisting_date": pick_first(item, "enpKrxLstgAbolDt"),
        "sme_yn": pick_first(item, "smenpYn"),
        "main_bank": pick_first(item, "enpMntrBnkNm"),
        "employee_count": pick_first(item, "enpEmpeCnt", "empCnt", "employeeCnt", "종업원수"),
        "average_service_years": pick_first(item, "empeAvgCnwkTermCtt"),
        "average_salary_amount": pick_first(item, "enpPn1AvgSlryAmt"),
        "auditor_name": pick_first(item, "actnAudpnNm"),
        "audit_opinion": pick_first(item, "audtRptOpnnCtt"),
        "main_business": pick_first(item, "enpMainBizNm", "mainBiz", "mnBiz", "주요사업", "주요영업"),
        "fss_corp_unique_number": pick_first(item, "fssCorpUnqNo"),
        "fss_corp_change_date": pick_first(item, "fssCorpChgDtm"),
        "first_open_date": pick_first(item, "fstOpegDt"),
        "last_open_date": pick_first(item, "lastOpegDt"),
        "raw": item,
    }


def normalize_fsc_affiliate_item(item: dict[str, Any]) -> dict[str, Any]:
    """금융위 기업기본정보 계열회사 응답을 정규화합니다."""
    if not isinstance(item, dict):
        return {"raw": item}

    return {
        "base_date": pick_first(item, "basDt", "baseDate", "기준일자", "기준일"),
        "parent_corporate_registration_number": pick_first(item, "crno", "jurirno", "corpRegNo", "법인등록번호"),
        "affiliate_company_name": pick_first(item, "afilCmpyNm", "aflCoNm", "relCoNm", "계열회사명"),
        "affiliate_corporate_registration_number": pick_first(item, "afilCmpyCrno", "affiliateCrno", "계열회사법인등록번호"),
        "listed_status": pick_first(item, "lstgYn", "listedYn", "상장여부"),
        "raw": item,
    }


def normalize_fsc_subsidiary_item(item: dict[str, Any]) -> dict[str, Any]:
    """금융위 기업기본정보 연결대상 종속기업 응답을 정규화합니다."""
    if not isinstance(item, dict):
        return {"raw": item}

    return {
        "base_date": pick_first(item, "basDt", "baseDate", "기준일자", "기준일"),
        "parent_corporate_registration_number": pick_first(item, "crno", "jurirno", "corpRegNo", "법인등록번호"),
        "subsidiary_name": pick_first(item, "sbrdEnpNm", "subsidiaryNm", "종속기업명"),
        "subsidiary_establishment_date": pick_first(item, "sbrdEnpEstbDt", "subsidiaryEstablishmentDate"),
        "subsidiary_address": pick_first(item, "sbrdEnpAdr", "sbrdEnpadr", "subsidiaryAddress"),
        "subsidiary_main_business": pick_first(item, "sbrdEnpMainBizCtt", "subsidiaryMainBusiness"),
        "subsidiary_latest_total_assets": pick_first(item, "sbrdEnpLtstEbzyrTastAmt", "subsidiaryLatestTotalAssets"),
        "control_basis": pick_first(item, "dntRltBsisCtt", "controlBasis"),
        "major_subsidiary_yn": pick_first(item, "mainSbrdEnpYnCtt", "majorSubsidiaryYn"),
        "raw": item,
    }


def require_fsc_lookup_key(
    company_name: Optional[str],
    corporate_registration_number: Optional[str],
    business_registration_number: Optional[str],
) -> None:
    if not company_name and not corporate_registration_number and not business_registration_number:
        raise HTTPException(
            status_code=400,
            detail="company_name, corporate_registration_number, business_registration_number 중 하나는 필요합니다."
        )


def pick_first_fsc_crno(overview: dict[str, Any]) -> str:
    """company-profile에서 기업개요 결과의 첫 번째 법인등록번호를 추출합니다."""
    companies = overview.get("companies") or []
    if not companies:
        return ""
    first = companies[0]
    if not isinstance(first, dict):
        return ""
    return normalize_corporate_registration_number(first.get("corporate_registration_number"))


@app.get("/fsc/company-overview")
def fsc_company_overview(
    company_name: Optional[str] = Query(None, description="기업명. 예: 삼성전자"),
    corporate_registration_number: Optional[str] = Query(None, description="법인등록번호"),
    business_registration_number: Optional[str] = Query(None, description="사업자등록번호"),
    base_date: Optional[str] = Query(None, description="기준일자 YYYYMMDD"),
    page_no: int = Query(1, ge=1, description="페이지 번호"),
    num_of_rows: int = Query(10, ge=1, le=100, description="한 페이지 결과 수")
):
    """
    금융위원회 기업기본정보 중 기업개요 조회.
    회사명, 법인등록번호 또는 사업자등록번호 기준으로 기업 기본정보를 확인합니다.
    """
    require_fsc_lookup_key(company_name, corporate_registration_number, business_registration_number)

    params = build_fsc_query_params(
        company_name=company_name,
        corporate_registration_number=corporate_registration_number,
        business_registration_number=business_registration_number,
        base_date=base_date,
        page_no=page_no,
        num_of_rows=num_of_rows,
        api_kind="overview",
    )

    data = call_fsc_api(FSC_COMPANY_OVERVIEW_URL, params)
    items = extract_public_data_items(data)
    companies = [normalize_fsc_company_item(item) for item in items]

    return {
        "company_name": company_name,
        "corporate_registration_number": normalize_corporate_registration_number(corporate_registration_number),
        "business_registration_number": normalize_business_number(business_registration_number),
        "base_date": normalize_fsc_base_date(base_date),
        "request_params": {k: v for k, v in params.items() if k != "serviceKey"},
        "api_result": get_public_data_result(data),
        "count": len(companies),
        "companies": companies,
        "raw": data,
        "note": (
            "금융위원회 기업기본정보 API 결과입니다. 실시간 데이터가 아니므로 중요 판단 시 DART 원문, "
            "등기사항증명서, 감사보고서 등 원천자료 확인이 필요합니다."
        ),
    }


@app.get("/fsc/company-affiliates")
def fsc_company_affiliates(
    company_name: Optional[str] = Query(None, description="기업명. 예: 삼성전자"),
    corporate_registration_number: Optional[str] = Query(None, description="법인등록번호"),
    business_registration_number: Optional[str] = Query(None, description="사업자등록번호"),
    base_date: Optional[str] = Query(None, description="기준일자 YYYYMMDD"),
    page_no: int = Query(1, ge=1, description="페이지 번호"),
    num_of_rows: int = Query(20, ge=1, le=100, description="한 페이지 결과 수")
):
    """
    금융위원회 기업기본정보 중 계열회사 현황 조회.
    """
    require_fsc_lookup_key(company_name, corporate_registration_number, business_registration_number)

    params = build_fsc_query_params(
        company_name=company_name,
        corporate_registration_number=corporate_registration_number,
        business_registration_number=business_registration_number,
        base_date=base_date,
        page_no=page_no,
        num_of_rows=num_of_rows,
        api_kind="affiliates",
    )

    data = call_fsc_api(FSC_AFFILIATES_URL, params)
    items = extract_public_data_items(data)
    affiliates = [normalize_fsc_affiliate_item(item) for item in items]

    return {
        "company_name": company_name,
        "corporate_registration_number": normalize_corporate_registration_number(corporate_registration_number),
        "business_registration_number": normalize_business_number(business_registration_number),
        "base_date": normalize_fsc_base_date(base_date),
        "request_params": {k: v for k, v in params.items() if k != "serviceKey"},
        "api_result": get_public_data_result(data),
        "count": len(affiliates),
        "affiliates": affiliates,
        "raw": data,
        "note": (
            "금융위원회 기업기본정보 API의 계열회사 현황입니다. 특수관계자 검토 시 DART 공시, "
            "공정위 기업집단 자료, 회사 제공 특수관계자 리스트와 대조하세요."
        ),
    }


@app.get("/fsc/company-subsidiaries")
def fsc_company_subsidiaries(
    company_name: Optional[str] = Query(None, description="기업명. 예: 삼성전자"),
    corporate_registration_number: Optional[str] = Query(None, description="법인등록번호"),
    business_registration_number: Optional[str] = Query(None, description="사업자등록번호"),
    base_date: Optional[str] = Query(None, description="기준일자 YYYYMMDD"),
    page_no: int = Query(1, ge=1, description="페이지 번호"),
    num_of_rows: int = Query(20, ge=1, le=100, description="한 페이지 결과 수")
):
    """
    금융위원회 기업기본정보 중 연결대상 종속기업 조회.
    """
    require_fsc_lookup_key(company_name, corporate_registration_number, business_registration_number)

    params = build_fsc_query_params(
        company_name=company_name,
        corporate_registration_number=corporate_registration_number,
        business_registration_number=business_registration_number,
        base_date=base_date,
        page_no=page_no,
        num_of_rows=num_of_rows,
        api_kind="subsidiaries",
    )

    data = call_fsc_api(FSC_SUBSIDIARIES_URL, params)
    items = extract_public_data_items(data)
    subsidiaries = [normalize_fsc_subsidiary_item(item) for item in items]

    return {
        "company_name": company_name,
        "corporate_registration_number": normalize_corporate_registration_number(corporate_registration_number),
        "business_registration_number": normalize_business_number(business_registration_number),
        "base_date": normalize_fsc_base_date(base_date),
        "request_params": {k: v for k, v in params.items() if k != "serviceKey"},
        "api_result": get_public_data_result(data),
        "count": len(subsidiaries),
        "subsidiaries": subsidiaries,
        "raw": data,
        "note": (
            "금융위원회 기업기본정보 API의 연결대상 종속기업 정보입니다. 최종 연결범위 판단은 "
            "사업보고서 연결재무제표 주석, 지배력 판단 근거, 감사보고서 원문 확인이 필요합니다."
        ),
    }


@app.get("/fsc/company-profile")
def fsc_company_profile(
    company_name: Optional[str] = Query(None, description="기업명. 예: 삼성전자"),
    corporate_registration_number: Optional[str] = Query(None, description="법인등록번호"),
    business_registration_number: Optional[str] = Query(None, description="사업자등록번호"),
    base_date: Optional[str] = Query(None, description="기준일자 YYYYMMDD"),
    include_affiliates: bool = Query(True, description="계열회사 현황 포함 여부"),
    include_subsidiaries: bool = Query(True, description="연결대상 종속기업 포함 여부"),
    num_of_rows: int = Query(20, ge=1, le=100, description="계열/종속기업 최대 조회 건수")
):
    """
    기업개요, 계열회사, 종속기업을 한 번에 조회하는 통합 endpoint.
    Core GPT뿐 아니라 Entity & Risk 전용 GPT에서 사용하기 좋습니다.

    회사명만 입력된 경우 기업개요에서 첫 번째 법인등록번호(crno)를 추출해
    계열회사/종속기업 조회에 우선 사용합니다.
    """
    require_fsc_lookup_key(company_name, corporate_registration_number, business_registration_number)

    overview = fsc_company_overview(
        company_name=company_name,
        corporate_registration_number=corporate_registration_number,
        business_registration_number=business_registration_number,
        base_date=base_date,
        page_no=1,
        num_of_rows=10,
    )

    resolved_crno = normalize_corporate_registration_number(corporate_registration_number) or pick_first_fsc_crno(overview)

    affiliates = None
    subsidiaries = None
    api_status = [{"endpoint": "/fsc/company-overview", "status": "ok", "resolved_crno": resolved_crno}]

    if include_affiliates:
        if FSC_AFFILIATES_URL:
            try:
                affiliates = fsc_company_affiliates(
                    company_name=None if resolved_crno else company_name,
                    corporate_registration_number=resolved_crno or corporate_registration_number,
                    business_registration_number=business_registration_number,
                    base_date=base_date,
                    page_no=1,
                    num_of_rows=num_of_rows,
                )
                api_status.append({"endpoint": "/fsc/company-affiliates", "status": "ok"})
            except HTTPException as e:
                api_status.append({"endpoint": "/fsc/company-affiliates", "status": "error", "detail": e.detail})
        else:
            api_status.append({"endpoint": "/fsc/company-affiliates", "status": "skipped", "reason": "FSC_AFFILIATES_URL is not configured"})

    if include_subsidiaries:
        if FSC_SUBSIDIARIES_URL:
            try:
                subsidiaries = fsc_company_subsidiaries(
                    company_name=None if resolved_crno else company_name,
                    corporate_registration_number=resolved_crno or corporate_registration_number,
                    business_registration_number=business_registration_number,
                    base_date=base_date,
                    page_no=1,
                    num_of_rows=num_of_rows,
                )
                api_status.append({"endpoint": "/fsc/company-subsidiaries", "status": "ok"})
            except HTTPException as e:
                api_status.append({"endpoint": "/fsc/company-subsidiaries", "status": "error", "detail": e.detail})
        else:
            api_status.append({"endpoint": "/fsc/company-subsidiaries", "status": "skipped", "reason": "FSC_SUBSIDIARIES_URL is not configured"})

    return {
        "company_name": company_name,
        "corporate_registration_number": normalize_corporate_registration_number(corporate_registration_number),
        "resolved_corporate_registration_number": resolved_crno,
        "business_registration_number": normalize_business_number(business_registration_number),
        "base_date": normalize_fsc_base_date(base_date),
        "overview": overview,
        "affiliates": affiliates,
        "subsidiaries": subsidiaries,
        "api_status": api_status,
        "note": (
            "금융위원회 기업기본정보 통합 조회 결과입니다. 계열회사와 연결대상 종속기업 정보는 "
            "감사/FDD/특수관계자 검토의 1차 스크리닝 자료로 사용하고, 최종 판단은 원천자료로 확인하세요."
        ),
    }


@app.get("/fsc/raw")
def fsc_raw(
    api_type: str = Query(..., description="API 유형: OVERVIEW, AFFILIATES, SUBSIDIARIES"),
    company_name: Optional[str] = Query(None, description="기업명. 예: 삼성전자"),
    corporate_registration_number: Optional[str] = Query(None, description="법인등록번호"),
    business_registration_number: Optional[str] = Query(None, description="사업자등록번호"),
    base_date: Optional[str] = Query(None, description="기준일자 YYYYMMDD"),
    page_no: int = Query(1, ge=1),
    num_of_rows: int = Query(5, ge=1, le=100)
):
    """
    금융위 API 응답 구조 확인용 원시 응답 endpoint.
    GPT 스키마에는 일반적으로 넣지 않아도 됩니다.
    """
    api_type_upper = normalize_text(api_type).upper()
    api_map = {
        "OVERVIEW": (FSC_COMPANY_OVERVIEW_URL, "overview"),
        "COMPANY_OVERVIEW": (FSC_COMPANY_OVERVIEW_URL, "overview"),
        "AFFILIATES": (FSC_AFFILIATES_URL, "affiliates"),
        "COMPANY_AFFILIATES": (FSC_AFFILIATES_URL, "affiliates"),
        "SUBSIDIARIES": (FSC_SUBSIDIARIES_URL, "subsidiaries"),
        "COMPANY_SUBSIDIARIES": (FSC_SUBSIDIARIES_URL, "subsidiaries"),
    }

    api_entry = api_map.get(api_type_upper)
    if not api_entry:
        raise HTTPException(
            status_code=400,
            detail="api_type은 OVERVIEW, AFFILIATES, SUBSIDIARIES 중 하나여야 합니다."
        )

    api_url, api_kind = api_entry
    params = build_fsc_query_params(
        company_name=company_name,
        corporate_registration_number=corporate_registration_number,
        business_registration_number=business_registration_number,
        base_date=base_date,
        page_no=page_no,
        num_of_rows=num_of_rows,
        api_kind=api_kind,
    )

    data = call_fsc_api(api_url, params)
    items = extract_public_data_items(data)

    return {
        "api_type": api_type_upper,
        "params_used": {k: v for k, v in params.items()},
        "api_result": get_public_data_result(data),
        "item_count": len(items),
        "sample_items": items[:5],
        "raw": data,
    }



# =========================================================
# FSC financial information helpers / endpoints
# =========================================================

def require_fsc_fin_service_key() -> str:
    """
    금융위원회 기업 재무정보 API 인증키 확인.
    FSC_FIN_SERVICE_KEY가 없으면 기존 FSC_SERVICE_KEY를 재사용합니다.
    """
    if not FSC_FIN_SERVICE_KEY:
        raise HTTPException(
            status_code=500,
            detail="FSC_FIN_SERVICE_KEY 또는 FSC_SERVICE_KEY가 설정되어 있지 않습니다. Render 환경변수를 확인하세요."
        )
    return unquote(FSC_FIN_SERVICE_KEY)


def build_fsc_fin_params(
    base_date: Optional[str],
    corporate_registration_number: Optional[str],
    business_registration_number: Optional[str],
    company_name: Optional[str],
    page_no: int,
    num_of_rows: int,
    extra_params: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """
    금융위원회 기업 재무정보 API 요청 파라미터 생성.

    공통 파라미터:
    - serviceKey
    - pageNo
    - numOfRows
    - resultType

    검색 파라미터는 API 문서/버전 차이를 흡수하기 위해 basDt, crno, bzno, corpNm, fnccmpNm을 유연하게 사용합니다.
    """
    params: dict[str, Any] = {
        FSC_FIN_PARAM_PAGE_NO: page_no,
        FSC_FIN_PARAM_NUM_OF_ROWS: num_of_rows,
        FSC_FIN_PARAM_RESULT_TYPE: FSC_FIN_RESULT_TYPE_VALUE,
    }

    base_date_clean = normalize_fsc_base_date(base_date)
    crno_clean = normalize_corporate_registration_number(corporate_registration_number)
    bzno_clean = normalize_business_number(business_registration_number)
    company_name_clean = normalize_text(company_name)

    if base_date_clean:
        params["basDt"] = base_date_clean
    if crno_clean:
        params["crno"] = crno_clean
    if bzno_clean:
        params["bzno"] = bzno_clean
    if company_name_clean:
        params["corpNm"] = company_name_clean
        params["fnccmpNm"] = company_name_clean

    if extra_params:
        params.update(extra_params)

    return {
        key: value
        for key, value in params.items()
        if value is not None and str(value).strip() != ""
    }


def call_fsc_fin_api(api_url: str, params: dict[str, Any]) -> dict[str, Any]:
    """
    금융위원회 기업 재무정보 API 공통 호출 함수.
    """
    if not api_url:
        raise HTTPException(
            status_code=500,
            detail="FSC 기업 재무정보 API URL이 설정되어 있지 않습니다. Render 환경변수를 확인하세요."
        )

    clean_params = {
        key: value
        for key, value in params.items()
        if value is not None and str(value).strip() != ""
    }
    clean_params["serviceKey"] = require_fsc_fin_service_key()
    clean_params.setdefault(FSC_FIN_PARAM_RESULT_TYPE, FSC_FIN_RESULT_TYPE_VALUE)

    try:
        res = requests.get(api_url, params=clean_params, timeout=30)
        res.raise_for_status()
    except requests.RequestException as e:
        raise HTTPException(
            status_code=502,
            detail=f"FSC 기업 재무정보 API 요청 실패: {str(e)}"
        )

    return parse_fsc_response(res)


def fsc_fin_income_statement_url_candidates(api_url: Optional[str] = None) -> list[str]:
    """
    손익계산서조회 URL 후보 목록을 반환합니다.
    일부 Render 환경변수에 잘못된 URL이 들어가면 기본 URL 후보로 fallback합니다.
    """
    candidates = [
        normalize_text(api_url),
        normalize_text(FSC_FIN_INCOME_STATEMENT_URL),
        f"{FSC_FIN_BASE_SERVICE_URL}/getIncoStat_V2",
        f"{FSC_FIN_BASE_SERVICE_URL}/getIncoStat",
        f"{FSC_FIN_BASE_SERVICE_URL}/getIncoStatInfo_V2",
    ]

    # 공공데이터 문서에는 http 예시도 존재하므로 404 디버깅용 fallback 후보에 포함합니다.
    http_base = FSC_FIN_BASE_SERVICE_URL.replace("https://", "http://")
    candidates.extend([
        f"{http_base}/getIncoStat_V2",
        f"{http_base}/getIncoStat",
    ])

    unique: list[str] = []
    seen = set()
    for url in candidates:
        if url and url not in seen:
            unique.append(url)
            seen.add(url)
    return unique


def call_fsc_fin_api_with_fallback(api_urls: list[str], params: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """
    금융위원회 기업 재무정보 API를 여러 URL 후보로 순차 호출합니다.
    주로 손익계산서조회 404 Not Found 원인 파악 및 URL fallback에 사용합니다.
    """
    if not api_urls:
        raise HTTPException(
            status_code=500,
            detail="FSC 기업 재무정보 API URL 후보가 없습니다."
        )

    clean_params = {
        key: value
        for key, value in params.items()
        if value is not None and str(value).strip() != ""
    }
    clean_params["serviceKey"] = require_fsc_fin_service_key()
    clean_params.setdefault(FSC_FIN_PARAM_RESULT_TYPE, FSC_FIN_RESULT_TYPE_VALUE)

    attempts = []
    last_error = None

    for candidate_url in api_urls:
        try:
            res = requests.get(candidate_url, params=clean_params, timeout=30)
            attempts.append({
                "url": candidate_url,
                "status_code": res.status_code,
                "content_type": res.headers.get("content-type"),
                "ok": 200 <= res.status_code < 300,
            })
            res.raise_for_status()
            data = parse_fsc_response(res)
            return data, {
                "selected_url": candidate_url,
                "attempts": attempts,
                "fallback_used": candidate_url != api_urls[0],
            }
        except requests.RequestException as e:
            last_error = e
            continue

    raise HTTPException(
        status_code=502,
        detail={
            "message": "FSC 기업 재무정보 API 요청 실패: 모든 URL 후보가 실패했습니다.",
            "last_error": str(last_error),
            "attempts": attempts,
            "hint": (
                "손익계산서조회는 공공데이터 문서상 getIncoStat_V2입니다. "
                "Render 환경변수 FSC_FIN_INCOME_STATEMENT_URL이 잘못 설정되어 있으면 삭제하거나 "
                "https://apis.data.go.kr/1160100/service/GetFinaStatInfoService_V2/getIncoStat_V2 로 설정하세요."
            ),
        }
    )


def normalize_fsc_financial_item(item: dict[str, Any]) -> dict[str, Any]:
    """
    금융위원회 기업 재무정보 응답을 느슨하게 표준화합니다.
    상세 필드명은 API 응답 원문 raw를 우선 보존합니다.
    """
    if not isinstance(item, dict):
        return {"raw": item}

    return {
        "base_date": pick_first(item, "basDt", "baseDate", "기준일자"),
        "business_year": pick_first(item, "bizYear", "bsnsYear", "사업연도", "회계연도"),
        "corporate_registration_number": pick_first(item, "crno", "법인등록번호"),
        "business_registration_number": pick_first(item, "bzno", "bzrno", "brno", "사업자등록번호"),
        "company_name": pick_first(item, "corpNm", "fnccmpNm", "enpNm", "기업명", "회사명"),
        "financial_statement_type": pick_first(item, "fnclDcdNm", "fnclDcd", "fsDiv", "fsNm", "stmtType", "재무제표구분", "재무제표명"),
        "account_name": pick_first(item, "acitNm", "accountNm", "acntNm", "acctNm", "계정과목명", "계정명"),
        "account_code": pick_first(item, "acitId", "accountCd", "acntCd", "acctCd", "계정과목코드"),
        "current_amount": pick_first(item, "crtmAcitAmt", "enpSaleAmt", "thstrmAmt", "curAmt", "thisTermAmt", "당기금액", "금액"),
        "previous_amount": pick_first(item, "pvtrAcitAmt", "frmtrmAmt", "prevAmt", "formerTermAmt", "전기금액"),
        "before_previous_amount": pick_first(item, "bpvtrAcitAmt", "bfefrmtrmAmt", "beforeFormerTermAmt", "전전기금액"),
        "quarter_amount": pick_first(item, "thqrAcitAmt"),
        "previous_quarter_amount": pick_first(item, "lsqtAcitAmt"),
        "revenue": pick_first(item, "enpSaleAmt"),
        "operating_profit": pick_first(item, "enpBzopPft"),
        "pre_tax_profit": pick_first(item, "iclsPalClcAmt"),
        "net_income": pick_first(item, "enpCrtmNpf"),
        "total_assets": pick_first(item, "enpTastAmt"),
        "total_liabilities": pick_first(item, "enpTdbtAmt"),
        "total_equity": pick_first(item, "enpTcptAmt"),
        "capital": pick_first(item, "enpCptlAmt"),
        "debt_ratio": pick_first(item, "fnclDebtRto"),
        "currency": pick_first(item, "curCd", "currency", "통화"),
        "raw": item,
    }


def normalize_match_name(value: Any) -> str:
    """회사명 비교용 정규화. 공백과 일부 법인 표기를 제거합니다."""
    text = normalize_text(value)
    for token in ["주식회사", "(주)", "㈜", "유한회사", " "]:
        text = text.replace(token, "")
    return text.lower()


def is_zero_like_identifier(value: Any) -> bool:
    """0000000000000처럼 0으로만 이루어진 식별자는 유효한 회사 식별자로 보지 않습니다."""
    text = normalize_text(value)
    return text != "" and set(text) == {"0"}


def select_best_fsc_overview_company(companies: list[Any], company_name: Optional[str]) -> Optional[dict[str, Any]]:
    """금융위 기업개요 후보 중 회사명 기준으로 가장 적절한 1건을 선택합니다."""
    normalized_companies = [c for c in companies if isinstance(c, dict)]
    if not normalized_companies:
        return None

    q = normalize_match_name(company_name)
    if not q:
        return normalized_companies[0]

    for company in normalized_companies:
        name = normalize_match_name(company.get("company_name"))
        if name == q:
            return company

    for company in normalized_companies:
        name = normalize_match_name(company.get("company_name"))
        if q and (q in name or name in q):
            return company

    return normalized_companies[0]


def extract_year_digits(value: Any) -> str:
    """
    사업연도/기준일에서 4자리 연도를 추출합니다.
    예: 2025, 2025-12-31, 20251231 -> 2025
    """
    text = normalize_text(value)
    match = re.search(r"(19|20)\d{2}", text)
    return match.group(0) if match else ""


def infer_fsc_financial_year(item: dict[str, Any]) -> str:
    """FSC 재무정보 row의 사업연도를 business_year 또는 base_date에서 추정합니다."""
    return (
        extract_year_digits(item.get("business_year"))
        or extract_year_digits(item.get("base_date"))
        or extract_year_digits((item.get("raw") or {}).get("bizYear"))
        or extract_year_digits((item.get("raw") or {}).get("basDt"))
    )


def normalize_optional_year(value: Any) -> str:
    """사용자가 입력한 사업연도/기준연도 값을 4자리 연도로 보정합니다."""
    return extract_year_digits(value)


def filter_fsc_financials_by_year(
    financials: list[dict[str, Any]],
    business_year: Optional[str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """
    매칭된 FSC 재무정보 중 요청 사업연도와 일치하는 row만 선별합니다.
    business_year가 없으면 전체를 반환합니다.
    """
    requested_year = normalize_optional_year(business_year)
    if not requested_year:
        return financials, [], {
            "requested_business_year": None,
            "year_filter_applied": False,
            "matched_year_count": len(financials),
            "excluded_by_year_count": 0,
        }

    included: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []

    for item in financials:
        row_year = infer_fsc_financial_year(item)
        item_with_year = {**item, "inferred_business_year": row_year}
        if row_year == requested_year:
            included.append(item_with_year)
        else:
            excluded.append(item_with_year)

    return included, excluded, {
        "requested_business_year": requested_year,
        "year_filter_applied": True,
        "matched_year_count": len(included),
        "excluded_by_year_count": len(excluded),
        "message": (
            "요청 사업연도와 일치하는 FSC 재무정보만 결과에 포함했습니다."
            if included else
            "회사 식별값은 매칭되었으나 요청 사업연도와 일치하는 FSC 재무정보는 확인되지 않았습니다."
        ),
    }


def summarize_fsc_financial_periods(financials: list[dict[str, Any]]) -> dict[str, Any]:
    """
    매칭된 FSC 재무정보의 사업연도/기준일 분포와 최신연도 row를 요약합니다.
    GPT가 첫 페이지 일부 기간만 보고 최신 자료가 없다고 오판하지 않도록 보조 메타데이터를 제공합니다.
    """
    years: set[str] = set()
    base_dates: set[str] = set()

    for item in financials:
        year = infer_fsc_financial_year(item)
        if year:
            years.add(year)
        base_date = normalize_text(item.get("base_date"))
        if base_date:
            base_dates.add(base_date)

    sorted_years = sorted(years)
    latest_year = sorted_years[-1] if sorted_years else None

    latest_items = []
    if latest_year:
        latest_items = [
            {**item, "inferred_business_year": infer_fsc_financial_year(item)}
            for item in financials
            if infer_fsc_financial_year(item) == latest_year
        ]

    return {
        "available_business_years": sorted_years,
        "latest_business_year": latest_year,
        "available_base_dates": sorted(base_dates),
        "latest_items_count": len(latest_items),
        "latest_items_sample": latest_items[:20],
        "note": (
            "FSC 재무정보는 페이지 기반으로 반환되므로, 최신연도 확인을 위해 서버가 기본 조회 건수를 보정할 수 있습니다. "
            "요청 사업연도가 명시된 경우 해당 연도와 일치하는 row만 사용하세요."
        ),
    }


def should_auto_expand_fsc_financial_query(
    page_no: int,
    num_of_rows: int,
    business_year: Optional[str],
) -> bool:
    """
    회사명 조회 시 첫 페이지 10건만 받아 과거연도만 노출되는 문제를 줄이기 위해
    기본 조회 범위를 안전하게 확장합니다.
    """
    if page_no != 1:
        return False
    if business_year:
        return True
    return num_of_rows < 100



def resolve_fsc_financial_lookup_identity(
    company_name: Optional[str],
    corporate_registration_number: Optional[str],
    business_registration_number: Optional[str],
    base_date: Optional[str],
) -> dict[str, Any]:
    """
    FSC 재무정보 조회 전 회사명만 입력된 경우 금융위 기업개요를 통해 crno/bzno를 보강합니다.
    재무정보 API 결과 검증에 사용할 resolved identity를 반환합니다.
    """
    requested_company_name = normalize_text(company_name)
    requested_crno = normalize_corporate_registration_number(corporate_registration_number)
    requested_bzno = normalize_business_number(business_registration_number)

    identity = {
        "input_company_name": requested_company_name,
        "input_corporate_registration_number": requested_crno,
        "input_business_registration_number": requested_bzno,
        "resolved_company_name": requested_company_name,
        "resolved_corporate_registration_number": requested_crno,
        "resolved_business_registration_number": requested_bzno,
        "resolution_source": "input",
        "resolution_status": "not_needed" if (requested_crno or requested_bzno) else "not_attempted",
        "overview_match": None,
        "overview_error": None,
    }

    if requested_company_name and not requested_crno and not requested_bzno:
        try:
            overview = fsc_company_overview(
                company_name=requested_company_name,
                corporate_registration_number=None,
                business_registration_number=None,
                base_date=base_date,
                page_no=1,
                num_of_rows=10,
            )
            companies = overview.get("companies") or []
            selected = select_best_fsc_overview_company(companies, requested_company_name)
            if selected:
                resolved_crno = normalize_corporate_registration_number(selected.get("corporate_registration_number"))
                resolved_bzno = normalize_business_number(selected.get("business_registration_number"))
                resolved_name = normalize_text(selected.get("company_name")) or requested_company_name
                identity.update({
                    "resolved_company_name": resolved_name,
                    "resolved_corporate_registration_number": resolved_crno,
                    "resolved_business_registration_number": resolved_bzno,
                    "resolution_source": "fsc_company_overview",
                    "resolution_status": "resolved" if (resolved_crno or resolved_bzno or resolved_name) else "no_identifier_found",
                    "overview_match": {
                        "company_name": resolved_name,
                        "corporate_registration_number": resolved_crno,
                        "business_registration_number": resolved_bzno,
                        "representative": selected.get("representative"),
                        "address": selected.get("address"),
                        "fiscal_year_end_month": selected.get("fiscal_year_end_month"),
                    }
                })
            else:
                identity["resolution_status"] = "not_found"
        except HTTPException as e:
            identity["resolution_status"] = "error"
            identity["overview_error"] = e.detail

    return identity


def fsc_financial_row_match_decision(item: dict[str, Any], identity: dict[str, Any]) -> dict[str, Any]:
    """FSC 재무정보 row가 요청 회사 식별값과 매칭되는지 판단합니다."""
    raw = item.get("raw") or item

    row_crno = normalize_corporate_registration_number(
        item.get("corporate_registration_number") or raw.get("crno")
    )
    row_bzno = normalize_business_number(
        item.get("business_registration_number") or raw.get("bzno") or raw.get("bzrno") or raw.get("brno")
    )
    row_company_name = normalize_text(
        item.get("company_name") or raw.get("corpNm") or raw.get("fnccmpNm") or raw.get("enpNm")
    )

    requested_crno = normalize_corporate_registration_number(identity.get("resolved_corporate_registration_number"))
    requested_bzno = normalize_business_number(identity.get("resolved_business_registration_number"))
    requested_name = normalize_text(identity.get("resolved_company_name") or identity.get("input_company_name"))

    if is_zero_like_identifier(row_crno):
        return {
            "matched": False,
            "reason": "invalid_zero_crno",
            "row_crno": row_crno,
            "row_bzno": row_bzno,
            "row_company_name": row_company_name,
        }

    if requested_crno:
        if row_crno and row_crno == requested_crno:
            return {"matched": True, "reason": "crno_matched", "row_crno": row_crno, "row_bzno": row_bzno, "row_company_name": row_company_name}
        if row_crno and row_crno != requested_crno:
            return {"matched": False, "reason": "crno_mismatch", "row_crno": row_crno, "row_bzno": row_bzno, "row_company_name": row_company_name}

    if requested_bzno:
        if row_bzno and row_bzno == requested_bzno:
            return {"matched": True, "reason": "bzno_matched", "row_crno": row_crno, "row_bzno": row_bzno, "row_company_name": row_company_name}
        if row_bzno and row_bzno != requested_bzno:
            return {"matched": False, "reason": "bzno_mismatch", "row_crno": row_crno, "row_bzno": row_bzno, "row_company_name": row_company_name}

    if requested_name and row_company_name:
        req = normalize_match_name(requested_name)
        row = normalize_match_name(row_company_name)
        if req == row or req in row or row in req:
            return {"matched": True, "reason": "company_name_matched", "row_crno": row_crno, "row_bzno": row_bzno, "row_company_name": row_company_name}
        return {"matched": False, "reason": "company_name_mismatch", "row_crno": row_crno, "row_bzno": row_bzno, "row_company_name": row_company_name}

    if not row_crno and not row_bzno and not row_company_name:
        return {
            "matched": False,
            "reason": "row_has_no_identifier",
            "row_crno": row_crno,
            "row_bzno": row_bzno,
            "row_company_name": row_company_name,
        }

    return {
        "matched": False,
        "reason": "unable_to_verify_identity",
        "row_crno": row_crno,
        "row_bzno": row_bzno,
        "row_company_name": row_company_name,
    }


def filter_fsc_financials_by_identity(financials: list[dict[str, Any]], identity: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """FSC 재무정보를 대상 회사와 매칭되는 행/제외 행으로 분리합니다."""
    matched: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    reason_counts: dict[str, int] = {}

    for item in financials:
        decision = fsc_financial_row_match_decision(item, identity)
        item_with_match = {**item, "match_validation": decision}
        reason = decision.get("reason") or "unknown"
        reason_counts[reason] = reason_counts.get(reason, 0) + 1
        if decision.get("matched"):
            matched.append(item_with_match)
        else:
            excluded.append(item_with_match)

    if matched:
        status = "matched"
        message = "FSC 기업 재무정보가 요청 회사 식별값과 매칭되었습니다."
    elif financials:
        status = "failed"
        message = "FSC 기업 재무정보 API 호출은 성공했으나 요청 회사 식별값과 매칭되는 재무정보가 없습니다."
    else:
        status = "no_data"
        message = "FSC 기업 재무정보 API에서 재무정보 행이 반환되지 않았습니다."

    summary = {
        "status": status,
        "message": message,
        "total_count": len(financials),
        "matched_count": len(matched),
        "excluded_count": len(excluded),
        "excluded_reason_counts": reason_counts,
        "strict_identity_matching": True,
        "note": (
            "법인등록번호가 0000000000000이거나 회사명이 비어 있는 행은 대상 회사 재무정보로 확정하지 않습니다. "
            "매칭 실패 시 DART 재무제표 또는 감사보고서 원문 확인을 우선하세요."
        ),
    }
    return matched, excluded, summary


def build_fsc_financial_response(
    api_type: str,
    company_name: Optional[str],
    corporate_registration_number: Optional[str],
    business_registration_number: Optional[str],
    base_date: Optional[str],
    page_no: int,
    num_of_rows: int,
    api_url: str,
    result_key: str,
    result_label: str,
    business_year: Optional[str] = None,
    latest_only: bool = False,
) -> dict[str, Any]:
    """
    FSC 기업 재무정보 endpoint 공통 응답 생성.
    조회 전 식별자 보강, 조회 후 회사 식별값 매칭 검증, 사업연도 필터링 및 최신연도 요약을 수행합니다.
    """
    require_fsc_lookup_key(company_name, corporate_registration_number, business_registration_number)

    identity = resolve_fsc_financial_lookup_identity(
        company_name=company_name,
        corporate_registration_number=corporate_registration_number,
        business_registration_number=business_registration_number,
        base_date=base_date,
    )

    resolved_crno = identity.get("resolved_corporate_registration_number") or corporate_registration_number
    resolved_bzno = identity.get("resolved_business_registration_number") or business_registration_number
    resolved_name = identity.get("resolved_company_name") or company_name

    # 재무정보 API가 page=1, numOfRows=10에서 과거연도 일부만 반환하는 경우가 있어
    # 기본 조회는 내부적으로 최대 100건까지 확장합니다. 요청값은 별도 보존합니다.
    effective_num_of_rows = (
        max(num_of_rows, 100)
        if should_auto_expand_fsc_financial_query(page_no, num_of_rows, business_year)
        else num_of_rows
    )

    # 재무정보 API는 회사명 필터가 느슨하게 동작할 수 있으므로 crno/bzno를 우선 사용하고,
    # 회사명은 보조 파라미터로 함께 전달합니다.
    params = build_fsc_fin_params(
        base_date=base_date,
        corporate_registration_number=resolved_crno,
        business_registration_number=resolved_bzno,
        company_name=resolved_name,
        page_no=page_no,
        num_of_rows=effective_num_of_rows,
    )

    if api_type == "INCOME_STATEMENT":
        data, api_call_status = call_fsc_fin_api_with_fallback(
            fsc_fin_income_statement_url_candidates(api_url),
            params,
        )
    else:
        data = call_fsc_fin_api(api_url, params)
        api_call_status = {"selected_url": api_url, "attempts": [{"url": api_url, "status_code": 200, "ok": True}], "fallback_used": False}

    items = extract_public_data_items(data)
    normalized_items = [normalize_fsc_financial_item(item) for item in items]
    matched_items, excluded_items, matching_summary = filter_fsc_financials_by_identity(normalized_items, identity)

    period_summary_all_matched = summarize_fsc_financial_periods(matched_items)

    year_filtered_items, year_excluded_items, year_filter_summary = filter_fsc_financials_by_year(
        matched_items,
        business_year=business_year,
    )

    final_items = year_filtered_items

    # latest_only=True인 경우 요청연도 필터가 없을 때 최신 사업연도 row만 반환합니다.
    if latest_only and not normalize_optional_year(business_year):
        latest_year = period_summary_all_matched.get("latest_business_year")
        if latest_year:
            final_items = [
                {**item, "inferred_business_year": infer_fsc_financial_year(item)}
                for item in matched_items
                if infer_fsc_financial_year(item) == latest_year
            ]

    period_summary_final = summarize_fsc_financial_periods(final_items)

    matching_summary = {
        **matching_summary,
        "business_year_filter": year_filter_summary,
        "effective_num_of_rows": effective_num_of_rows,
        "requested_num_of_rows": num_of_rows,
        "auto_expanded_query": effective_num_of_rows != num_of_rows,
        "latest_only": latest_only,
    }

    if matched_items and not final_items and normalize_optional_year(business_year):
        matching_summary["status"] = "year_not_found"
        matching_summary["message"] = "회사 식별값은 매칭되었으나 요청 사업연도와 일치하는 FSC 재무정보는 확인되지 않았습니다."

    return {
        "api_type": api_type,
        "company_name": company_name,
        "corporate_registration_number": normalize_corporate_registration_number(corporate_registration_number),
        "business_registration_number": normalize_business_number(business_registration_number),
        "base_date": normalize_fsc_base_date(base_date),
        "business_year": normalize_optional_year(business_year),
        "latest_only": latest_only,
        "resolved_identity": identity,
        "request_params": {k: v for k, v in params.items() if k != "serviceKey"},
        "api_result": get_public_data_result(data),
        "api_call_status": api_call_status,
        "matching_summary": matching_summary,
        "period_summary": period_summary_final,
        "all_matched_period_summary": period_summary_all_matched,
        "count": len(final_items),
        result_key: final_items,
        "matched_total_before_year_filter": len(matched_items),
        "excluded_count": len(excluded_items),
        "excluded_items_sample": excluded_items[:20],
        "year_excluded_count": len(year_excluded_items),
        "year_excluded_items_sample": year_excluded_items[:20],
        "raw": data,
        "note": (
            f"금융위원회 기업 재무정보 API의 {result_label} 결과입니다. "
            "반환 행은 금융위 기업기본정보 또는 입력 식별값과 매칭되는 경우에만 결과 목록에 포함됩니다. "
            "사업연도가 지정된 경우 해당 연도와 일치하는 행만 결과에 포함합니다. "
            "감사·실사 목적에서는 DART 재무제표 또는 감사보고서 원문과 대조하세요."
        ),
    }


@app.get("/fsc/financial/summary")
def fsc_financial_summary(
    company_name: Optional[str] = Query(None, description="기업명. 예: 삼성전자"),
    corporate_registration_number: Optional[str] = Query(None, description="법인등록번호"),
    business_registration_number: Optional[str] = Query(None, description="사업자등록번호"),
    base_date: Optional[str] = Query(None, description="기준일자 YYYYMMDD"),
    business_year: Optional[str] = Query(None, description="사업연도 YYYY. 예: 2025"),
    latest_only: bool = Query(False, description="True이면 요청 사업연도 미입력 시 최신 사업연도 행만 반환"),
    page_no: int = Query(1, ge=1, description="페이지 번호"),
    num_of_rows: int = Query(10, ge=1, le=100, description="한 페이지 결과 수")
):
    """
    금융위원회 기업 재무정보 API - 요약재무제표조회.
    조회 전 회사 식별자를 보강하고, 반환 행이 대상 회사와 매칭되는지 검증합니다.
    """
    return build_fsc_financial_response(
        api_type="SUMMARY",
        company_name=company_name,
        corporate_registration_number=corporate_registration_number,
        business_registration_number=business_registration_number,
        base_date=base_date,
        business_year=business_year,
        latest_only=latest_only,
        page_no=page_no,
        num_of_rows=num_of_rows,
        api_url=FSC_FIN_SUMMARY_URL,
        result_key="financials",
        result_label="요약재무제표조회",
    )


@app.get("/fsc/financial/balance-sheet")
def fsc_financial_balance_sheet(
    company_name: Optional[str] = Query(None, description="기업명. 예: 삼성전자"),
    corporate_registration_number: Optional[str] = Query(None, description="법인등록번호"),
    business_registration_number: Optional[str] = Query(None, description="사업자등록번호"),
    base_date: Optional[str] = Query(None, description="기준일자 YYYYMMDD"),
    business_year: Optional[str] = Query(None, description="사업연도 YYYY. 예: 2025"),
    latest_only: bool = Query(False, description="True이면 요청 사업연도 미입력 시 최신 사업연도 행만 반환"),
    page_no: int = Query(1, ge=1, description="페이지 번호"),
    num_of_rows: int = Query(100, ge=1, le=100, description="한 페이지 결과 수")
):
    """
    금융위원회 기업 재무정보 API - 재무상태표조회.
    조회 전 회사 식별자를 보강하고, 반환 행이 대상 회사와 매칭되는지 검증합니다.
    """
    return build_fsc_financial_response(
        api_type="BALANCE_SHEET",
        company_name=company_name,
        corporate_registration_number=corporate_registration_number,
        business_registration_number=business_registration_number,
        base_date=base_date,
        business_year=business_year,
        latest_only=latest_only,
        page_no=page_no,
        num_of_rows=num_of_rows,
        api_url=FSC_FIN_BALANCE_SHEET_URL,
        result_key="accounts",
        result_label="재무상태표조회",
    )


@app.get("/fsc/financial/income-statement")
def fsc_financial_income_statement(
    company_name: Optional[str] = Query(None, description="기업명. 예: 삼성전자"),
    corporate_registration_number: Optional[str] = Query(None, description="법인등록번호"),
    business_registration_number: Optional[str] = Query(None, description="사업자등록번호"),
    base_date: Optional[str] = Query(None, description="기준일자 YYYYMMDD"),
    business_year: Optional[str] = Query(None, description="사업연도 YYYY. 예: 2025"),
    latest_only: bool = Query(False, description="True이면 요청 사업연도 미입력 시 최신 사업연도 행만 반환"),
    page_no: int = Query(1, ge=1, description="페이지 번호"),
    num_of_rows: int = Query(100, ge=1, le=100, description="한 페이지 결과 수")
):
    """
    금융위원회 기업 재무정보 API - 손익계산서조회.
    조회 전 회사 식별자를 보강하고, 반환 행이 대상 회사와 매칭되는지 검증합니다.
    """
    return build_fsc_financial_response(
        api_type="INCOME_STATEMENT",
        company_name=company_name,
        corporate_registration_number=corporate_registration_number,
        business_registration_number=business_registration_number,
        base_date=base_date,
        business_year=business_year,
        latest_only=latest_only,
        page_no=page_no,
        num_of_rows=num_of_rows,
        api_url=FSC_FIN_INCOME_STATEMENT_URL,
        result_key="accounts",
        result_label="손익계산서조회",
    )


@app.get("/fsc/financial/raw")
def fsc_financial_raw(
    api_type: str = Query(..., description="API 유형: SUMMARY, BS, IS"),
    company_name: Optional[str] = Query(None, description="기업명. 예: 삼성전자"),
    corporate_registration_number: Optional[str] = Query(None, description="법인등록번호"),
    business_registration_number: Optional[str] = Query(None, description="사업자등록번호"),
    base_date: Optional[str] = Query(None, description="기준일자 YYYYMMDD"),
    page_no: int = Query(1, ge=1),
    num_of_rows: int = Query(5, ge=1, le=100)
):
    """
    금융위원회 기업 재무정보 API 응답 구조 확인용 raw endpoint.
    매칭 검증 전 원시 응답 확인에 사용합니다.
    """
    api_type_upper = normalize_text(api_type).upper()

    api_map = {
        "SUMMARY": FSC_FIN_SUMMARY_URL,
        "SUMM": FSC_FIN_SUMMARY_URL,
        "BS": FSC_FIN_BALANCE_SHEET_URL,
        "BALANCE_SHEET": FSC_FIN_BALANCE_SHEET_URL,
        "IS": FSC_FIN_INCOME_STATEMENT_URL,
        "INCOME_STATEMENT": FSC_FIN_INCOME_STATEMENT_URL,
    }

    api_url = api_map.get(api_type_upper)
    if not api_url:
        raise HTTPException(status_code=400, detail="api_type은 SUMMARY, BS, IS 중 하나여야 합니다.")

    params = build_fsc_fin_params(
        base_date=base_date,
        corporate_registration_number=corporate_registration_number,
        business_registration_number=business_registration_number,
        company_name=company_name,
        page_no=page_no,
        num_of_rows=num_of_rows,
    )

    data = call_fsc_fin_api(api_url, params)
    items = extract_public_data_items(data)
    normalized_items = [normalize_fsc_financial_item(item) for item in items]

    return {
        "api_type": api_type_upper,
        "request_params": {k: v for k, v in params.items() if k != "serviceKey"},
        "api_result": get_public_data_result(data),
        "item_count": len(items),
        "sample_items": items[:5],
        "sample_normalized_items": normalized_items[:5],
        "raw": data,
    }


# =========================================================
# NTS helpers / endpoints
# =========================================================

def require_nts_service_key() -> str:
    """
    국세청 사업자등록정보 진위확인 및 상태조회 API 인증키 확인.
    Render 환경변수 또는 .env 파일에 NTS_SERVICE_KEY를 설정해야 합니다.
    """
    if not NTS_SERVICE_KEY:
        raise HTTPException(
            status_code=500,
            detail="NTS_SERVICE_KEY가 설정되어 있지 않습니다. Render 환경변수 또는 .env 파일을 확인하세요."
        )

    # 공공데이터포털의 Encoding 키를 넣은 경우를 대비해 1회 decode합니다.
    # Decoding 키를 넣은 경우에도 unquote는 일반적으로 문제를 일으키지 않습니다.
    return unquote(NTS_SERVICE_KEY)


def normalize_business_number(value: Any) -> str:
    """
    사업자등록번호에서 숫자만 남깁니다.
    예: 123-45-67890 -> 1234567890
    """
    if value is None:
        return ""
    return "".join(ch for ch in str(value) if ch.isdigit())


def normalize_yyyymmdd_digits(value: Any) -> str:
    """
    개업일자 등 YYYYMMDD 형식 날짜에서 숫자만 남깁니다.
    예: 2020-01-31 -> 20200131
    """
    if value is None:
        return ""
    return "".join(ch for ch in str(value) if ch.isdigit())


def extract_business_numbers_from_body(request_body: Any) -> list[str]:
    """
    GPT Action과 Swagger 테스트 편의를 위해 아래 입력을 모두 허용합니다.
    1) ["1234567890", "123-45-67890"]
    2) {"business_numbers": ["1234567890"]}
    3) {"b_no": ["1234567890"]}
    """
    if isinstance(request_body, list):
        raw_numbers = request_body
    elif isinstance(request_body, dict):
        raw_numbers = (
            request_body.get("business_numbers")
            or request_body.get("b_no")
            or request_body.get("businessNumbers")
            or []
        )
    else:
        raw_numbers = []

    if isinstance(raw_numbers, str):
        raw_numbers = [raw_numbers]

    numbers = []
    seen = set()
    for raw in raw_numbers:
        b_no = normalize_business_number(raw)
        if b_no and b_no not in seen:
            numbers.append(b_no)
            seen.add(b_no)

    return numbers


def validate_business_numbers_or_raise(numbers: list[str]) -> None:
    if not numbers:
        raise HTTPException(
            status_code=400,
            detail="사업자등록번호를 1개 이상 입력하세요. 예: {'business_numbers': ['1234567890']}"
        )

    if len(numbers) > 100:
        raise HTTPException(
            status_code=400,
            detail="국세청 API는 1회 최대 100개 사업자등록번호까지 조회할 수 있습니다."
        )

    invalid_numbers = [b_no for b_no in numbers if len(b_no) != 10]
    if invalid_numbers:
        raise HTTPException(
            status_code=400,
            detail={
                "message": "사업자등록번호는 숫자 10자리여야 합니다.",
                "invalid_numbers": invalid_numbers,
            }
        )


def normalize_nts_status_items(data: Any) -> list[dict[str, Any]]:
    """
    국세청 상태조회 응답에서 실무적으로 자주 쓰는 필드를 정규화합니다.
    원문은 raw에 함께 보존합니다.
    """
    if not isinstance(data, dict):
        return []

    items = data.get("data") or []
    if isinstance(items, dict):
        items = [items]
    if not isinstance(items, list):
        return []

    normalized = []
    for item in items:
        if not isinstance(item, dict):
            continue
        normalized.append({
            "business_number": item.get("b_no"),
            "business_status": item.get("b_stt"),
            "business_status_code": item.get("b_stt_cd"),
            "tax_type": item.get("tax_type"),
            "tax_type_code": item.get("tax_type_cd"),
            "closure_date": item.get("end_dt"),
            "unit_tax_conversion_closure_yn": item.get("utcc_yn"),
            "tax_type_change_date": item.get("tax_type_change_dt"),
            "invoice_apply_date": item.get("invoice_apply_dt"),
            "raw": item,
        })

    return normalized


def extract_business_validate_records(request_body: Any) -> list[dict[str, Any]]:
    """
    진위확인 API 입력값을 정규화합니다.
    허용 입력:
    1) {"businesses": [{"b_no": "...", "start_dt": "YYYYMMDD", "p_nm": "대표자명"}]}
    2) [{"b_no": "...", "start_dt": "YYYYMMDD", "p_nm": "대표자명"}]
    3) {"b_no": "...", "start_dt": "YYYYMMDD", "p_nm": "대표자명"}
    """
    if isinstance(request_body, dict) and isinstance(request_body.get("businesses"), list):
        raw_records = request_body.get("businesses")
    elif isinstance(request_body, dict) and isinstance(request_body.get("business"), dict):
        raw_records = [request_body.get("business")]
    elif isinstance(request_body, list):
        raw_records = request_body
    elif isinstance(request_body, dict):
        raw_records = [request_body]
    else:
        raw_records = []

    records = []
    for raw in raw_records:
        if not isinstance(raw, dict):
            continue

        b_no = normalize_business_number(raw.get("b_no") or raw.get("business_number") or raw.get("businessNumber"))
        start_dt = normalize_yyyymmdd_digits(raw.get("start_dt") or raw.get("startDate") or raw.get("opening_date"))
        p_nm = normalize_text(raw.get("p_nm") or raw.get("representative_name") or raw.get("representativeName"))

        record = {
            "b_no": b_no,
            "start_dt": start_dt,
            "p_nm": p_nm,
        }

        # 국세청 진위확인 API의 선택 입력값들
        optional_map = {
            "p_nm2": ["p_nm2", "representative_name2", "representativeName2"],
            "b_nm": ["b_nm", "business_name", "businessName"],
            "corp_no": ["corp_no", "corporate_registration_number", "corporateRegistrationNumber"],
            "b_sector": ["b_sector", "business_sector", "businessSector"],
            "b_type": ["b_type", "business_type", "businessType"],
            "b_adr": ["b_adr", "business_address", "businessAddress"],
        }
        for target_key, source_keys in optional_map.items():
            value = None
            for source_key in source_keys:
                if raw.get(source_key) is not None:
                    value = raw.get(source_key)
                    break
            if value is not None and normalize_text(value) != "":
                if target_key == "corp_no":
                    record[target_key] = normalize_business_number(value)
                else:
                    record[target_key] = normalize_text(value)

        records.append(record)

    return records


def validate_business_validate_records_or_raise(records: list[dict[str, Any]]) -> None:
    if not records:
        raise HTTPException(
            status_code=400,
            detail="진위확인할 사업자 정보를 1개 이상 입력하세요. 필수값: b_no, start_dt, p_nm"
        )

    if len(records) > 100:
        raise HTTPException(
            status_code=400,
            detail="국세청 API는 1회 최대 100개 사업자등록정보까지 진위확인할 수 있습니다."
        )

    invalid = []
    for idx, record in enumerate(records):
        errors = []
        if len(record.get("b_no", "")) != 10:
            errors.append("b_no must be 10 digits")
        if len(record.get("start_dt", "")) != 8:
            errors.append("start_dt must be YYYYMMDD")
        if not record.get("p_nm"):
            errors.append("p_nm is required")
        if errors:
            invalid.append({"index": idx, "record": record, "errors": errors})

    if invalid:
        raise HTTPException(
            status_code=400,
            detail={
                "message": "진위확인 필수값 또는 형식이 올바르지 않습니다.",
                "invalid_records": invalid,
            }
        )


@app.post("/nts/business-status")
def nts_business_status(
    request_body: Any = Body(
        ...,
        description=(
            "사업자등록번호 목록. 예: {'business_numbers': ['1234567890', '123-45-67890']} "
            "또는 ['1234567890']"
        ),
    )
):
    """
    국세청 사업자등록 상태조회.
    사업자등록번호만으로 계속사업자/휴업/폐업 여부, 과세유형, 폐업일자 등을 조회합니다.
    """
    service_key = require_nts_service_key()
    business_numbers = extract_business_numbers_from_body(request_body)
    validate_business_numbers_or_raise(business_numbers)

    params = {
        "serviceKey": service_key,
        "returnType": "JSON",
    }
    payload = {
        "b_no": business_numbers,
    }

    try:
        res = requests.post(
            NTS_BUSINESS_STATUS_URL,
            params=params,
            json=payload,
            timeout=30,
        )
        res.raise_for_status()
        data = res.json()
    except requests.RequestException as e:
        raise HTTPException(
            status_code=502,
            detail=f"국세청 사업자등록 상태조회 API 요청 실패: {str(e)}"
        )
    except ValueError:
        raise HTTPException(
            status_code=502,
            detail=f"국세청 API 응답이 JSON이 아닙니다. 응답 앞부분: {res.text[:500]}"
        )

    return {
        "count": len(business_numbers),
        "business_numbers": business_numbers,
        "results": normalize_nts_status_items(data),
        "data": data,
        "note": (
            "국세청 사업자등록 상태조회 결과입니다. 신규 개업자는 API 반영에 시간이 걸릴 수 있으며, "
            "감사/FDD/세무 검토 시에는 조회일과 원천자료를 함께 보관하는 것을 권장합니다."
        ),
    }


@app.post("/nts/business-validate")
def nts_business_validate(
    request_body: Any = Body(
        ...,
        description=(
            "사업자등록 진위확인 정보. 필수값: b_no, start_dt, p_nm. "
            "예: {'businesses': [{'b_no': '1234567890', 'start_dt': '20200101', 'p_nm': '홍길동'}]}"
        ),
    )
):
    """
    국세청 사업자등록정보 진위확인.
    사업자등록번호, 개업일자, 대표자명 등을 국세청 등록정보와 대조합니다.
    """
    service_key = require_nts_service_key()
    records = extract_business_validate_records(request_body)
    validate_business_validate_records_or_raise(records)

    params = {
        "serviceKey": service_key,
        "returnType": "JSON",
    }
    payload = {
        "businesses": records,
    }

    try:
        res = requests.post(
            NTS_BUSINESS_VALIDATE_URL,
            params=params,
            json=payload,
            timeout=30,
        )
        res.raise_for_status()
        data = res.json()
    except requests.RequestException as e:
        raise HTTPException(
            status_code=502,
            detail=f"국세청 사업자등록 진위확인 API 요청 실패: {str(e)}"
        )
    except ValueError:
        raise HTTPException(
            status_code=502,
            detail=f"국세청 API 응답이 JSON이 아닙니다. 응답 앞부분: {res.text[:500]}"
        )

    return {
        "count": len(records),
        "businesses": records,
        "data": data,
        "note": (
            "국세청 사업자등록 진위확인 결과입니다. 대표자명, 개업일자 등 입력값이 국세청 등록정보와 일치하는지 확인하는 용도입니다."
        ),
    }


# =========================================================
# NTS ASSET VALUE helpers / endpoints
# =========================================================

# 국세청_상업용건물/오피스텔 기준시가 ODCloud API는 연도별 UDDI endpoint가 나뉘어 있습니다.
# Swagger paths 기준으로 연도별 endpoint를 매핑합니다.
# 2020년 24153... endpoint는 Swagger 모델이 HTML로 잡혀 있어 우선 제외하고, 정상 필드가 보이는 04e7...을 기본 사용합니다.
NTS_ASSET_VALUE_ENDPOINTS = {
    "2005": [
        "/3036455/v1/uddi:7942633b-648d-43da-b1be-98658c9ea42e_201908260940",
    ],
    "2006": [
        "/3036455/v1/uddi:64b5c32e-24ea-4077-a584-8800beb329d4_201808021105",
    ],
    "2007": [
        "/3036455/v1/uddi:331b9be1-0716-4c03-bd77-ca91f26a2442_201809191718",
    ],
    "2008": [
        "/3036455/v1/uddi:d0ad6495-47cc-4946-91f3-9f0e01406cba_201809191732",
    ],
    "2009": [
        "/3036455/v1/uddi:f05c2070-df5d-4a68-be1c-cd96153ba49e_201808021102",
    ],
    "2010": [
        "/3036455/v1/uddi:0d1e3d92-d27f-4a64-be05-80ed4e4248a0_201808021104",
    ],
    "2011": [
        "/3036455/v1/uddi:0baa629b-05aa-440a-a1fd-ad733c00b5bf_201810041325",
    ],
    "2012": [
        "/3036455/v1/uddi:f4f61d99-dc4f-499b-b1c5-d3566b3cb851_201809272205",
    ],
    "2013": [
        "/3036455/v1/uddi:900bec93-7e97-4c90-9ce0-878cd47d0cbd_201808021104",
    ],
    "2014": [
        "/3036455/v1/uddi:9fb3218d-0789-4399-abe1-f3a67588658c_201809262004",
    ],
    "2015": [
        "/3036455/v1/uddi:a3728396-464e-4cd6-8fe3-81920479b6df_201809262001",
    ],
    "2017": [
        "/3036455/v1/uddi:1e77cb59-e03a-4440-a9e3-fc3460330fe9_201808021102",
    ],
    "2018": [
        "/3036455/v1/uddi:e013f8f6-0e25-49bb-b04b-966dbf65a17f_201809272229",
        "/3036455/v1/uddi:3962fe10-9f4f-4dd5-94c9-dbf7f3050b48_201809272231",
    ],
    "2019": [
        "/3036455/v1/uddi:4668bee5-fbfd-41b1-a521-c839c3e01615_201909281433",
        "/3036455/v1/uddi:45bfecd8-456a-430d-8a59-bd3d1145835e",
    ],
    "2020": [
        "/3036455/v1/uddi:04e7fcee-3162-40ae-90e9-b1330f2e9b11",
    ],
}

NTS_ASSET_VALUE_CLASSIFICATION_CODE_ENDPOINTS = {
    "2018": [
        "/3036455/v1/uddi:90352638-ef1f-4411-a230-9d372037b6f1_201809201424",
    ],
}


def require_nts_asset_value_service_key() -> str:
    """
    국세청 상업용건물/오피스텔 기준시가 ODCloud API 인증키 확인.
    NTS_ASSET_VALUE_SERVICE_KEY가 없으면 기존 NTS_SERVICE_KEY를 재사용합니다.
    """
    if not NTS_ASSET_VALUE_SERVICE_KEY:
        raise HTTPException(
            status_code=500,
            detail="NTS_ASSET_VALUE_SERVICE_KEY 또는 NTS_SERVICE_KEY가 설정되어 있지 않습니다. Render 환경변수를 확인하세요."
        )
    return unquote(NTS_ASSET_VALUE_SERVICE_KEY)


def build_nts_asset_value_url(endpoint_path: str) -> str:
    endpoint_path_clean = normalize_text(endpoint_path)
    if not endpoint_path_clean:
        raise HTTPException(status_code=400, detail="endpoint_path가 비어 있습니다.")

    if endpoint_path_clean.startswith("http://") or endpoint_path_clean.startswith("https://"):
        return endpoint_path_clean

    if not endpoint_path_clean.startswith("/"):
        endpoint_path_clean = "/" + endpoint_path_clean

    return f"{NTS_ASSET_VALUE_BASE_URL}{endpoint_path_clean}"


def normalize_asset_value_year(year: Any) -> str:
    year_clean = "".join(ch for ch in normalize_text(year) if ch.isdigit())
    if len(year_clean) >= 4:
        year_clean = year_clean[:4]

    if year_clean not in NTS_ASSET_VALUE_ENDPOINTS:
        raise HTTPException(
            status_code=400,
            detail={
                "message": "지원하지 않는 기준연도입니다.",
                "requested_year": year,
                "available_years": sorted(NTS_ASSET_VALUE_ENDPOINTS.keys()),
                "note": "Swagger에 확인된 연도별 UDDI endpoint만 매핑되어 있습니다. 2016년 등 일부 연도는 현재 매핑에 없습니다."
            }
        )

    return year_clean


def get_nts_asset_value_endpoint_paths(year: str, endpoint_index: Optional[int] = None) -> list[str]:
    year_clean = normalize_asset_value_year(year)
    endpoint_paths = NTS_ASSET_VALUE_ENDPOINTS[year_clean]

    if endpoint_index is not None:
        if endpoint_index < 0 or endpoint_index >= len(endpoint_paths):
            raise HTTPException(
                status_code=400,
                detail={
                    "message": "endpoint_index 범위가 올바르지 않습니다.",
                    "year": year_clean,
                    "endpoint_count": len(endpoint_paths),
                    "valid_index_range": f"0~{len(endpoint_paths) - 1}",
                }
            )
        return [endpoint_paths[endpoint_index]]

    return endpoint_paths


def call_nts_asset_value_api(
    endpoint_path: str,
    params: dict[str, Any],
    use_header_auth: bool = False,
) -> dict[str, Any]:
    """
    ODCloud 기준시가 API 공통 호출.
    Swagger상 인증은 header Authorization 또는 query serviceKey를 모두 지원합니다.
    기본은 query serviceKey 방식으로 호출합니다.
    """
    api_url = build_nts_asset_value_url(endpoint_path)

    clean_params = {
        k: v for k, v in params.items()
        if v is not None and str(v).strip() != ""
    }

    clean_params.setdefault("returnType", NTS_ASSET_VALUE_RESPONSE_TYPE)

    headers = {}
    service_key = require_nts_asset_value_service_key()

    if use_header_auth:
        headers["Authorization"] = service_key
    else:
        clean_params["serviceKey"] = service_key

    try:
        res = requests.get(api_url, params=clean_params, headers=headers, timeout=30)
        res.raise_for_status()
    except requests.RequestException as e:
        raise HTTPException(
            status_code=502,
            detail=f"국세청 상업용건물/오피스텔 기준시가 API 요청 실패: {str(e)}"
        )

    try:
        data = res.json()
        if isinstance(data, dict):
            return data
        return {"data": data}
    except ValueError:
        return {
            "content_type": res.headers.get("content-type"),
            "text": res.text[:5000],
            "note": "응답이 JSON이 아닙니다. returnType 또는 ODCloud API 응답 형식을 확인하세요."
        }


def normalize_nts_asset_value_item(item: dict[str, Any]) -> dict[str, Any]:
    """
    국세청 기준시가 항목 표준화.
    연도별 컬럼명이 고시가격/고시가격(원), 전유면적/전용면적 등으로 달라질 수 있어 유연하게 처리합니다.
    """
    if not isinstance(item, dict):
        return {"raw": item}

    return {
        "commercial_building_number": pick_first(item, "상가건물번호"),
        "building_type": pick_first(item, "건물구분", "상가종류코드"),
        "notice_date": pick_first(item, "고시일자"),
        "legal_dong_code": pick_first(item, "법정동코드"),
        "special_land_code": pick_first(item, "특수지코드"),
        "lot_number": pick_first(item, "번지"),
        "unit_number": pick_first(item, "호"),
        "block_address": pick_first(item, "상가건물블록주소"),
        "building_address": pick_first(item, "상가건물동주소"),
        "floor_type_code": pick_first(item, "건물층구분코드"),
        "floor_address": pick_first(item, "상가건물층주소"),
        "unit_address": pick_first(item, "상가건물호주소"),
        "notified_price": pick_first(item, "고시가격", "고시가격(원)"),
        "exclusive_area": pick_first(item, "전유면적", "전유면적(㎡)", "전용면적"),
        "common_area": pick_first(item, "공용면적", "공용면적(㎡)", "공유면적"),
        "raw": item,
    }


def filter_nts_asset_value_items(
    items: list[Any],
    building_number: Optional[str] = None,
    legal_dong_code: Optional[str] = None,
    lot_number: Optional[str] = None,
    unit_number: Optional[str] = None,
    keyword: Optional[str] = None,
) -> list[dict[str, Any]]:
    """
    ODCloud 원 API가 Swagger상 page/perPage/returnType만 명시하므로,
    주소·호수 등 검색은 서버에서 반환된 page 데이터 범위 내에서 보조 필터링합니다.
    대량 전체 검색이 필요한 경우 page/perPage를 조정하거나 별도 DB 적재가 필요합니다.
    """
    normalized_items = [
        normalize_nts_asset_value_item(item)
        for item in items
        if isinstance(item, dict)
    ]

    def contains(value: Any, needle: Optional[str]) -> bool:
        if needle is None or normalize_text(needle) == "":
            return True
        return normalize_text(needle) in normalize_text(value)

    filtered = []
    for item in normalized_items:
        raw = item.get("raw") or {}
        searchable_text = " ".join(normalize_text(v) for v in raw.values())

        if building_number and normalize_text(item.get("commercial_building_number")) != normalize_text(building_number):
            continue
        if legal_dong_code and normalize_text(item.get("legal_dong_code")) != normalize_text(legal_dong_code):
            continue
        if lot_number and not contains(item.get("lot_number"), lot_number):
            continue
        if unit_number and not contains(item.get("unit_number"), unit_number):
            continue
        if keyword and normalize_text(keyword) not in searchable_text:
            continue

        filtered.append(item)

    return filtered


@app.get("/nts/asset-value/endpoints")
def nts_asset_value_endpoints():
    """
    국세청 상업용건물/오피스텔 기준시가 API의 연도별 UDDI endpoint 매핑을 반환합니다.
    """
    return {
        "base_url": NTS_ASSET_VALUE_BASE_URL,
        "response_type": NTS_ASSET_VALUE_RESPONSE_TYPE,
        "available_years": sorted(NTS_ASSET_VALUE_ENDPOINTS.keys()),
        "endpoints": {
            year: [build_nts_asset_value_url(path) for path in paths]
            for year, paths in NTS_ASSET_VALUE_ENDPOINTS.items()
        },
        "classification_code_endpoints": {
            year: [build_nts_asset_value_url(path) for path in paths]
            for year, paths in NTS_ASSET_VALUE_CLASSIFICATION_CODE_ENDPOINTS.items()
        },
        "note": (
            "ODCloud Swagger 기준 연도별 endpoint 매핑입니다. 일부 연도는 endpoint가 2개로 분할되어 있어 "
            "기본 조회 시 여러 endpoint를 호출해 결과를 합산합니다."
        ),
    }


@app.get("/nts/asset-value/standard-value")
def nts_asset_value_standard_value(
    year: str = Query(..., description="기준연도. 예: 2020, 2019, 2018"),
    page: int = Query(1, ge=1, description="page index"),
    per_page: int = Query(10, ge=1, le=1000, description="page size"),
    endpoint_index: Optional[int] = Query(None, description="특정 연도에 endpoint가 여러 개인 경우 0부터 시작하는 endpoint index. 미입력 시 모두 조회"),
    building_number: Optional[str] = Query(None, description="상가건물번호 정확일치 서버측 보조 필터"),
    legal_dong_code: Optional[str] = Query(None, description="법정동코드 정확일치 서버측 보조 필터"),
    lot_number: Optional[str] = Query(None, description="번지 부분일치 서버측 보조 필터"),
    unit_number: Optional[str] = Query(None, description="호 부분일치 서버측 보조 필터"),
    keyword: Optional[str] = Query(None, description="반환 page 내 전체 컬럼 텍스트 부분검색 서버측 보조 필터"),
    return_raw: bool = Query(False, description="True이면 원 API raw 응답도 포함"),
    use_header_auth: bool = Query(False, description="True이면 Authorization header 인증 사용. 기본은 query serviceKey")
):
    """
    국세청 상업용건물/오피스텔 기준시가 조회.
    연도별 endpoint를 자동 선택합니다. 여러 endpoint가 있는 연도는 기본적으로 모두 호출합니다.
    """
    year_clean = normalize_asset_value_year(year)
    endpoint_paths = get_nts_asset_value_endpoint_paths(year_clean, endpoint_index)

    api_results = []
    all_items = []
    api_status = []

    for idx, endpoint_path in enumerate(endpoint_paths):
        params = {
            "page": page,
            "perPage": per_page,
            "returnType": NTS_ASSET_VALUE_RESPONSE_TYPE,
        }

        data = call_nts_asset_value_api(endpoint_path, params=params, use_header_auth=use_header_auth)
        items = data.get("data") or []
        if isinstance(items, dict):
            items = [items]
        if not isinstance(items, list):
            items = []

        filtered_items = filter_nts_asset_value_items(
            items,
            building_number=building_number,
            legal_dong_code=legal_dong_code,
            lot_number=lot_number,
            unit_number=unit_number,
            keyword=keyword,
        )

        all_items.extend(filtered_items)

        api_status.append({
            "endpoint_index": idx if endpoint_index is None else endpoint_index,
            "endpoint_path": endpoint_path,
            "url": build_nts_asset_value_url(endpoint_path),
            "page": data.get("page"),
            "perPage": data.get("perPage"),
            "totalCount": data.get("totalCount"),
            "currentCount": data.get("currentCount"),
            "matchCount": data.get("matchCount"),
            "returned_item_count": len(items),
            "filtered_item_count": len(filtered_items),
        })

        if return_raw:
            api_results.append(data)

    result = {
        "year": year_clean,
        "page": page,
        "per_page": per_page,
        "endpoint_count": len(endpoint_paths),
        "filters": {
            "building_number": building_number,
            "legal_dong_code": legal_dong_code,
            "lot_number": lot_number,
            "unit_number": unit_number,
            "keyword": keyword,
        },
        "count": len(all_items),
        "items": all_items,
        "api_status": api_status,
        "note": (
            "국세청 상업용건물/오피스텔 기준시가 ODCloud API 결과입니다. "
            "Swagger상 검색조건은 page/perPage/returnType만 명시되어 있어 주소·호수 검색은 현재 page 결과 내 서버측 보조 필터입니다. "
            "정확한 물건 검색에는 연도, 법정동코드, 번지, 호, 상가건물번호 및 충분한 page/perPage 조회가 필요합니다."
        ),
    }

    if return_raw:
        result["raw_results"] = api_results

    return result


@app.get("/nts/asset-value/classification-codes")
def nts_asset_value_classification_codes(
    year: str = Query("2018", description="분류코드표 기준연도. 현재 Swagger상 2018 매핑 확인"),
    page: int = Query(1, ge=1),
    per_page: int = Query(100, ge=1, le=1000),
    return_raw: bool = Query(False),
    use_header_auth: bool = Query(False)
):
    """
    국세청 상업용건물/오피스텔 기준시가 분류코드표 조회.
    """
    year_clean = "".join(ch for ch in normalize_text(year) if ch.isdigit())[:4] or "2018"
    endpoint_paths = NTS_ASSET_VALUE_CLASSIFICATION_CODE_ENDPOINTS.get(year_clean)

    if not endpoint_paths:
        raise HTTPException(
            status_code=400,
            detail={
                "message": "지원하지 않는 분류코드표 기준연도입니다.",
                "requested_year": year,
                "available_years": sorted(NTS_ASSET_VALUE_CLASSIFICATION_CODE_ENDPOINTS.keys()),
            }
        )

    data = call_nts_asset_value_api(
        endpoint_paths[0],
        params={
            "page": page,
            "perPage": per_page,
            "returnType": NTS_ASSET_VALUE_RESPONSE_TYPE,
        },
        use_header_auth=use_header_auth,
    )
    items = data.get("data") or []
    if isinstance(items, dict):
        items = [items]
    if not isinstance(items, list):
        items = []

    result = {
        "year": year_clean,
        "page": page,
        "per_page": per_page,
        "count": len(items),
        "items": items,
        "api_status": {
            "url": build_nts_asset_value_url(endpoint_paths[0]),
            "page": data.get("page"),
            "perPage": data.get("perPage"),
            "totalCount": data.get("totalCount"),
            "currentCount": data.get("currentCount"),
            "matchCount": data.get("matchCount"),
        },
    }

    if return_raw:
        result["raw"] = data

    return result


@app.get("/nts/asset-value/raw")
def nts_asset_value_raw(
    year: str = Query(..., description="기준연도. 예: 2020"),
    endpoint_index: int = Query(0, ge=0, description="연도별 endpoint index"),
    page: int = Query(1, ge=1),
    per_page: int = Query(5, ge=1, le=1000),
    use_header_auth: bool = Query(False)
):
    """
    국세청 상업용건물/오피스텔 기준시가 ODCloud API 응답 구조 확인용 raw endpoint.
    """
    year_clean = normalize_asset_value_year(year)
    endpoint_path = get_nts_asset_value_endpoint_paths(year_clean, endpoint_index)[0]

    data = call_nts_asset_value_api(
        endpoint_path,
        params={
            "page": page,
            "perPage": per_page,
            "returnType": NTS_ASSET_VALUE_RESPONSE_TYPE,
        },
        use_header_auth=use_header_auth,
    )

    items = data.get("data") or []
    if isinstance(items, dict):
        items = [items]
    if not isinstance(items, list):
        items = []

    return {
        "year": year_clean,
        "endpoint_index": endpoint_index,
        "url": build_nts_asset_value_url(endpoint_path),
        "page": page,
        "per_page": per_page,
        "item_count": len(items),
        "sample_items": items[:5],
        "raw": data,
    }



# =========================================================
# LAW helpers
# =========================================================

def require_law_oc() -> str:
    """
    국가법령정보 공동활용 API 인증값(OC) 확인.
    .env 또는 Render 환경변수에 LAW_OC를 설정해야 합니다.
    """
    if not LAW_OC:
        raise HTTPException(
            status_code=500,
            detail="LAW_OC가 설정되어 있지 않습니다. Render 환경변수 또는 .env 파일을 확인하세요."
        )
    return LAW_OC


def normalize_law_search_response(data: dict[str, Any]) -> list[dict[str, Any]]:
    """
    국가법령정보 lawSearch JSON 응답을 GPT가 다루기 쉬운 리스트로 정규화합니다.
    보통 data["LawSearch"]["law"] 구조이나, 단건/빈값 케이스를 방어합니다.
    """
    if not isinstance(data, dict):
        return []

    law_search = data.get("LawSearch") or data.get("lawSearch") or data
    if not isinstance(law_search, dict):
        return []

    laws = law_search.get("law", [])
    if isinstance(laws, dict):
        laws = [laws]
    if laws is None:
        laws = []

    result = []
    for item in laws:
        if not isinstance(item, dict):
            continue

        result.append({
            "law_id": item.get("법령ID") or item.get("lawId") or item.get("ID"),
            "mst": item.get("법령일련번호") or item.get("MST"),
            "law_name": item.get("법령명한글") or item.get("법령명") or item.get("lawName"),
            "law_short_name": item.get("법령약칭명") or item.get("법령약칭") or item.get("lawShortName"),
            "law_type": item.get("법령구분명") or item.get("법령구분"),
            "ministry": item.get("소관부처명") or item.get("소관부처"),
            "promulgation_date": item.get("공포일자"),
            "enforcement_date": item.get("시행일자"),
            "revision_type": item.get("제개정구분명"),
            "detail_link": item.get("법령상세링크"),
            "raw": item,
        })

    return result


def format_jo(article_no: str) -> str:
    """
    법제처 JO 형식 변환.
    예:
    - '2'      -> '000200'
    - '10-2'   -> '001002'
    - '18의2'  -> '001802'
    - '제18조의2' -> '001802'
    """
    raw = normalize_text(article_no)
    raw = (
        raw.replace("제", "")
        .replace("조", "")
        .replace(" ", "")
        .replace("의", "-")
    )

    if not raw:
        raise HTTPException(status_code=400, detail="article_no를 입력하세요. 예: 18 또는 18-2")

    if "-" in raw:
        main, sub = raw.split("-", 1)
        sub = sub or "0"
    else:
        main, sub = raw, "0"

    try:
        main_num = int(main)
        sub_num = int(sub)
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail="article_no 형식이 올바르지 않습니다. 예: 18, 18-2, 제18조의2"
        )

    if main_num <= 0 or sub_num < 0:
        raise HTTPException(
            status_code=400,
            detail="article_no는 양수 조문번호여야 합니다. 예: 18 또는 18-2"
        )

    return f"{main_num:04d}{sub_num:02d}"


def find_first_law(laws: list[dict[str, Any]], query: str) -> Optional[dict[str, Any]]:
    """
    검색 결과에서 법령명을 기준으로 가장 적절한 법령 선택.
    1순위: 법령명 완전일치
    2순위: 약칭 완전일치
    3순위: 법령명 부분일치
    4순위: 첫 번째 결과
    """
    q = normalize_text(query).replace(" ", "")

    for law in laws:
        name = normalize_text(law.get("law_name")).replace(" ", "")
        if name == q:
            return law

    for law in laws:
        short_name = normalize_text(law.get("law_short_name")).replace(" ", "")
        if short_name == q:
            return law

    for law in laws:
        name = normalize_text(law.get("law_name")).replace(" ", "")
        if q and q in name:
            return law

    return laws[0] if laws else None


def call_law_api(url: str, params: dict[str, Any]) -> requests.Response:
    """
    국가법령정보 API 공통 호출 함수.
    """
    clean_params = {
        k: v for k, v in params.items()
        if v is not None and str(v).strip() != ""
    }

    try:
        if tax_history.in_lookup.get():
            res = tax_history.history_get(url, clean_params)
        else:
            res = requests.get(url, params=clean_params, timeout=30)
        res.raise_for_status()
        return res
    except requests.RequestException as e:
        raise HTTPException(
            status_code=502,
            detail=f"국가법령정보 API 요청 실패: {str(e)}"
        )


def parse_law_response(res: requests.Response, response_type: str):
    """
    국가법령정보 API 응답을 response_type에 따라 반환합니다.
    JSON은 dict/list로 반환하고, XML/HTML은 text로 반환합니다.
    """
    if response_type.upper() == "JSON":
        try:
            return res.json()
        except ValueError:
            raise HTTPException(
                status_code=502,
                detail=f"국가법령정보 API 응답이 JSON이 아닙니다. 응답 앞부분: {res.text[:500]}"
            )

    return {
        "content_type": res.headers.get("content-type"),
        "text": res.text,
    }


def pick_first(item: dict[str, Any], *keys: str):
    """
    국가법령정보 API의 한글/영문/버전별 필드명을 유연하게 처리하기 위한 helper.
    """
    for key in keys:
        value = item.get(key)
        if value is not None and str(value).strip() != "":
            return value
    return None


def find_first_list(value: Any, preferred_keys: list[str]) -> list[Any]:
    """
    국가법령정보 API 응답 구조가 서비스별로 조금씩 다르기 때문에,
    지정한 후보 key 또는 중첩 dict에서 첫 번째 list를 찾아 반환합니다.
    """
    if isinstance(value, list):
        return value

    if not isinstance(value, dict):
        return []

    for key in preferred_keys:
        candidate = value.get(key)
        if isinstance(candidate, list):
            return candidate
        if isinstance(candidate, dict):
            return [candidate]

    for candidate in value.values():
        if isinstance(candidate, list):
            return candidate
        if isinstance(candidate, dict):
            nested = find_first_list(candidate, preferred_keys)
            if nested:
                return nested

    return []


def normalize_treaty_search_response(data: dict[str, Any]) -> list[dict[str, Any]]:
    """
    국가법령정보 조약 목록(lawSearch.do?target=trty) JSON 응답을 GPT가 다루기 쉬운 리스트로 정규화합니다.
    API 응답 필드명이 한글/영문/서비스 버전에 따라 달라질 수 있어 가능한 필드명을 폭넓게 수용합니다.
    """
    if not isinstance(data, dict):
        return []

    root = (
        data.get("TrtySearch")
        or data.get("trtySearch")
        or data.get("TreatySearch")
        or data.get("treatySearch")
        or data
    )

    treaty_items = find_first_list(
        root,
        preferred_keys=[
            "trty",
            "treaty",
            "조약",
            "Trty",
            "Treaty",
            "items",
            "item",
            "list",
            "data",
            "result",
            "results",
        ],
    )

    result = []
    for item in treaty_items:
        if not isinstance(item, dict):
            continue

        result.append({
            "treaty_id": pick_first(
                item,
                "조약ID", "조약일련번호", "ID", "id", "trtyId", "treatyId", "trty_id", "treaty_id"
            ),
            "mst": pick_first(item, "MST", "mst", "조약일련번호"),
            "treaty_name_ko": pick_first(
                item,
                "조약명한글", "조약명", "한글조약명", "trtyNm", "treatyNameKo", "treaty_name_ko"
            ),
            "treaty_name_en": pick_first(
                item,
                "조약명영문", "영문조약명", "trtyNmEng", "treatyNameEn", "treaty_name_en"
            ),
            "treaty_no": pick_first(item, "조약번호", "trtyNo", "treatyNo", "treaty_no"),
            "country_name": pick_first(item, "국가명", "상대국", "체약국", "natNm", "countryName", "country_name"),
            "country_code": pick_first(item, "국가코드", "natCd", "countryCode", "country_code"),
            "treaty_class": pick_first(item, "조약구분", "조약구분명", "분류", "cls", "className", "treaty_class"),
            "signature_date": pick_first(item, "서명일자", "서명일", "signDate", "signatureDate", "signature_date"),
            "promulgation_date": pick_first(item, "공포일자", "공포일", "promulgationDate", "promulgation_date"),
            "enforcement_date": pick_first(item, "발효일자", "발효일", "시행일자", "effectiveDate", "enforcement_date"),
            "revision_type": pick_first(item, "제개정구분명", "개정구분", "revisionType", "revision_type"),
            "detail_link": pick_first(item, "조약상세링크", "상세링크", "detailLink", "detail_link"),
            "raw": item,
        })

    return result


def find_first_treaty(treaties: list[dict[str, Any]], query: str) -> Optional[dict[str, Any]]:
    """
    검색 결과에서 조약명을 기준으로 가장 적절한 조약 선택.
    1순위: 한글 조약명 완전일치
    2순위: 영문 조약명 완전일치
    3순위: 한글/영문 조약명 부분일치
    4순위: 첫 번째 결과
    """
    q = normalize_text(query).replace(" ", "")

    if not treaties:
        return None

    if not q:
        return treaties[0]

    for treaty in treaties:
        name_ko = normalize_text(treaty.get("treaty_name_ko")).replace(" ", "")
        if name_ko == q:
            return treaty

    for treaty in treaties:
        name_en = normalize_text(treaty.get("treaty_name_en")).replace(" ", "").lower()
        if name_en == q.lower():
            return treaty

    for treaty in treaties:
        name_ko = normalize_text(treaty.get("treaty_name_ko")).replace(" ", "")
        name_en = normalize_text(treaty.get("treaty_name_en")).replace(" ", "").lower()
        if q in name_ko or q.lower() in name_en:
            return treaty

    return treaties[0]


def treaty_language_to_chr_cls_cd(language: str, chr_cls_cd: Optional[str] = None) -> str:
    """
    국가법령정보 조약 본문 언어 코드 변환.
    - ko: 한글 본문(010202)
    - en: 영문 본문(010203)
    chr_cls_cd를 직접 넘기면 해당 값을 우선합니다.
    """
    if chr_cls_cd:
        return chr_cls_cd

    lang = normalize_text(language).lower()

    if lang in ["en", "eng", "english", "영문", "영어"]:
        return "010203"

    return "010202"


# =========================================================
# LAW endpoints
# =========================================================

@app.get("/law/search")
def search_law(
    query: str = Query(..., description="검색할 법령명 또는 키워드. 예: 법인세법"),
    search: int = Query(1, description="검색범위. 1=법령명, 2=본문검색"),
    display: int = Query(10, ge=1, le=100, description="검색 결과 수"),
    page: int = Query(1, ge=1, description="페이지 번호"),
    sort: str = Query("lasc", description="정렬옵션. 예: lasc, ldes, dasc, ddes")
):
    """
    국가법령정보 현행법령 목록 검색.
    GPT Action에서는 법령명 확인 및 law_id/MST 확인용으로 사용합니다.
    """
    oc = require_law_oc()

    params = {
        "OC": oc,
        "target": "law",
        "type": "JSON",
        "query": query,
        "search": search,
        "display": display,
        "page": page,
        "sort": sort,
    }

    res = call_law_api(LAW_SEARCH_URL, params=params)
    data = parse_law_response(res, "JSON")
    laws = normalize_law_search_response(data)
    best_law = find_first_law(laws, query)

    return {
        "query": query,
        "search": search,
        "page": page,
        "display": display,
        "count": len(laws),
        "best_law": best_law,
        "laws": laws,
        "note": "법령명으로 특정 조문을 바로 조회하려면 /law/article을 사용하세요."
    }


@app.get("/law/detail")
def get_law_detail(
    law_id: Optional[str] = Query(None, description="법령ID. 예: 009682"),
    mst: Optional[str] = Query(None, description="법령일련번호/MST"),
    article_no: Optional[str] = Query(None, description="조문번호. 예: 18, 18-2, 제18조의2"),
    response_type: str = Query("JSON", description="응답 형식: JSON, XML, HTML")
):
    """
    법령ID 또는 MST로 현행법령 본문/특정 조문 조회.
    law_id 또는 mst 중 하나는 필수입니다.
    """
    oc = require_law_oc()
    response_type_upper = response_type.upper()

    if response_type_upper not in ["JSON", "XML", "HTML"]:
        raise HTTPException(status_code=400, detail="response_type은 JSON, XML, HTML 중 하나여야 합니다.")

    if not law_id and not mst:
        raise HTTPException(status_code=400, detail="law_id 또는 mst 중 하나는 필수입니다.")

    params = {
        "OC": oc,
        "target": "law",
        "type": response_type_upper,
    }

    if law_id:
        params["ID"] = law_id
    if mst:
        params["MST"] = mst
    if article_no:
        params["JO"] = format_jo(article_no)

    res = call_law_api(LAW_SERVICE_URL, params=params)
    data = parse_law_response(res, response_type_upper)

    return {
        "law_id": law_id,
        "mst": mst,
        "article_no": article_no,
        "jo": format_jo(article_no) if article_no else None,
        "response_type": response_type_upper,
        "data": data,
    }


@app.get("/law/article")
def get_law_article(
    law_name: str = Query(..., description="법령명. 예: 법인세법, 소득세법, 조세특례제한법"),
    article_no: str = Query(..., description="조문번호. 예: 18, 18-2, 제18조의2"),
    response_type: str = Query("JSON", description="응답 형식: JSON, XML, HTML")
):
    """
    법령명 검색 후 가장 적절한 법령을 선택하여 특정 조문을 조회합니다.
    GPT Action에서는 이 엔드포인트를 가장 자주 사용하면 됩니다.
    """
    oc = require_law_oc()
    response_type_upper = response_type.upper()

    if response_type_upper not in ["JSON", "XML", "HTML"]:
        raise HTTPException(status_code=400, detail="response_type은 JSON, XML, HTML 중 하나여야 합니다.")

    # 1. 법령명 검색
    search_params = {
        "OC": oc,
        "target": "law",
        "type": "JSON",
        "query": law_name,
        "search": 1,
        "display": 10,
        "page": 1,
        "sort": "lasc",
    }

    search_res = call_law_api(LAW_SEARCH_URL, params=search_params)
    search_data = parse_law_response(search_res, "JSON")
    laws = normalize_law_search_response(search_data)
    selected_law = find_first_law(laws, law_name)

    if not selected_law:
        raise HTTPException(status_code=404, detail=f"{law_name}에 해당하는 법령을 찾지 못했습니다.")

    law_id = selected_law.get("law_id")
    mst = selected_law.get("mst")

    if not law_id and not mst:
        raise HTTPException(
            status_code=502,
            detail="법령 검색 결과에 law_id 또는 mst가 포함되어 있지 않습니다."
        )

    jo = format_jo(article_no)

    # 2. 특정 조문 조회
    detail_params = {
        "OC": oc,
        "target": "law",
        "type": response_type_upper,
        "JO": jo,
    }

    if law_id:
        detail_params["ID"] = law_id
    else:
        detail_params["MST"] = mst

    detail_res = call_law_api(LAW_SERVICE_URL, params=detail_params)
    detail_data = parse_law_response(detail_res, response_type_upper)

    return {
        "law_name": selected_law.get("law_name"),
        "law_short_name": selected_law.get("law_short_name"),
        "law_id": law_id,
        "mst": mst,
        "law_type": selected_law.get("law_type"),
        "ministry": selected_law.get("ministry"),
        "promulgation_date": selected_law.get("promulgation_date"),
        "enforcement_date": selected_law.get("enforcement_date"),
        "article_no": article_no,
        "jo": jo,
        "response_type": response_type_upper,
        "data": detail_data,
        "note": "과거 시행일 기준 조문 조회는 추후 target=eflaw 방식으로 별도 엔드포인트를 추가하는 것을 권장합니다."
    }


@app.get("/law/treaties/search")
def search_treaties(
    query: str = Query("", description="검색어. 예: 미국, 일본, 이중과세, 소득"),
    search: int = Query(1, ge=1, le=2, description="검색범위. 1=조약명, 2=본문검색"),
    display: int = Query(10, ge=1, le=100, description="검색 결과 수"),
    page: int = Query(1, ge=1, description="페이지 번호"),
    cls: Optional[int] = Query(None, description="조약분류. 1=양자조약, 2=다자조약"),
    natCd: Optional[int] = Query(None, description="국가법령정보 API 국가코드"),
    sort: str = Query("lasc", description="정렬옵션. 예: lasc, ldes, dasc, ddes, nasc, ndes, rasc, rdes")
):
    """
    국가법령정보 조약 목록 검색.
    조세조약, 이중과세방지협정, 제한세율 검토의 1차 검색용으로 사용합니다.
    내부적으로 lawSearch.do?target=trty를 호출합니다.
    """
    oc = require_law_oc()

    params = {
        "OC": oc,
        "target": "trty",
        "type": "JSON",
        "query": query,
        "search": search,
        "display": display,
        "page": page,
        "sort": sort,
    }

    if cls is not None:
        params["cls"] = cls

    if natCd is not None:
        params["natCd"] = natCd

    res = call_law_api(LAW_SEARCH_URL, params=params)
    data = parse_law_response(res, "JSON")
    treaties = normalize_treaty_search_response(data)
    best_treaty = find_first_treaty(treaties, query)

    return {
        "query": query,
        "search": search,
        "page": page,
        "display": display,
        "count": len(treaties),
        "best_treaty": best_treaty,
        "treaties": treaties,
        "note": (
            "조약 본문은 /law/treaties/detail에서 treaty_id 또는 query를 사용해 조회하세요. "
            "조세조약 적용 여부와 제한세율은 조약 본문, 국내 세법, 시행령, 예규 및 사실관계 확인이 함께 필요합니다."
        ),
    }


@app.get("/law/treaties/detail")
def get_treaty_detail(
    treaty_id: Optional[str] = Query(None, description="조약ID 또는 조약일련번호. /law/treaties/search 결과의 treaty_id 사용"),
    id: Optional[str] = Query(None, description="조약ID. GPT Action schema에서 id라는 이름으로 넘기는 경우를 위한 호환 파라미터"),
    query: Optional[str] = Query(None, description="treaty_id를 모를 때 사용할 검색어. 예: 미국, 일본, 소득"),
    language: str = Query("ko", description="본문 언어. ko=한글, en=영문"),
    chrClsCd: Optional[str] = Query(None, description="국가법령정보 API 조약 본문 언어 코드. 직접 지정 시 language보다 우선"),
    response_type: str = Query("JSON", description="응답 형식: JSON, XML, HTML")
):
    """
    국가법령정보 조약 본문 조회.
    treaty_id가 있으면 바로 lawService.do?target=trty를 호출하고,
    treaty_id가 없고 query가 있으면 조약 목록 검색 후 best_treaty를 선택하여 본문을 조회합니다.
    """
    oc = require_law_oc()
    response_type_upper = response_type.upper()

    if response_type_upper not in ["JSON", "XML", "HTML"]:
        raise HTTPException(status_code=400, detail="response_type은 JSON, XML, HTML 중 하나여야 합니다.")

    selected_treaty = None
    selected_treaty_id = normalize_text(treaty_id or id)

    if not selected_treaty_id and query:
        search_params = {
            "OC": oc,
            "target": "trty",
            "type": "JSON",
            "query": query,
            "search": 1,
            "display": 10,
            "page": 1,
            "sort": "lasc",
        }

        search_res = call_law_api(LAW_SEARCH_URL, params=search_params)
        search_data = parse_law_response(search_res, "JSON")
        treaties = normalize_treaty_search_response(search_data)
        selected_treaty = find_first_treaty(treaties, query)

        if selected_treaty:
            selected_treaty_id = normalize_text(
                selected_treaty.get("treaty_id") or selected_treaty.get("mst")
            )

    if not selected_treaty_id:
        raise HTTPException(
            status_code=400,
            detail="treaty_id 또는 id를 입력하거나, query를 입력해 조약을 검색할 수 있게 하세요."
        )

    params = {
        "OC": oc,
        "target": "trty",
        "type": response_type_upper,
        "ID": selected_treaty_id,
        "chrClsCd": treaty_language_to_chr_cls_cd(language, chrClsCd),
    }

    res = call_law_api(LAW_SERVICE_URL, params=params)
    data = parse_law_response(res, response_type_upper)

    return {
        "treaty_id": selected_treaty_id,
        "selected_treaty": selected_treaty,
        "query": query,
        "language": language,
        "chrClsCd": params["chrClsCd"],
        "response_type": response_type_upper,
        "data": data,
        "note": (
            "국가법령정보 조약 본문 API 결과입니다. 제한세율·원천징수 적용 판단은 "
            "조약상 수익적 소유자 요건, 국내세법상 원천징수 규정, 거주자증명서, 실질귀속자, "
            "LOB 조항 및 관련 예규·판례를 함께 확인해야 합니다."
        ),
    }



# =========================================================
# TAX / CASE / INTERPRETATION helpers
# =========================================================

TAX_LAW_ALIASES = {
    # 법인세
    "법인세": "법인세법",
    "법인세법": "법인세법",
    "법인세법시행령": "법인세법 시행령",
    "법인세법시행규칙": "법인세법 시행규칙",

    # 소득세
    "소득세": "소득세법",
    "소득세법": "소득세법",
    "소득세법시행령": "소득세법 시행령",
    "소득세법시행규칙": "소득세법 시행규칙",

    # 부가가치세
    "부가세": "부가가치세법",
    "부가가치세": "부가가치세법",
    "부가가치세법": "부가가치세법",
    "부가가치세법시행령": "부가가치세법 시행령",
    "부가가치세법시행규칙": "부가가치세법 시행규칙",

    # 상속세 및 증여세
    "상증세": "상속세 및 증여세법",
    "상증세법": "상속세 및 증여세법",
    "상속세및증여세법": "상속세 및 증여세법",
    "상속세 및 증여세법": "상속세 및 증여세법",
    "상증령": "상속세 및 증여세법 시행령",
    "상속세및증여세법시행령": "상속세 및 증여세법 시행령",
    "상속세 및 증여세법 시행령": "상속세 및 증여세법 시행령",
    "상증칙": "상속세 및 증여세법 시행규칙",
    "상속세및증여세법시행규칙": "상속세 및 증여세법 시행규칙",
    "상속세 및 증여세법 시행규칙": "상속세 및 증여세법 시행규칙",

    # 조세특례제한법
    "조특법": "조세특례제한법",
    "조세특례제한법": "조세특례제한법",
    "조특령": "조세특례제한법 시행령",
    "조세특례제한법시행령": "조세특례제한법 시행령",
    "조세특례제한법 시행령": "조세특례제한법 시행령",
    "조특칙": "조세특례제한법 시행규칙",
    "조세특례제한법시행규칙": "조세특례제한법 시행규칙",
    "조세특례제한법 시행규칙": "조세특례제한법 시행규칙",

    # 국세기본법 / 국세징수법
    "국기법": "국세기본법",
    "국세기본법": "국세기본법",
    "국세기본법시행령": "국세기본법 시행령",
    "국세기본법 시행령": "국세기본법 시행령",

    "국징법": "국세징수법",
    "국세징수법": "국세징수법",
    "국세징수법시행령": "국세징수법 시행령",
    "국세징수법 시행령": "국세징수법 시행령",

    # 국제조세
    "국조법": "국제조세조정에 관한 법률",
    "국제조세조정법": "국제조세조정에 관한 법률",
    "국제조세조정에관한법률": "국제조세조정에 관한 법률",
    "국제조세조정에 관한 법률": "국제조세조정에 관한 법률",
    "국조령": "국제조세조정에 관한 법률 시행령",
    "국제조세조정에관한법률시행령": "국제조세조정에 관한 법률 시행령",
    "국제조세조정에 관한 법률 시행령": "국제조세조정에 관한 법률 시행령",

    # 지방세
    "지방세법": "지방세법",
    "지방세법시행령": "지방세법 시행령",
    "지방세법 시행령": "지방세법 시행령",
    "지방세기본법": "지방세기본법",
    "지방세징수법": "지방세징수법",

    # 기타 주요 세법
    "종부세법": "종합부동산세법",
    "종합부동산세법": "종합부동산세법",
    "증권거래세법": "증권거래세법",
    "인지세법": "인지세법",
    "개별소비세법": "개별소비세법",
    "주세법": "주세법",
    "교육세법": "교육세법",
    "농어촌특별세법": "농어촌특별세법",
    "관세법": "관세법",
    "관세법시행령": "관세법 시행령",
    "관세법 시행령": "관세법 시행령",
}


TAX_LAW_KEYWORDS = [
    "세법",
    "조세",
    "국세",
    "지방세",
    "법인세",
    "소득세",
    "부가가치세",
    "상속세",
    "증여세",
    "종합부동산세",
    "증권거래세",
    "인지세",
    "개별소비세",
    "주세",
    "교육세",
    "농어촌특별세",
    "관세",
]


TAX_LAW_TARGETS = {
    # 법령
    "current_law_by_enforcement_date": "eflaw",
    "law": "law",

    # 법령 부가/이력/비교
    # 국가법령정보 OPEN API target은 서비스별로 다르므로, 운영 중 API 응답을 보고 조정할 수 있게
    # 아래 target명을 한 곳에서 관리합니다.
    "law_history": tax_history.EDITION,
    "law_article_history_by_date": "lsJoHst",
    "law_article_history_by_article": tax_history.ARTICLE,
    "old_and_new": "oldAndNew",
    "three_way_compare": "threeWay",

    # 판례/심판례/해석/행정규칙/별표
    "case": "prec",
    "tax_appeal": "ttSpecialDecc",
    "nts_interpretation": "ntsCgmExpc",
    "customs_interpretation": "kcsCgmExpc",
    "legal_interpretation": "expc",
    "constitutional_case": "detc",
    "admin_rule": "admrul",
    "law_attachment": "licbyl",

    # 법령지식베이스
    "law_term": "lstrm",
    "related_law": "relatedLs",
}


def normalize_tax_law_key(value: str) -> str:
    """
    세법명/약칭 비교용 정규화.
    공백, 가운데점, 일부 특수문자를 제거합니다.
    """
    text = normalize_text(value)
    return (
        text.replace(" ", "")
        .replace("ㆍ", "")
        .replace("·", "")
        .replace(".", "")
        .replace(",", "")
        .replace("(", "")
        .replace(")", "")
    )


def resolve_tax_law_name(law_name: str) -> str:
    """
    사용자가 입력한 세법 약칭을 국가법령정보 법령명으로 변환합니다.
    예: 조특법 -> 조세특례제한법, 상증세법 -> 상속세 및 증여세법
    """
    key = normalize_tax_law_key(law_name)
    if key in TAX_LAW_ALIASES:
        return TAX_LAW_ALIASES[key]
    return normalize_text(law_name)


def is_tax_law_record(law: dict[str, Any]) -> bool:
    """
    국가법령정보 검색 결과 중 조세법령으로 볼 수 있는 항목만 필터링합니다.
    """
    law_name = normalize_text(law.get("law_name"))
    law_short_name = normalize_text(law.get("law_short_name"))
    target = f"{law_name} {law_short_name}"

    if any(keyword in target for keyword in TAX_LAW_KEYWORDS):
        return True

    normalized_target = normalize_tax_law_key(target)
    for alias_key, canonical_name in TAX_LAW_ALIASES.items():
        if alias_key in normalized_target:
            return True
        if normalize_tax_law_key(canonical_name) in normalized_target:
            return True

    return False


def search_law_items(
    query: str,
    search: int = 1,
    display: int = 10,
    page: int = 1,
    sort: str = "lasc",
    target: str = "law",
    extra_params: Optional[dict[str, Any]] = None,
) -> list[dict[str, Any]]:
    """
    국가법령정보 lawSearch.do 호출용 내부 helper.
    기본 target은 law이지만 eflaw 등 법령계열 target도 호출할 수 있습니다.
    """
    oc = require_law_oc()

    params = {
        "OC": oc,
        "target": target,
        "type": "JSON",
        "query": query,
        "search": search,
        "display": display,
        "page": page,
        "sort": sort,
    }

    if extra_params:
        params.update(extra_params)

    res = call_law_api(LAW_SEARCH_URL, params=params)
    data = parse_law_response(res, "JSON")

    if target in ["law", "eflaw"]:
        return normalize_law_search_response(data)

    generic = normalize_generic_legal_search_response(data)
    return generic["items"]


def normalize_generic_legal_search_response(data: Any) -> dict[str, Any]:
    """
    판례, 심판례, 해석례, 행정규칙, 별표서식, 용어 등 목록 응답을
    GPT가 공통적으로 다룰 수 있도록 느슨하게 정규화합니다.
    """
    if not isinstance(data, dict):
        return {"total_count": None, "page": None, "items": [], "raw": data}

    root = data
    # LawSearch, PrecSearch 등 루트가 하나인 케이스를 흡수
    for key in [
        "LawSearch", "lawSearch",
        "PrecSearch", "precSearch",
        "DeccSearch", "deccSearch",
        "ExpcSearch", "expcSearch",
        "DetcSearch", "detcSearch",
        "AdmRulSearch", "admrulSearch",
        "LicBylSearch", "licbylSearch",
        "LsTrmSearch", "lstrmSearch",
        "Search", "search"
    ]:
        if isinstance(data.get(key), dict):
            root = data.get(key)
            break

    total_count = pick_first(root, "totalCnt", "totalCount", "총건수", "검색건수", "검색결과갯수")
    page = pick_first(root, "page", "페이지", "결과페이지번호", "출력페이지")

    items = find_first_list(
        root,
        preferred_keys=[
            "prec", "decc", "expc", "detc", "admrul", "licbyl", "lstrm",
            "law", "item", "items", "list", "data", "result", "results"
        ],
    )

    normalized = []
    for item in items:
        if not isinstance(item, dict):
            continue

        normalized.append({
            "id": pick_first(
                item,
                "판례일련번호", "판례정보일련번호",
                "특별행정심판재결례일련번호", "행정심판재결례일련번호",
                "법령해석일련번호", "헌재결정례일련번호",
                "행정규칙일련번호", "행정규칙ID",
                "별표일련번호", "관련법령일련번호",
                "법령용어ID", "용어ID",
                "ID", "id", "MST", "mst"
            ),
            "title": pick_first(
                item,
                "사건명", "안건명", "재결례명", "판례명", "헌재결정례명",
                "법령해석례명", "법령해석명",
                "행정규칙명", "별표명", "법령용어명", "용어명",
                "법령명한글", "법령명", "title", "name"
            ),
            "case_no": pick_first(item, "사건번호", "청구번호", "안건번호", "발령번호", "공포번호", "nb", "itmno"),
            "date": pick_first(
                item,
                "선고일자", "의결일자", "처분일자", "해석일자", "회신일자",
                "종국일자", "발령일자", "시행일자", "공포일자", "등록일자",
                "prncYd", "rslYd", "explYd", "edYd", "date"
            ),
            "court_or_authority": pick_first(
                item,
                "법원명", "처분청", "재결청", "질의기관명", "해석기관명", "회신기관명",
                "소관부처명", "데이터출처명", "authority"
            ),
            "category": pick_first(
                item,
                "사건종류명", "재결구분명", "재결례유형명", "세목",
                "행정규칙종류", "별표종류", "법령종류", "category"
            ),
            "detail_link": pick_first(
                item,
                "판례상세링크", "행정심판재결례상세링크", "법령해석례상세링크", "법령해석상세링크",
                "헌재결정례상세링크", "행정규칙상세링크", "별표법령상세링크", "상세링크",
                "detailLink", "detail_link"
            ),
            "file_link": pick_first(item, "별표서식파일링크", "별표서식PDF파일링크", "파일링크", "PDF파일링크"),
            "raw": item,
        })

    return {
        "total_count": total_count,
        "page": page,
        "count": len(normalized),
        "items": normalized,
        "raw": data,
    }


def call_law_search_target(
    target: str,
    query: str = "",
    search: Optional[int] = 1,
    display: int = 10,
    page: int = 1,
    sort: Optional[str] = None,
    response_type: str = "JSON",
    extra_params: Optional[dict[str, Any]] = None,
):
    """
    국가법령정보 lawSearch.do target별 프록시.
    """
    oc = require_law_oc()
    response_type_upper = response_type.upper()

    if response_type_upper not in ["JSON", "XML", "HTML"]:
        raise HTTPException(status_code=400, detail="response_type은 JSON, XML, HTML 중 하나여야 합니다.")

    params = {
        "OC": oc,
        "target": target,
        "type": response_type_upper,
        "query": query,
        "display": display,
        "page": page,
    }

    if search is not None:
        params["search"] = search
    if sort:
        params["sort"] = sort
    if extra_params:
        params.update(extra_params)

    res = call_law_api(LAW_SEARCH_URL, params=params)
    data = parse_law_response(res, response_type_upper)

    if response_type_upper == "JSON":
        normalized = normalize_generic_legal_search_response(data)
    else:
        normalized = None

    return {
        "target": target,
        "query": query,
        "search": search,
        "page": page,
        "display": display,
        "sort": sort,
        "response_type": response_type_upper,
        "normalized": normalized,
        "data": data,
    }


def call_law_service_target(
    target: str,
    item_id: Optional[str] = None,
    lm: Optional[str] = None,
    response_type: str = "JSON",
    extra_params: Optional[dict[str, Any]] = None,
):
    """
    국가법령정보 lawService.do target별 프록시.
    ID 또는 LM 중 하나를 사용합니다.
    """
    oc = require_law_oc()
    response_type_upper = response_type.upper()

    if response_type_upper not in ["JSON", "XML", "HTML"]:
        raise HTTPException(status_code=400, detail="response_type은 JSON, XML, HTML 중 하나여야 합니다.")

    if not item_id and not lm and not extra_params:
        raise HTTPException(status_code=400, detail="ID, LM 또는 추가 조회 파라미터 중 하나는 필요합니다.")

    params = {
        "OC": oc,
        "target": target,
        "type": response_type_upper,
    }

    if item_id:
        params["ID"] = item_id
    if lm:
        params["LM"] = lm
    if extra_params:
        params.update(extra_params)

    res = call_law_api(LAW_SERVICE_URL, params=params)
    data = parse_law_response(res, response_type_upper)

    return {
        "target": target,
        "id": item_id,
        "lm": lm,
        "response_type": response_type_upper,
        "params_used": {k: v for k, v in params.items() if k != "OC"},
        "data": data,
    }


def find_first_generic_item(normalized: Optional[dict[str, Any]], query: str = "") -> Optional[dict[str, Any]]:
    """
    normalize_generic_legal_search_response 결과에서 첫 번째 또는 제목 일치 항목 선택.
    """
    if not normalized:
        return None

    items = normalized.get("items") or []
    if not items:
        return None

    q = normalize_text(query).replace(" ", "")
    if not q:
        return items[0]

    for item in items:
        title = normalize_text(item.get("title")).replace(" ", "")
        if title == q:
            return item

    for item in items:
        title = normalize_text(item.get("title")).replace(" ", "")
        if q and q in title:
            return item

    return items[0]


# =========================================================
# TAX LAW endpoints
# =========================================================

@app.get("/tax/laws/catalog")
def tax_law_catalog():
    """
    GPT가 자주 쓰는 조세법령명/약칭 목록을 반환합니다.
    국가법령정보 API 호출 없이 서버 내부 alias 기준으로 반환합니다.
    """
    canonical_names = sorted(set(TAX_LAW_ALIASES.values()))

    return {
        "count": len(canonical_names),
        "tax_laws": canonical_names,
        "aliases": TAX_LAW_ALIASES,
        "note": (
            "This catalog is a server-side convenience list. "
            "Use /tax/laws/search or /tax/laws/article to verify current law metadata from the Korea Law Open API."
        )
    }


@app.get("/tax/laws/search")
def search_tax_laws(
    query: str = Query(..., description="검색어. 예: 법인세법, 조특법, 감가상각, 배당, 원천징수"),
    search: int = Query(1, description="검색범위. 1=법령명, 2=본문검색"),
    display: int = Query(10, ge=1, le=100, description="검색 결과 수"),
    page: int = Query(1, ge=1, description="페이지 번호"),
    sort: str = Query("lasc", description="정렬옵션. 예: lasc, ldes, dasc, ddes"),
    tax_only: bool = Query(True, description="True이면 조세법령으로 보이는 결과만 필터링")
):
    """
    조세법령 검색 전용 endpoint.
    내부적으로 국가법령정보 lawSearch.do?target=law 를 호출한 뒤,
    세법 관련 결과를 우선 정리합니다.
    """
    resolved_query = resolve_tax_law_name(query)

    laws = search_law_items(
        query=resolved_query,
        search=search,
        display=display,
        page=page,
        sort=sort,
        target="law",
    )

    filtered_laws = [law for law in laws if is_tax_law_record(law)] if tax_only else laws
    best_law = find_first_law(filtered_laws, resolved_query)

    return {
        "query": query,
        "resolved_query": resolved_query,
        "search": search,
        "page": page,
        "display": display,
        "tax_only": tax_only,
        "count": len(filtered_laws),
        "best_law": best_law,
        "laws": filtered_laws,
        "note": (
            "Tax law search uses the general Korea Law Open API target=law, "
            "then applies server-side tax law alias resolution and filtering."
        )
    }


@app.get("/tax/laws/article")
def get_tax_law_article(
    law_name: str = Query(..., description="세법명 또는 약칭. 예: 법인세법, 조특법, 상증세법"),
    article_no: str = Query(..., description="조문번호. 예: 18, 18-2, 제18조의2"),
    response_type: str = Query("JSON", description="응답 형식: JSON, XML, HTML")
):
    """
    조세법령 조문 조회 전용 endpoint.
    세법 약칭을 먼저 정식 법령명으로 보정한 뒤 /law/article과 같은 방식으로 조회합니다.
    """
    oc = require_law_oc()
    response_type_upper = response_type.upper()

    if response_type_upper not in ["JSON", "XML", "HTML"]:
        raise HTTPException(status_code=400, detail="response_type은 JSON, XML, HTML 중 하나여야 합니다.")

    resolved_law_name = resolve_tax_law_name(law_name)

    laws = search_law_items(
        query=resolved_law_name,
        search=1,
        display=10,
        page=1,
        sort="lasc",
        target="law",
    )

    selected_law = find_first_law(laws, resolved_law_name)

    if not selected_law:
        raise HTTPException(status_code=404, detail=f"{law_name}에 해당하는 조세법령을 찾지 못했습니다.")

    law_id = selected_law.get("law_id")
    mst = selected_law.get("mst")

    if not law_id and not mst:
        raise HTTPException(status_code=502, detail="법령 검색 결과에 law_id 또는 mst가 포함되어 있지 않습니다.")

    jo = format_jo(article_no)

    params = {
        "OC": oc,
        "target": "law",
        "type": response_type_upper,
        "JO": jo,
    }

    if law_id:
        params["ID"] = law_id
    else:
        params["MST"] = mst

    res = call_law_api(LAW_SERVICE_URL, params=params)
    data = parse_law_response(res, response_type_upper)

    return {
        "input_law_name": law_name,
        "resolved_law_name": resolved_law_name,
        "law_name": selected_law.get("law_name"),
        "law_short_name": selected_law.get("law_short_name"),
        "law_id": law_id,
        "mst": mst,
        "law_type": selected_law.get("law_type"),
        "ministry": selected_law.get("ministry"),
        "promulgation_date": selected_law.get("promulgation_date"),
        "enforcement_date": selected_law.get("enforcement_date"),
        "article_no": article_no,
        "jo": jo,
        "response_type": response_type_upper,
        "data": data,
        "note": (
            "This endpoint resolves common Korean tax law aliases before article lookup. "
            "For related 시행령/시행규칙 provisions, use /tax/laws/package to identify related law IDs first."
        )
    }


@app.get("/tax/laws/package")
def get_tax_law_package(
    law_name: str = Query(..., description="세법명 또는 약칭. 예: 법인세법, 조특법, 상증세법")
):
    """
    특정 세법의 본법, 시행령, 시행규칙 검색 결과를 함께 반환합니다.
    조문번호는 법/시행령/시행규칙 간에 일치하지 않을 수 있으므로 여기서는 법령 메타데이터만 반환합니다.
    """
    resolved_law_name = resolve_tax_law_name(law_name)
    base_name = resolved_law_name.replace(" 시행령", "").replace(" 시행규칙", "")

    candidates = [
        base_name,
        f"{base_name} 시행령",
        f"{base_name} 시행규칙",
    ]

    results = []
    for candidate in candidates:
        laws = search_law_items(
            query=candidate,
            search=1,
            display=10,
            page=1,
            sort="lasc",
            target="law",
        )
        selected = find_first_law(laws, candidate)

        results.append({
            "query": candidate,
            "matched_law": selected,
            "candidate_count": len(laws),
            "candidates": laws[:5],
        })

    return {
        "input_law_name": law_name,
        "resolved_law_name": resolved_law_name,
        "base_law_name": base_name,
        "package": results,
        "note": (
            "This endpoint identifies the main tax law, enforcement decree, and enforcement rule. "
            "Do not assume the same article number applies across law/decree/rule."
        )
    }


def _law_date(value: Any) -> Optional[str]:
    value = str(value or "")
    if not re.fullmatch(r"[0-9]{8}", value):
        return None
    try:
        datetime.strptime(value, "%Y%m%d")
    except ValueError:
        return None
    return value


def _select_dated_tax_law(name: str, as_of: str) -> dict[str, Any]:
    # eflaw defaults can exclude history; efYd is a range, not an as-of date.
    # Read every returned page because multiple amendments can share a date.
    size = 100
    target = TAX_LAW_TARGETS["current_law_by_enforcement_date"]
    params = {"nw": "1,2,3", "efYd": f"19000101~{as_of}"}
    # A quoted modern title may omit earlier spellings. Use the same verified
    # ID and unquoted search as the editions endpoint for those statutes.
    query = f'"{name}"'
    ident = None
    if name in tax_history.HISTORICAL_NAMES:
        ident = tax_history._identify(name, search_law_items)
        params["LID"] = ident
        query = name
    candidates = {}
    total = None
    seen = set()
    for page in range(1, 21):
        result = call_law_search_target(
            target=target, query=query, search=1, display=size,
            page=page, sort="efdes", response_type="JSON", extra_params=params,
        )
        data = result.get("data")
        root = data.get("LawSearch") if isinstance(data, dict) else None
        try:
            count = int(root["totalCnt"])
            returned_page = int(root["page"])
        except (TypeError, KeyError, ValueError):
            raise HTTPException(502, "법령 연혁 조회 응답의 페이지 정보를 확인하지 못했습니다.")
        if (count < 0 or count > 20 * size or returned_page != page
                or (total is not None and total != count)):
            raise HTTPException(502, "법령 연혁 목록의 완전성을 확인하지 못했습니다.")
        total = count
        items = normalize_law_search_response(data)
        if len(items) != min(size, max(0, total - (page - 1) * size)):
            raise HTTPException(502, "법령 연혁 목록에 누락된 결과가 있습니다.")
        page_keys = {
            (str(item.get("mst")), str(item.get("law_id")), str(item.get("enforcement_date")))
            for item in items
        }
        if len(page_keys) != len(items) or seen.intersection(page_keys):
            raise HTTPException(502, "법령 연혁 페이지에 중복된 결과가 있습니다.")
        seen.update(page_keys)
        for item in items:
            if ident is not None:
                if not tax_history.same_law(item.get("law_name"), item.get("law_id"), name, ident):
                    raise HTTPException(502, "기준일 검색 결과의 법령명 또는 ID가 일치하지 않습니다.")
                # Keep provider spelling in raw. Expose the verified name for selection.
                item = dict(item, law_name=name, law_id=ident)
            elif normalize_text(item.get("law_name")) != name:
                continue
            effective = _law_date(item.get("enforcement_date"))
            promulgated = _law_date(item.get("promulgation_date"))
            raw = item["raw"]
            if not (effective and promulgated and raw.get("공포번호")
                    and re.fullmatch(r"[0-9]+", str(item.get("mst") or ""))
                    and re.fullmatch(r"[0-9]+", str(item.get("law_id") or ""))):
                raise HTTPException(502, "법령 연혁 결과의 식별 정보가 불완전합니다.")
            if effective <= as_of:
                candidates[(effective, promulgated, str(item["mst"]))] = item
        if page * size >= total:
            break
    if not candidates:
        raise HTTPException(404, f"{name}의 기준일 시행본을 확인하지 못했습니다.")
    latest = max(key[:2] for key in candidates)
    matching = [item for key, item in candidates.items() if key[:2] == latest]
    if len(matching) != 1:
        raise HTTPException(502, "같은 시행일·공포일의 복수 시행본을 구별할 수 없습니다.")
    selected = matching[0]
    if selected.get("revision_type") in ("폐지", "타법폐지"):
        raise HTTPException(404, f"{name}은 기준일에 폐지된 법령입니다.")
    return selected


def _guard_future_whole_article_phase(basic, jo, as_of):
    """Reject a contradictory future whole-article entry, not future subparts."""
    phase_text = basic.get("조문시행일자문자열")
    if not isinstance(phase_text, str):
        return
    article = f"제{int(jo[:4])}조"
    branch = int(jo[4:])
    if branch:
        article += f"의{branch}"
    # Date headers may immediately follow the preceding article branch digit.
    headers = list(re.finditer(r"([0-9]{8})\s*:", phase_text))
    for index, header in enumerate(headers):
        end = headers[index + 1].start() if index + 1 < len(headers) else len(phase_text)
        refs = {re.sub(r"\s+", "", v) for v in phase_text[header.end():end].split(",")}
        if article not in refs:
            continue
        phase = _law_date(header.group(1))
        if not phase or phase > as_of:
            raise HTTPException(502, "요청 조문의 별도 시행일과 기준일을 대조할 수 없습니다. 연혁 본문과 부칙을 확인하세요.")


def _validate_dated_tax_article(detail, selected, jo, as_of):
    data = detail.get("data")
    law = data.get("법령") if isinstance(data, dict) else None
    law = law if isinstance(law, dict) else {}
    basic = law.get("기본정보")
    basic = basic if isinstance(basic, dict) else {}
    raw = selected["raw"]
    def number(value):
        return str(value or "").lstrip("0")
    title = normalize_text(basic.get("법령명_한글"))
    name = normalize_text(selected["law_name"])
    title_ok = title == name
    if name in tax_history.HISTORICAL_NAMES:
        title_ok = tax_history.same_law(title, basic.get("법령ID"), name, selected["law_id"])
    if not (
        title_ok
        and number(basic.get("법령ID")) == number(selected["law_id"])
        and _law_date(basic.get("공포일자")) == selected["promulgation_date"]
        and number(basic.get("공포번호")) == number(raw.get("공포번호"))
        and _law_date(basic.get("시행일자")) == selected["enforcement_date"]
    ):
        raise HTTPException(502, "반환된 본문이 선택한 법령 및 시행일과 일치하지 않습니다.")
    section = law.get("조문")
    articles = section.get("조문단위") if isinstance(section, dict) else None
    articles = [articles] if isinstance(articles, dict) else articles
    if not isinstance(articles, list):
        raise HTTPException(404, "해당 시행본에서 요청한 조문을 확인하지 못했습니다.")
    targets = [item for item in articles if (
        isinstance(item, dict) and item.get("조문여부") in ("조문", "전문")
        and number(item.get("조문번호")) == number(jo[:4])
        and number(item.get("조문가지번호")) == number(jo[4:])
    )]
    article_dates = [_law_date(item.get("조문시행일자")) for item in targets]
    if not article_dates:
        raise HTTPException(404, "해당 시행본에서 요청한 조문을 확인하지 못했습니다.")
    _guard_future_whole_article_phase(basic, jo, as_of)
    if any(not day or day > as_of for day in article_dates):
        raise HTTPException(502, "요청 조문의 시행일이 누락되었거나 기준일보다 늦습니다.")


class _DatedLawFrameParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.sources = []

    def handle_starttag(self, tag, attrs):
        if tag != "iframe":
            return
        ids = [value for key, value in attrs if key == "id"]
        if "lawService" in ids:
            sources = [value for key, value in attrs if key == "src"]
            self.sources.append(sources[0] if ids == ["lawService"] and len(sources) == 1 else None)


def _validate_dated_output_format(detail, json_detail, selected, jo, as_of, kind):
    data = detail.get("data")
    source = data.get("text") if isinstance(data, dict) else None
    invalid = HTTPException(502, "요청한 응답 형식에서 선택한 시행본을 확인하지 못했습니다.")
    if not isinstance(source, str) or not source:
        raise invalid
    if kind == "XML":
        try:
            # Provider output needs no document type or external entities.
            if re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", source, re.I):
                raise invalid
            tree = ET.fromstring(source)
        except ET.ParseError:
            raise invalid
        if tree.tag != "법령":
            raise invalid
        basic = tree.find("기본정보")
        units = tree.findall("조문/조문단위")
        translated = {"data": {"법령": {
            "기본정보": {key: basic.findtext(key) for key in (
                "법령명_한글", "법령ID", "공포일자", "공포번호", "시행일자"
            )} if basic is not None else {},
            "조문": {"조문단위": [{key: unit.findtext(key) for key in (
                "조문여부", "조문번호", "조문가지번호", "조문시행일자"
            )} for unit in units]},
        }}}
        _validate_dated_tax_article(translated, selected, jo, as_of)
        # Require matching operative content as well as response metadata. JSON and
        # XML may differ in line wrapping and JSON container keys.
        def joined(value):
            if isinstance(value, str):
                return re.sub(r"\s+", "", value)
            if isinstance(value, list):
                return "".join(joined(item) for item in value)
            if isinstance(value, dict):
                return "".join(joined(value[key]) for key in (
                    "조문내용", "항내용", "호내용", "목내용", "항", "호", "목"
                ) if key in value)
            return ""
        def matches(number, branch, kind):
            return (kind in ("조문", "전문") and str(number or "").lstrip("0") == jo[:4].lstrip("0")
                    and str(branch or "").lstrip("0") == jo[4:].lstrip("0"))
        expected = json_detail["data"]["법령"]["조문"]["조문단위"]
        expected = [expected] if isinstance(expected, dict) else expected
        expected = {joined(unit) for unit in expected if isinstance(unit, dict) and matches(
            unit.get("조문번호"), unit.get("조문가지번호"), unit.get("조문여부")
        )}
        actual = set()
        def from_xml(unit):
            return "".join(re.sub(r"\s+", "", "".join(child.itertext()))
                           for child in unit.iter() if child.tag in (
                               "조문내용", "항내용", "호내용", "목내용"
                           ))
        for unit in units:
            if matches(unit.findtext("조문번호"), unit.findtext("조문가지번호"), unit.findtext("조문여부")):
                actual.add(from_xml(unit))
        if not expected or "" in expected or expected != actual:
            raise HTTPException(502, "XML 조문 내용이 검증된 JSON 조문과 일치하지 않습니다.")
        return
    parser = _DatedLawFrameParser()
    parser.feed(source)
    parser.close()
    if len(parser.sources) != 1 or not parser.sources[0]:
        raise invalid
    try:
        frame = urlsplit(parser.sources[0])
        values = parse_qs(frame.query, keep_blank_values=True)
    except ValueError:
        raise invalid
    if (frame.scheme != "https" or frame.netloc != "www.law.go.kr"
            or frame.path != "/LSW/lsInfoP.do" or frame.fragment
            or any(values.get(key) != [str(value)] for key, value in (
                ("lsiSeq", selected["mst"]), ("efYd", selected["enforcement_date"]),
                ("joNo", jo[:4]), ("joBrNo", jo[4:]),
            ))):
        raise invalid


@app.get("/tax/laws/effective-article")
def get_tax_law_effective_article(
    law_name: str = Query(..., description="세법명 또는 약칭. 예: 법인세법, 소득세법, 조특법"),
    article_no: str = Query(..., description="조문번호. 예: 18, 18-2, 제18조의2"),
    effective_date: str = Query(..., description="검토 기준일 YYYYMMDD. 예: 20220101"),
    response_type: str = Query("JSON", description="응답 형식: JSON, XML, HTML")
):
    """검토 기준일에 시행 중인 법령 버전의 조문을 조회합니다."""
    effective_date = _law_date(effective_date)
    if not effective_date or effective_date < "19000101":
        raise HTTPException(400, "검토 기준일은 유효한 YYYYMMDD 날짜여야 합니다.")
    response_type = response_type.upper()
    if response_type not in ("JSON", "XML", "HTML"):
        raise HTTPException(400, "response_type은 JSON, XML, HTML 중 하나여야 합니다.")
    resolved_law_name = normalize_text(resolve_tax_law_name(law_name))
    jo = format_jo(article_no)
    selected_law = _select_dated_tax_law(resolved_law_name, effective_date)
    detail = call_law_service_target(
        target="eflaw",
        response_type="JSON",
        extra_params={"JO": jo, "MST": selected_law["mst"], "efYd": selected_law["enforcement_date"]},
    )
    _validate_dated_tax_article(detail, selected_law, jo, effective_date)
    if response_type != "JSON":
        formatted = call_law_service_target(
            target="eflaw", response_type=response_type, extra_params={
                "JO": jo, "MST": selected_law["mst"], "efYd": selected_law["enforcement_date"],
            },
        )
        _validate_dated_output_format(formatted, detail, selected_law, jo, effective_date, response_type)
        detail = formatted
    return {
        "input_law_name": law_name,
        "resolved_law_name": resolved_law_name,
        "effective_date": effective_date,
        "article_no": article_no,
        "jo": jo,
        "selected_law": selected_law,
        "detail": detail,
        "note": "기준일 시행본입니다. 거래일·과세기간별 적용례와 경과조치는 부칙에서 별도로 확인하세요.",
    }




@app.get("/tax/laws/history")
def search_tax_law_history(
    law_name: str = Query(..., description="세법명 또는 약칭. 예: 법인세법, 소득세법, 조특법"),
    display: int = Query(10, ge=1, le=100, description="검색 결과 수"),
    page: int = Query(1, ge=1, description="페이지 번호"),
    sort: str = Query("ddes", description="정렬옵션"),
    response_type: str = Query("JSON", description="응답 형식: JSON, XML, HTML"),
    target: Optional[str] = Query(None, description="필요 시 API target 직접 지정. 기본값은 eflaw")
):
    """
    법령 ID를 확인하여 현행 및 과거 판본을 조회합니다.
    """
    resolved_law_name = resolve_tax_law_name(law_name)
    if target in (None, "", "lsHst", tax_history.EDITION):
        return tax_history.editions(sys.modules[__name__], resolved_law_name, display, page, sort, response_type)
    target_value = target

    return call_law_search_target(
        target=target_value,
        query=resolved_law_name,
        search=None,
        display=display,
        page=page,
        sort=sort,
        response_type=response_type,
    )


@app.get("/tax/laws/article-history")
def search_tax_law_article_history(
    law_name: str = Query(..., description="세법명 또는 약칭. 예: 법인세법, 조특법"),
    article_no: Optional[str] = Query(None, description="조문번호. 예: 18, 18-2"),
    start_date: Optional[str] = Query(None, description="검색 시작일 YYYYMMDD"),
    end_date: Optional[str] = Query(None, description="검색 종료일 YYYYMMDD"),
    display: int = Query(10, ge=1, le=100, description="검색 결과 수"),
    page: int = Query(1, ge=1, description="페이지 번호"),
    sort: str = Query("ddes", description="정렬옵션"),
    response_type: str = Query("JSON", description="응답 형식: JSON, XML, HTML"),
    target: Optional[str] = Query(None, description="필요 시 API target 직접 지정. 기본값은 lsJoHstInf")
):
    """
    조문별 변경 이력을 조회합니다. 시작일과 종료일은 조문변경일 기준이며 양 끝을 포함합니다.
    """
    resolved_law_name = resolve_tax_law_name(law_name)
    if target in (None, "", "lsJoHst", tax_history.ARTICLE):
        return tax_history.articles(sys.modules[__name__], resolved_law_name, article_no, start_date, end_date,
                                    display, page, sort, response_type)
    target_value = target

    extra_params = {}
    if article_no:
        extra_params["JO"] = format_jo(article_no)
    if start_date and end_date:
        extra_params["efYd"] = f"{start_date}~{end_date}"
    elif start_date:
        extra_params["efYd"] = start_date

    return call_law_search_target(
        target=target_value,
        query=resolved_law_name,
        search=None,
        display=display,
        page=page,
        sort=sort,
        response_type=response_type,
        extra_params=extra_params,
    )


@app.get("/tax/laws/compare")
def get_tax_law_old_and_new_compare(
    law_name: str = Query(..., description="세법명 또는 약칭. 예: 법인세법, 조특법"),
    law_id: Optional[str] = Query(None, description="법령ID. 없으면 법령명으로 검색 후 best law 사용"),
    mst: Optional[str] = Query(None, description="법령 마스터 번호"),
    promulgation_date: Optional[str] = Query(None, description="공포일자 LD YYYYMMDD"),
    promulgation_no: Optional[str] = Query(None, description="공포번호 LN"),
    response_type: str = Query("JSON", description="응답 형식: JSON, XML, HTML"),
    target: Optional[str] = Query(None, description="필요 시 API target 직접 지정. 기본값은 oldAndNew")
):
    """
    세법 신구법 비교 본문 조회.
    law_id 또는 mst가 없으면 현행 법령 검색으로 식별 후 oldAndNew service를 호출합니다.
    """
    resolved_law_name = resolve_tax_law_name(law_name)
    selected_law = None

    if not law_id and not mst:
        laws = search_law_items(query=resolved_law_name, search=1, display=10, page=1, sort="lasc", target="law")
        selected_law = find_first_law(laws, resolved_law_name)
        if selected_law:
            law_id = selected_law.get("law_id")
            mst = selected_law.get("mst")

    extra_params = {}
    if law_id:
        extra_params["ID"] = law_id
    if mst:
        extra_params["MST"] = mst
    if resolved_law_name:
        extra_params["LM"] = resolved_law_name
    if promulgation_date:
        extra_params["LD"] = promulgation_date
    if promulgation_no:
        extra_params["LN"] = promulgation_no

    return {
        "input_law_name": law_name,
        "resolved_law_name": resolved_law_name,
        "selected_law": selected_law,
        "compare": call_law_service_target(
            target=target or TAX_LAW_TARGETS["old_and_new"],
            response_type=response_type,
            extra_params=extra_params,
        ),
    }


@app.get("/tax/laws/three-way-compare")
def get_tax_law_three_way_compare(
    law_name: str = Query(..., description="세법명 또는 약칭. 예: 법인세법, 조특법"),
    law_id: Optional[str] = Query(None, description="법령ID. 없으면 법령명으로 검색 후 best law 사용"),
    mst: Optional[str] = Query(None, description="법령 마스터 번호"),
    response_type: str = Query("JSON", description="응답 형식: JSON, XML, HTML"),
    target: Optional[str] = Query(None, description="필요 시 API target 직접 지정. 기본값은 threeWay")
):
    """
    세법 3단 비교 본문 조회.
    target명은 서비스 운영 중 법제처 응답에 맞춰 TAX_LAW_TARGETS['three_way_compare']에서 조정할 수 있습니다.
    """
    resolved_law_name = resolve_tax_law_name(law_name)
    selected_law = None

    if not law_id and not mst:
        laws = search_law_items(query=resolved_law_name, search=1, display=10, page=1, sort="lasc", target="law")
        selected_law = find_first_law(laws, resolved_law_name)
        if selected_law:
            law_id = selected_law.get("law_id")
            mst = selected_law.get("mst")

    extra_params = {}
    if law_id:
        extra_params["ID"] = law_id
    if mst:
        extra_params["MST"] = mst
    if resolved_law_name:
        extra_params["LM"] = resolved_law_name

    return {
        "input_law_name": law_name,
        "resolved_law_name": resolved_law_name,
        "selected_law": selected_law,
        "three_way_compare": call_law_service_target(
            target=target or TAX_LAW_TARGETS["three_way_compare"],
            response_type=response_type,
            extra_params=extra_params,
        ),
    }


# =========================================================
# TAX CASE / APPEAL / INTERPRETATION endpoints
# =========================================================

@app.get("/tax/cases/search")
def search_tax_cases(
    query: str = Query("", description="검색어. 예: 명의신탁, 부가가치세, 실질과세"),
    search: int = Query(1, ge=1, le=2, description="검색범위. 1=판례명, 2=본문검색"),
    display: int = Query(10, ge=1, le=100, description="검색 결과 수"),
    page: int = Query(1, ge=1, description="페이지 번호"),
    org: Optional[str] = Query(None, description="법원종류. 대법원=400201, 하위법원=400202"),
    curt: Optional[str] = Query(None, description="법원명. 예: 대법원, 서울고등법원"),
    jo: Optional[str] = Query(None, alias="JO", description="참조법령명. 예: 법인세법, 부가가치세법"),
    date: Optional[str] = Query(None, description="선고일자 YYYYMMDD"),
    prncYd: Optional[str] = Query(None, description="선고일자 범위. 예: 20240101~20241231"),
    nb: Optional[str] = Query(None, description="사건번호"),
    datSrcNm: str = Query("국세법령정보시스템", description="데이터출처명. 예: 국세법령정보시스템, 대법원"),
    sort: str = Query("ddes", description="정렬옵션. ddes=선고일자 내림차순"),
    response_type: str = Query("JSON", description="응답 형식: JSON, XML, HTML")
):
    extra_params = {
        "org": org,
        "curt": curt,
        "JO": jo,
        "date": date,
        "prncYd": prncYd,
        "nb": nb,
        "datSrcNm": datSrcNm,
    }

    return call_law_search_target(
        target=TAX_LAW_TARGETS["case"],
        query=query,
        search=search,
        display=display,
        page=page,
        sort=sort,
        response_type=response_type,
        extra_params=extra_params,
    )


@app.get("/tax/cases/detail")
def get_tax_case_detail(
    case_id: Optional[str] = Query(None, description="판례일련번호"),
    id: Optional[str] = Query(None, description="판례일련번호 호환 파라미터"),
    lm: Optional[str] = Query(None, description="판례명"),
    query: Optional[str] = Query(None, description="case_id를 모를 때 검색어로 먼저 검색"),
    response_type: str = Query("HTML", description="응답 형식: JSON, XML, HTML. 국세청 판례 본문은 HTML만 가능한 경우가 있습니다.")
):
    selected = None
    selected_id = normalize_text(case_id or id)

    if not selected_id and query:
        search_result = call_law_search_target(
            target=TAX_LAW_TARGETS["case"],
            query=query,
            search=1,
            display=5,
            page=1,
            sort="ddes",
            response_type="JSON",
            extra_params={"datSrcNm": "국세법령정보시스템"},
        )
        selected = find_first_generic_item(search_result.get("normalized"), query)
        if selected:
            selected_id = normalize_text(selected.get("id"))

    if not selected_id and not lm:
        raise HTTPException(status_code=400, detail="case_id/id, lm 또는 query 중 하나가 필요합니다.")

    return {
        "selected_item": selected,
        "detail": call_law_service_target(
            target=TAX_LAW_TARGETS["case"],
            item_id=selected_id,
            lm=lm,
            response_type=response_type,
        ),
        "note": "국세청 판례 본문 조회는 API 정책상 HTML만 가능한 경우가 있으므로 JSON 조회 실패 시 response_type=HTML로 재시도하세요."
    }


@app.get("/tax/appeals/search")
def search_tax_appeals(
    query: str = Query("", description="검색어. 예: 명의신탁, 가공세금계산서, 실질과세"),
    search: int = Query(1, ge=1, le=2, description="검색범위. 1=재결례명, 2=본문검색"),
    display: int = Query(10, ge=1, le=100, description="검색 결과 수"),
    page: int = Query(1, ge=1, description="페이지 번호"),
    cls: Optional[str] = Query(None, description="재결례유형 또는 재결구분코드"),
    date: Optional[str] = Query(None, description="의결일자 YYYYMMDD"),
    dpaYd: Optional[str] = Query(None, description="처분일자 범위. 예: 20240101~20241231"),
    rslYd: Optional[str] = Query(None, description="의결일자 범위. 예: 20240101~20241231"),
    sort: str = Query("ddes", description="정렬옵션. ddes=의결일자 내림차순"),
    fields: Optional[str] = Query(None, description="응답항목 옵션"),
    response_type: str = Query("JSON", description="응답 형식: JSON, XML, HTML")
):
    extra_params = {
        "cls": cls,
        "date": date,
        "dpaYd": dpaYd,
        "rslYd": rslYd,
        "fields": fields,
    }

    return call_law_search_target(
        target=TAX_LAW_TARGETS["tax_appeal"],
        query=query,
        search=search,
        display=display,
        page=page,
        sort=sort,
        response_type=response_type,
        extra_params=extra_params,
    )


@app.get("/tax/appeals/detail")
def get_tax_appeal_detail(
    appeal_id: Optional[str] = Query(None, description="특별행정심판재결례일련번호"),
    id: Optional[str] = Query(None, description="특별행정심판재결례일련번호 호환 파라미터"),
    lm: Optional[str] = Query(None, description="특별행정심판재결례명"),
    query: Optional[str] = Query(None, description="appeal_id를 모를 때 검색어로 먼저 검색"),
    fields: Optional[str] = Query(None, description="응답항목 옵션"),
    response_type: str = Query("JSON", description="응답 형식: JSON, XML, HTML")
):
    selected = None
    selected_id = normalize_text(appeal_id or id)

    if not selected_id and query:
        search_result = call_law_search_target(
            target=TAX_LAW_TARGETS["tax_appeal"],
            query=query,
            search=1,
            display=5,
            page=1,
            sort="ddes",
            response_type="JSON",
        )
        selected = find_first_generic_item(search_result.get("normalized"), query)
        if selected:
            selected_id = normalize_text(selected.get("id"))

    if not selected_id and not lm:
        raise HTTPException(status_code=400, detail="appeal_id/id, lm 또는 query 중 하나가 필요합니다.")

    return {
        "selected_item": selected,
        "detail": call_law_service_target(
            target=TAX_LAW_TARGETS["tax_appeal"],
            item_id=selected_id,
            lm=lm,
            response_type=response_type,
            extra_params={"fields": fields} if fields else None,
        ),
    }


@app.get("/tax/nts-interpretations/search")
def search_nts_interpretations(
    query: str = Query("", description="검색어. 예: 부당행위계산, 업무무관, 가업승계"),
    search: int = Query(1, ge=1, le=2, description="검색범위. 1=법령해석명, 2=본문검색"),
    display: int = Query(10, ge=1, le=100, description="검색 결과 수"),
    page: int = Query(1, ge=1, description="페이지 번호"),
    inq: Optional[int] = Query(None, description="질의기관코드"),
    rpl: Optional[int] = Query(None, description="해석기관코드"),
    itmno: Optional[int] = Query(None, description="안건번호. 입력 시 query는 무시될 수 있음"),
    explYd: Optional[str] = Query(None, description="해석일자 범위. 예: 20240101~20241231"),
    sort: str = Query("ddes", description="정렬옵션. ddes=해석일자 내림차순"),
    fields: Optional[str] = Query(None, description="응답항목 옵션"),
    response_type: str = Query("JSON", description="응답 형식: JSON, XML, HTML")
):
    extra_params = {
        "inq": inq,
        "rpl": rpl,
        "itmno": itmno,
        "explYd": explYd,
        "fields": fields,
    }

    return {
        **call_law_search_target(
            target=TAX_LAW_TARGETS["nts_interpretation"],
            query=query,
            search=search,
            display=display,
            page=page,
            sort=sort,
            response_type=response_type,
            extra_params=extra_params,
        ),
        "note": "국세청 법령해석은 국가법령정보 API 가이드상 목록 조회 중심으로 제공됩니다. 본문은 결과의 상세링크 또는 국세법령정보시스템 원문 확인이 필요할 수 있습니다."
    }


@app.get("/tax/admin-rules/search")
def search_tax_admin_rules(
    query: str = Query("", description="검색어. 예: 국세청, 법인세, 사무처리규정"),
    search: int = Query(1, ge=1, le=2, description="검색범위. 1=행정규칙명, 2=본문검색"),
    display: int = Query(10, ge=1, le=100, description="검색 결과 수"),
    page: int = Query(1, ge=1, description="페이지 번호"),
    nw: int = Query(1, description="1=현행, 2=연혁"),
    org: Optional[str] = Query(None, description="소관부처 코드. 국세청/관세청 등 코드 확인 후 입력"),
    knd: Optional[str] = Query(None, description="1=훈령, 2=예규, 3=고시, 4=공고, 5=지침, 6=기타"),
    date: Optional[str] = Query(None, description="발령일자 YYYYMMDD"),
    prmlYd: Optional[str] = Query(None, description="발령일자 범위. 예: 20240101~20241231"),
    nb: Optional[str] = Query(None, description="발령번호"),
    sort: str = Query("ddes", description="정렬옵션. ddes=발령일자 내림차순"),
    response_type: str = Query("JSON", description="응답 형식: JSON, XML, HTML")
):
    extra_params = {
        "nw": nw,
        "org": org,
        "knd": knd,
        "date": date,
        "prmlYd": prmlYd,
        "nb": nb,
    }

    return call_law_search_target(
        target=TAX_LAW_TARGETS["admin_rule"],
        query=query,
        search=search,
        display=display,
        page=page,
        sort=sort,
        response_type=response_type,
        extra_params=extra_params,
    )


@app.get("/tax/admin-rules/detail")
def get_tax_admin_rule_detail(
    rule_id: Optional[str] = Query(None, description="행정규칙 일련번호"),
    lid: Optional[str] = Query(None, description="행정규칙 ID"),
    lm: Optional[str] = Query(None, description="행정규칙명"),
    query: Optional[str] = Query(None, description="rule_id/lid를 모를 때 검색어로 먼저 검색"),
    response_type: str = Query("JSON", description="응답 형식: JSON, XML, HTML")
):
    selected = None
    selected_id = normalize_text(rule_id)

    if not selected_id and not lid and query:
        search_result = call_law_search_target(
            target=TAX_LAW_TARGETS["admin_rule"],
            query=query,
            search=1,
            display=5,
            page=1,
            sort="ddes",
            response_type="JSON",
            extra_params={"nw": 1},
        )
        selected = find_first_generic_item(search_result.get("normalized"), query)
        if selected:
            selected_id = normalize_text(selected.get("id"))

    extra_params = {}
    if lid:
        extra_params["LID"] = lid

    if not selected_id and not lm and not extra_params:
        raise HTTPException(status_code=400, detail="rule_id, lid, lm 또는 query 중 하나가 필요합니다.")

    return {
        "selected_item": selected,
        "detail": call_law_service_target(
            target=TAX_LAW_TARGETS["admin_rule"],
            item_id=selected_id,
            lm=lm,
            response_type=response_type,
            extra_params=extra_params or None,
        ),
    }


@app.get("/tax/attachments/search")
def search_tax_attachments(
    query: str = Query("*", description="검색어. 예: 법인세법, 세액공제, 별지"),
    search: int = Query(1, ge=1, le=3, description="1=별표서식명, 2=해당법령검색, 3=별표본문검색"),
    display: int = Query(10, ge=1, le=100, description="검색 결과 수"),
    page: int = Query(1, ge=1, description="페이지 번호"),
    org: Optional[str] = Query(None, description="소관부처 코드"),
    mulOrg: Optional[str] = Query(None, description="소관부처 복수검색 조건 OR/AND"),
    knd: Optional[str] = Query(None, description="1=별표, 2=서식, 3=별지, 4=별도, 5=부록"),
    sort: str = Query("lasc", description="정렬옵션"),
    response_type: str = Query("JSON", description="응답 형식: JSON, XML, HTML")
):
    extra_params = {
        "org": org,
        "mulOrg": mulOrg,
        "knd": knd,
    }

    return call_law_search_target(
        target=TAX_LAW_TARGETS["law_attachment"],
        query=query,
        search=search,
        display=display,
        page=page,
        sort=sort,
        response_type=response_type,
        extra_params=extra_params,
    )


# =========================================================
# GENERAL LEGAL INTERPRETATION / CONSTITUTIONAL CASE endpoints
# =========================================================

@app.get("/law/interpretations/search")
def search_legal_interpretations(
    query: str = Query("", description="검색어. 예: 과세, 부담금, 인허가"),
    search: int = Query(1, ge=1, le=2, description="검색범위. 1=법령해석례명, 2=본문검색"),
    display: int = Query(10, ge=1, le=100, description="검색 결과 수"),
    page: int = Query(1, ge=1, description="페이지 번호"),
    inq: Optional[int] = Query(None, description="질의기관코드"),
    rpl: Optional[int] = Query(None, description="회신기관코드"),
    itmno: Optional[int] = Query(None, description="안건번호"),
    regYd: Optional[str] = Query(None, description="등록일자 범위. 예: 20240101~20241231"),
    explYd: Optional[str] = Query(None, description="해석일자 범위. 예: 20240101~20241231"),
    sort: str = Query("ddes", description="정렬옵션. ddes=해석일자 내림차순"),
    response_type: str = Query("JSON", description="응답 형식: JSON, XML, HTML")
):
    extra_params = {
        "inq": inq,
        "rpl": rpl,
        "itmno": itmno,
        "regYd": regYd,
        "explYd": explYd,
    }

    return call_law_search_target(
        target=TAX_LAW_TARGETS["legal_interpretation"],
        query=query,
        search=search,
        display=display,
        page=page,
        sort=sort,
        response_type=response_type,
        extra_params=extra_params,
    )


@app.get("/law/interpretations/detail")
def get_legal_interpretation_detail(
    interpretation_id: Optional[str] = Query(None, description="법령해석례일련번호"),
    id: Optional[str] = Query(None, description="법령해석례일련번호 호환 파라미터"),
    lm: Optional[str] = Query(None, description="법령해석례명"),
    query: Optional[str] = Query(None, description="ID를 모를 때 검색어로 먼저 검색"),
    response_type: str = Query("JSON", description="응답 형식: JSON, XML, HTML"),
    target: Optional[str] = Query(None, description="필요 시 target 직접 지정. 기본값은 expc")
):
    selected = None
    selected_id = normalize_text(interpretation_id or id)
    target_value = target or TAX_LAW_TARGETS["legal_interpretation"]

    if not selected_id and query:
        search_result = call_law_search_target(
            target=target_value,
            query=query,
            search=1,
            display=5,
            page=1,
            sort="ddes",
            response_type="JSON",
        )
        selected = find_first_generic_item(search_result.get("normalized"), query)
        if selected:
            selected_id = normalize_text(selected.get("id"))

    if not selected_id and not lm:
        raise HTTPException(status_code=400, detail="interpretation_id/id, lm 또는 query 중 하나가 필요합니다.")

    return {
        "selected_item": selected,
        "detail": call_law_service_target(
            target=target_value,
            item_id=selected_id,
            lm=lm,
            response_type=response_type,
        ),
    }


@app.get("/law/constitutional-cases/search")
def search_constitutional_cases(
    query: str = Query("", description="검색어. 예: 조세평등, 소급과세, 재산권"),
    search: int = Query(1, ge=1, le=2, description="검색범위. 1=헌재결정례명, 2=본문검색"),
    display: int = Query(10, ge=1, le=100, description="검색 결과 수"),
    page: int = Query(1, ge=1, description="페이지 번호"),
    date: Optional[str] = Query(None, description="종국일자 YYYYMMDD"),
    edYd: Optional[str] = Query(None, description="종국일자 범위. 예: 20240101~20241231"),
    nb: Optional[str] = Query(None, description="사건번호"),
    sort: str = Query("ddes", description="정렬옵션. ddes=선고/종국일자 내림차순"),
    response_type: str = Query("JSON", description="응답 형식: JSON, XML, HTML")
):
    extra_params = {
        "date": date,
        "edYd": edYd,
        "nb": nb,
    }

    return call_law_search_target(
        target=TAX_LAW_TARGETS["constitutional_case"],
        query=query,
        search=search,
        display=display,
        page=page,
        sort=sort,
        response_type=response_type,
        extra_params=extra_params,
    )


@app.get("/law/constitutional-cases/detail")
def get_constitutional_case_detail(
    case_id: Optional[str] = Query(None, description="헌재결정례일련번호"),
    id: Optional[str] = Query(None, description="헌재결정례일련번호 호환 파라미터"),
    lm: Optional[str] = Query(None, description="헌재결정례명"),
    query: Optional[str] = Query(None, description="ID를 모를 때 검색어로 먼저 검색"),
    response_type: str = Query("JSON", description="응답 형식: JSON, XML, HTML"),
    target: Optional[str] = Query(None, description="필요 시 target 직접 지정. 기본값은 detc")
):
    selected = None
    selected_id = normalize_text(case_id or id)
    target_value = target or TAX_LAW_TARGETS["constitutional_case"]

    if not selected_id and query:
        search_result = call_law_search_target(
            target=target_value,
            query=query,
            search=1,
            display=5,
            page=1,
            sort="ddes",
            response_type="JSON",
        )
        selected = find_first_generic_item(search_result.get("normalized"), query)
        if selected:
            selected_id = normalize_text(selected.get("id"))

    if not selected_id and not lm:
        raise HTTPException(status_code=400, detail="case_id/id, lm 또는 query 중 하나가 필요합니다.")

    return {
        "selected_item": selected,
        "detail": call_law_service_target(
            target=target_value,
            item_id=selected_id,
            lm=lm,
            response_type=response_type,
        ),
    }


# =========================================================
# LAW TERM / RELATED LAW endpoints
# =========================================================

@app.get("/law/terms/search")
def search_law_terms(
    query: str = Query(..., description="법령용어 검색어. 예: 특수관계인, 거주자, 실질귀속"),
    display: int = Query(10, ge=1, le=100, description="검색 결과 수"),
    page: int = Query(1, ge=1, description="페이지 번호"),
    sort: str = Query("lasc", description="정렬옵션. lasc/ldes/rasc/rdes"),
    response_type: str = Query("JSON", description="응답 형식: JSON, XML, HTML"),
    target: Optional[str] = Query(None, description="필요 시 target 직접 지정. 기본값은 lstrm")
):
    return call_law_search_target(
        target=target or TAX_LAW_TARGETS["law_term"],
        query=query,
        search=None,
        display=display,
        page=page,
        sort=sort,
        response_type=response_type,
    )


@app.get("/law/terms/detail")
def get_law_term_detail(
    term_id: Optional[str] = Query(None, description="법령용어 ID"),
    id: Optional[str] = Query(None, description="법령용어 ID 호환 파라미터"),
    query: Optional[str] = Query(None, description="ID를 모를 때 용어명으로 먼저 검색"),
    response_type: str = Query("JSON", description="응답 형식: JSON, XML, HTML"),
    target: Optional[str] = Query(None, description="필요 시 target 직접 지정. 기본값은 lstrm")
):
    selected = None
    selected_id = normalize_text(term_id or id)
    target_value = target or TAX_LAW_TARGETS["law_term"]

    if not selected_id and query:
        search_result = call_law_search_target(
            target=target_value,
            query=query,
            search=None,
            display=5,
            page=1,
            sort="lasc",
            response_type="JSON",
        )
        selected = find_first_generic_item(search_result.get("normalized"), query)
        if selected:
            selected_id = normalize_text(selected.get("id"))

    if not selected_id:
        raise HTTPException(status_code=400, detail="term_id/id 또는 query 중 하나가 필요합니다.")

    return {
        "selected_item": selected,
        "detail": call_law_service_target(
            target=target_value,
            item_id=selected_id,
            response_type=response_type,
        ),
    }


@app.get("/tax/terms/search")
def search_tax_terms(
    query: str = Query(..., description="조세 관련 법령용어 검색어. 예: 특수관계인, 거주자, 실질귀속"),
    display: int = Query(10, ge=1, le=100, description="검색 결과 수"),
    page: int = Query(1, ge=1, description="페이지 번호"),
    sort: str = Query("lasc", description="정렬옵션. lasc/ldes/rasc/rdes"),
    response_type: str = Query("JSON", description="응답 형식: JSON, XML, HTML")
):
    return call_law_search_target(
        target=TAX_LAW_TARGETS["law_term"],
        query=query,
        search=None,
        display=display,
        page=page,
        sort=sort,
        response_type=response_type,
    )


@app.get("/tax/terms/detail")
def get_tax_term_detail(
    term_id: Optional[str] = Query(None, description="법령용어 ID"),
    id: Optional[str] = Query(None, description="법령용어 ID 호환 파라미터"),
    query: Optional[str] = Query(None, description="ID를 모를 때 용어명으로 먼저 검색"),
    response_type: str = Query("JSON", description="응답 형식: JSON, XML, HTML")
):
    selected = None
    selected_id = normalize_text(term_id or id)

    if not selected_id and query:
        search_result = call_law_search_target(
            target=TAX_LAW_TARGETS["law_term"],
            query=query,
            search=None,
            display=5,
            page=1,
            sort="lasc",
            response_type="JSON",
        )
        selected = find_first_generic_item(search_result.get("normalized"), query)
        if selected:
            selected_id = normalize_text(selected.get("id"))

    if not selected_id:
        raise HTTPException(status_code=400, detail="term_id/id 또는 query 중 하나가 필요합니다.")

    return {
        "selected_item": selected,
        "detail": call_law_service_target(
            target=TAX_LAW_TARGETS["law_term"],
            item_id=selected_id,
            response_type=response_type,
        ),
    }


@app.get("/law/related-laws/search")
def search_related_laws(
    law_name: Optional[str] = Query(None, description="법령명. 예: 법인세법"),
    law_id: Optional[str] = Query(None, description="법령ID"),
    mst: Optional[str] = Query(None, description="법령 마스터 번호"),
    query: Optional[str] = Query(None, description="검색어. law_name 대신 사용 가능"),
    display: int = Query(10, ge=1, le=100, description="검색 결과 수"),
    page: int = Query(1, ge=1, description="페이지 번호"),
    response_type: str = Query("JSON", description="응답 형식: JSON, XML, HTML"),
    target: Optional[str] = Query(None, description="필요 시 target 직접 지정. 기본값은 relatedLs")
):
    """
    법령 간 관련법령 조회.
    법령정보 지식베이스의 관련법령 API target명은 운영 중 응답에 맞춰 TAX_LAW_TARGETS['related_law']에서 조정 가능합니다.
    """
    resolved_name = resolve_tax_law_name(law_name) if law_name else (query or "")

    extra_params = {}
    if law_id:
        extra_params["ID"] = law_id
    if mst:
        extra_params["MST"] = mst
    if resolved_name:
        extra_params["query"] = resolved_name

    return call_law_search_target(
        target=target or TAX_LAW_TARGETS["related_law"],
        query=resolved_name,
        search=None,
        display=display,
        page=page,
        sort=None,
        response_type=response_type,
        extra_params=extra_params,
    )


@app.get("/tax/related-laws/search")
def search_tax_related_laws(
    law_name: str = Query(..., description="세법명 또는 약칭. 예: 법인세법, 조특법, 상증세법"),
    law_id: Optional[str] = Query(None, description="법령ID"),
    mst: Optional[str] = Query(None, description="법령 마스터 번호"),
    display: int = Query(10, ge=1, le=100, description="검색 결과 수"),
    page: int = Query(1, ge=1, description="페이지 번호"),
    response_type: str = Query("JSON", description="응답 형식: JSON, XML, HTML")
):
    resolved_name = resolve_tax_law_name(law_name)
    extra_params = {}
    if law_id:
        extra_params["ID"] = law_id
    if mst:
        extra_params["MST"] = mst
    if resolved_name:
        extra_params["query"] = resolved_name

    return call_law_search_target(
        target=TAX_LAW_TARGETS["related_law"],
        query=resolved_name,
        search=None,
        display=display,
        page=page,
        sort=None,
        response_type=response_type,
        extra_params=extra_params,
    )



# =========================================================
# DART helpers
# =========================================================

def is_listed_company(company):
    return bool(normalize_stock_code(company.get("stock_code")))


def add_company_metadata(company):
    stock_code = normalize_stock_code(company.get("stock_code"))
    is_listed = bool(stock_code)

    enriched = dict(company)
    enriched["stock_code"] = stock_code
    enriched["is_listed"] = is_listed
    enriched["company_type"] = "listed_company" if is_listed else "non_listed_disclosure_company"

    return enriched


@lru_cache(maxsize=1)
def load_corp_codes():
    if not DART_API_KEY:
        raise HTTPException(
            status_code=500,
            detail="DART_API_KEY가 설정되어 있지 않습니다. Render 환경변수를 확인하세요."
        )

    url = "https://opendart.fss.or.kr/api/corpCode.xml"
    params = {"crtfc_key": DART_API_KEY}

    try:
        res = requests.get(url, params=params, timeout=30)
    except requests.RequestException as e:
        raise HTTPException(
            status_code=500,
            detail=f"DART corpCode.xml 요청 실패: {str(e)}"
        )

    if res.status_code != 200:
        raise HTTPException(
            status_code=500,
            detail=f"DART API HTTP 오류: {res.status_code}, 응답: {res.text[:500]}"
        )

    if not res.content.startswith(b"PK"):
        raise HTTPException(
            status_code=500,
            detail=(
                "DART corpCode.xml 응답이 ZIP 파일이 아닙니다. "
                "API 키 오류 또는 DART 오류 응답일 수 있습니다. "
                f"응답 앞부분: {res.text[:500]}"
            )
        )

    try:
        z = zipfile.ZipFile(io.BytesIO(res.content))
        xml_file = z.open(z.namelist()[0])

        tree = ET.parse(xml_file)
        root_xml = tree.getroot()

        companies = []
        for item in root_xml.findall("list"):
            stock_code = normalize_stock_code(item.findtext("stock_code"))

            company = {
                "corp_code": item.findtext("corp_code"),
                "corp_name": item.findtext("corp_name"),
                "stock_code": stock_code,
                "is_listed": bool(stock_code),
                "company_type": "listed_company" if stock_code else "non_listed_disclosure_company",
                "modify_date": item.findtext("modify_date"),
            }

            companies.append(company)

        return companies

    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"corpCode.xml 파싱 실패: {str(e)}"
        )


def find_best_company(company_name):
    companies = load_corp_codes()
    query = company_name.strip()

    stock_code_match = [
        c for c in companies
        if normalize_stock_code(c.get("stock_code")) == query
    ]
    if stock_code_match:
        return add_company_metadata(stock_code_match[0])

    exact_listed = [
        c for c in companies
        if c.get("corp_name") == query and is_listed_company(c)
    ]
    if exact_listed:
        return add_company_metadata(exact_listed[0])

    exact = [
        c for c in companies
        if c.get("corp_name") == query
    ]
    if exact:
        return add_company_metadata(exact[0])

    partial_listed = [
        c for c in companies
        if query in (c.get("corp_name") or "") and is_listed_company(c)
    ]
    if partial_listed:
        return add_company_metadata(partial_listed[0])

    partial = [
        c for c in companies
        if query in (c.get("corp_name") or "")
    ]
    if partial:
        return add_company_metadata(partial[0])

    return None


def sort_company_results(results, query):
    query_clean = query.strip()

    sorted_results = sorted(
        results,
        key=lambda c: (
            not (normalize_stock_code(c.get("stock_code")) == query_clean),
            not (c.get("corp_name") == query_clean and is_listed_company(c)),
            not (c.get("corp_name") == query_clean),
            not is_listed_company(c),
            c.get("corp_name") or ""
        )
    )

    return [add_company_metadata(c) for c in sorted_results]


# =========================================================
# DART endpoints
# =========================================================

@app.get("/dart/search-company")
def search_company(
    query: str = Query(
        ...,
        description="회사명 또는 종목코드. 예: 삼성전자, 삼성전자판매, 005930"
    )
):
    companies = load_corp_codes()
    query_clean = query.strip()

    results = []
    for c in companies:
        corp_name = c.get("corp_name") or ""
        stock_code = normalize_stock_code(c.get("stock_code"))

        if query_clean in corp_name or query_clean == stock_code:
            results.append(c)

    sorted_results = sort_company_results(results, query_clean)
    best_company = find_best_company(query_clean)

    return {
        "query": query,
        "count": len(sorted_results),
        "best_company": best_company,
        "results": sorted_results[:20],
        "note": (
            "Search covers DART-registered companies. "
            "If multiple companies match, listed companies and exact matches are prioritized."
        )
    }


@app.get("/dart/disclosures")
def get_disclosures(
    company_name: str = Query(
        ...,
        description="회사명 또는 종목코드. 예: 삼성전자, 삼성전자판매, 005930"
    ),
    start_date: str = Query(..., description="조회 시작일 YYYYMMDD"),
    end_date: str = Query(..., description="조회 종료일 YYYYMMDD"),
    page_count: int = Query(30, description="조회 건수")
):
    company = find_best_company(company_name)

    if not company:
        return {
            "error": "company_not_found",
            "message": f"{company_name}에 해당하는 회사를 찾지 못했습니다."
        }

    corp_code = company["corp_code"]

    url = "https://opendart.fss.or.kr/api/list.json"
    params = {
        "crtfc_key": DART_API_KEY,
        "corp_code": corp_code,
        "bgn_de": start_date,
        "end_de": end_date,
        "page_no": 1,
        "page_count": page_count,
    }

    try:
        res = requests.get(url, params=params, timeout=30)
        data = res.json()
    except requests.RequestException as e:
        raise HTTPException(
            status_code=500,
            detail=f"DART 공시조회 요청 실패: {str(e)}"
        )
    except ValueError:
        raise HTTPException(
            status_code=500,
            detail=f"DART 공시조회 응답이 JSON이 아닙니다. 응답 앞부분: {res.text[:500]}"
        )

    disclosures = []
    for item in data.get("list", []):
        receipt_no = item.get("rcept_no")
        disclosures.append({
            "corp_name": item.get("corp_name"),
            "stock_code": normalize_stock_code(item.get("stock_code")),
            "report_name": item.get("report_nm"),
            "receipt_no": receipt_no,
            "receipt_date": item.get("rcept_dt"),
            "submitter": item.get("flr_nm"),
            "dart_url": f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={receipt_no}"
        })

    return {
        "company_name": company_name,
        "matched_company": company,
        "start_date": start_date,
        "end_date": end_date,
        "status": data.get("status"),
        "message": data.get("message"),
        "disclosures": disclosures,
        "note": (
            "Disclosure search can cover both listed and non-listed companies "
            "if the company is registered in DART and has disclosure records."
        )
    }


@app.get("/dart/financials")
def get_financials(
    company_name: str = Query(
        ...,
        description="회사명 또는 종목코드. 예: 삼성전자, 삼성전자판매, 005930"
    ),
    year: str = Query(..., description="사업연도. 예: 2025"),
    report_code: str = Query(
        ...,
        description="보고서 코드: 11011 사업보고서, 11012 반기, 11013 1분기, 11014 3분기"
    )
):
    company = find_best_company(company_name)

    if not company:
        return {
            "error": "company_not_found",
            "message": f"{company_name}에 해당하는 회사를 찾지 못했습니다."
        }

    corp_code = company["corp_code"]

    url = "https://opendart.fss.or.kr/api/fnlttSinglAcnt.json"
    params = {
        "crtfc_key": DART_API_KEY,
        "corp_code": corp_code,
        "bsns_year": year,
        "reprt_code": report_code,
    }

    try:
        res = requests.get(url, params=params, timeout=30)
        data = res.json()
    except requests.RequestException as e:
        raise HTTPException(
            status_code=500,
            detail=f"DART 재무제표 요청 실패: {str(e)}"
        )
    except ValueError:
        raise HTTPException(
            status_code=500,
            detail=f"DART 재무제표 응답이 JSON이 아닙니다. 응답 앞부분: {res.text[:500]}"
        )

    accounts = []
    for item in data.get("list", []):
        accounts.append({
            "fs_div": item.get("fs_div"),
            "fs_nm": item.get("fs_nm"),
            "sj_div": item.get("sj_div"),
            "sj_nm": item.get("sj_nm"),
            "account_nm": item.get("account_nm"),
            "thstrm_nm": item.get("thstrm_nm"),
            "thstrm_amount": item.get("thstrm_amount"),
            "frmtrm_nm": item.get("frmtrm_nm"),
            "frmtrm_amount": item.get("frmtrm_amount"),
            "bfefrmtrm_nm": item.get("bfefrmtrm_nm"),
            "bfefrmtrm_amount": item.get("bfefrmtrm_amount"),
        })

    return {
        "company_name": company_name,
        "matched_company": company,
        "year": year,
        "report_code": report_code,
        "status": data.get("status"),
        "message": data.get("message"),
        "accounts": accounts,
        "note": (
            "Financial statement API results may be limited for non-listed companies "
            "or companies not covered by the DART financial statement API."
        )
    }


# =========================================================
# KRX helpers
# =========================================================

def call_krx_api(api_url, params):
    """
    KRX Open API 공통 호출 함수.
    인증키는 Header의 AUTH_KEY로 전달합니다.
    """
    if not KRX_API_KEY:
        raise HTTPException(
            status_code=500,
            detail="KRX_API_KEY가 설정되어 있지 않습니다. Render 환경변수를 확인하세요."
        )

    if not api_url:
        raise HTTPException(
            status_code=500,
            detail="KRX API URL이 설정되어 있지 않습니다. Render 환경변수를 확인하세요."
        )

    headers = {
        KRX_AUTH_HEADER_NAME: KRX_API_KEY
    }

    clean_params = {
        k: v for k, v in params.items()
        if v is not None and str(v).strip() != ""
    }

    try:
        res = requests.get(api_url, params=clean_params, headers=headers, timeout=30)
        res.raise_for_status()
    except requests.RequestException as e:
        raise HTTPException(
            status_code=500,
            detail=f"KRX API 요청 실패: {str(e)}"
        )

    try:
        return res.json()
    except ValueError:
        raise HTTPException(
            status_code=500,
            detail=f"KRX API 응답이 JSON이 아닙니다. 응답 앞부분: {res.text[:500]}"
        )


def extract_krx_items(data):
    """
    KRX API 응답에서 목록성 데이터를 최대한 유연하게 추출합니다.
    """
    if isinstance(data, list):
        return data

    if not isinstance(data, dict):
        return []

    possible_keys = [
        "OutBlock_1",
        "OutBlock",
        "output",
        "items",
        "item",
        "list",
        "data",
        "result",
        "results",
    ]

    for key in possible_keys:
        value = data.get(key)

        if isinstance(value, list):
            return value

        if isinstance(value, dict):
            for nested_key in possible_keys:
                nested_value = value.get(nested_key)
                if isinstance(nested_value, list):
                    return nested_value

    response = data.get("response")
    if isinstance(response, dict):
        body = response.get("body")
        if isinstance(body, dict):
            items = body.get("items")
            if isinstance(items, dict):
                item = items.get("item")
                if isinstance(item, list):
                    return item
                if isinstance(item, dict):
                    return [item]

    return []


def normalize_krx_stock_item(item, market_hint=""):
    """
    KRX 종목정보 필드명을 표준화합니다.
    """
    stock_code = (
        item.get("ISU_SRT_CD")
        or item.get("ISU_CD")
        or item.get("isu_srt_cd")
        or item.get("isu_cd")
        or item.get("short_code")
        or item.get("stock_code")
        or item.get("srtn_cd")
        or item.get("SRTN_CD")
        or item.get("ISU_CD_NM")
        or ""
    )

    stock_name = (
        item.get("ISU_ABBRV")
        or item.get("ISU_NM")
        or item.get("isu_abbrv")
        or item.get("isu_nm")
        or item.get("stock_name")
        or item.get("itms_nm")
        or item.get("ITMS_NM")
        or item.get("name")
        or ""
    )

    market = (
        item.get("MKT_NM")
        or item.get("mkt_nm")
        or item.get("market")
        or market_hint
        or ""
    )

    return {
        "stock_code": normalize_text(stock_code),
        "stock_name": normalize_text(stock_name),
        "market": normalize_text(market),
        "raw": item
    }


def normalize_krx_daily_item(item, market_hint=""):
    """
    KRX 일별매매정보 필드명을 표준화합니다.
    """
    base_date = (
        item.get("BAS_DD")
        or item.get("bas_dd")
        or item.get("TRD_DD")
        or item.get("trd_dd")
        or item.get("date")
        or ""
    )

    stock_code = (
        item.get("ISU_SRT_CD")
        or item.get("ISU_CD")
        or item.get("isu_srt_cd")
        or item.get("isu_cd")
        or item.get("stock_code")
        or item.get("SRTN_CD")
        or item.get("srtn_cd")
        or ""
    )

    stock_name = (
        item.get("ISU_ABBRV")
        or item.get("ISU_NM")
        or item.get("isu_abbrv")
        or item.get("isu_nm")
        or item.get("stock_name")
        or item.get("ITMS_NM")
        or item.get("itms_nm")
        or ""
    )

    close_price = (
        item.get("TDD_CLSPRC")
        or item.get("CLSPRC")
        or item.get("close_price")
        or item.get("clpr")
        or ""
    )

    open_price = (
        item.get("TDD_OPNPRC")
        or item.get("OPNPRC")
        or item.get("open_price")
        or item.get("mkp")
        or ""
    )

    high_price = (
        item.get("TDD_HGPRC")
        or item.get("HGPRC")
        or item.get("high_price")
        or item.get("hipr")
        or ""
    )

    low_price = (
        item.get("TDD_LWPRC")
        or item.get("LWPRC")
        or item.get("low_price")
        or item.get("lopr")
        or ""
    )

    volume = (
        item.get("ACC_TRDVOL")
        or item.get("TRDVOL")
        or item.get("volume")
        or item.get("trqu")
        or ""
    )

    trading_value = (
        item.get("ACC_TRDVAL")
        or item.get("TRDVAL")
        or item.get("trading_value")
        or ""
    )

    market_cap = (
        item.get("MKTCAP")
        or item.get("market_cap")
        or item.get("mrkt_tot_amt")
        or ""
    )

    return {
        "base_date": normalize_text(base_date),
        "stock_code": normalize_text(stock_code),
        "stock_name": normalize_text(stock_name),
        "market": normalize_text(market_hint),
        "open_price": normalize_number(open_price),
        "high_price": normalize_number(high_price),
        "low_price": normalize_number(low_price),
        "close_price": normalize_number(close_price),
        "volume": normalize_number(volume),
        "trading_value": normalize_number(trading_value),
        "market_cap": normalize_number(market_cap),
        "raw": item
    }


def get_stock_info_api_urls_by_market(market):
    market_upper = market.upper()

    urls = []

    if market_upper in ["ALL", "KOSPI"]:
        urls.append(("KOSPI", KRX_KOSPI_STOCK_INFO_API_URL))

    if market_upper in ["ALL", "KOSDAQ"]:
        urls.append(("KOSDAQ", KRX_KOSDAQ_STOCK_INFO_API_URL))

    if market_upper in ["ALL", "KONEX"]:
        urls.append(("KONEX", KRX_KONEX_STOCK_INFO_API_URL))

    return urls


def get_daily_price_api_urls_by_market(market):
    market_upper = market.upper()

    urls = []

    if market_upper in ["AUTO", "ALL", "KOSPI"]:
        urls.append(("KOSPI", KRX_KOSPI_DAILY_PRICE_API_URL))

    if market_upper in ["AUTO", "ALL", "KOSDAQ"]:
        urls.append(("KOSDAQ", KRX_KOSDAQ_DAILY_PRICE_API_URL))

    if market_upper in ["AUTO", "ALL", "KONEX"]:
        urls.append(("KONEX", KRX_KONEX_DAILY_PRICE_API_URL))

    if market_upper in ["AUTO", "ALL", "ETF"]:
        urls.append(("ETF", KRX_ETF_DAILY_PRICE_API_URL))

    return urls


# =========================================================
# KRX endpoints
# =========================================================

@app.get("/krx/search-stock")
def krx_search_stock(
    query: str = Query(..., description="회사명 또는 종목코드. 예: 삼성전자, 005930"),
    market: str = Query(
        "ALL",
        description="시장구분: ALL, KOSPI, KOSDAQ, KONEX"
    ),
    base_date: str = Query(
        None,
        description="기준일 YYYYMMDD. 미입력 시 한국시간 기준 오늘 날짜 사용"
    )
):
    """
    KRX 종목기본정보를 회사명 또는 종목코드로 검색합니다.

    KRX 종목기본정보 API가 BAS_DD 기준일을 요구할 수 있으므로,
    기본적으로 기준일 파라미터를 함께 보냅니다.
    """
    query_clean = query.strip()
    base_date_value = base_date or yyyymmdd_today_kst()

    urls = get_stock_info_api_urls_by_market(market)

    if not urls:
        raise HTTPException(
            status_code=400,
            detail="market은 ALL, KOSPI, KOSDAQ, KONEX 중 하나여야 합니다."
        )

    all_results = []
    api_status = []

    for market_name, api_url in urls:
        if not api_url:
            api_status.append({
                "market": market_name,
                "status": "skipped",
                "reason": "API URL is not configured"
            })
            continue

        params = {
            KRX_PARAM_BASE_DATE: base_date_value
        }

        data = call_krx_api(api_url, params=params)
        items = extract_krx_items(data)

        api_status.append({
            "market": market_name,
            "status": "ok",
            "base_date": base_date_value,
            "item_count": len(items)
        })

        for item in items:
            normalized = normalize_krx_stock_item(item, market_hint=market_name)
            stock_code = normalized["stock_code"]
            stock_name = normalized["stock_name"]

            if query_clean == stock_code or query_clean in stock_name:
                all_results.append(normalized)

    all_results = sorted(
        all_results,
        key=lambda x: (
            not (x["stock_code"] == query_clean),
            not (x["stock_name"] == query_clean),
            x["market"],
            x["stock_name"]
        )
    )

    best_stock = all_results[0] if all_results else None

    return {
        "query": query,
        "market": market,
        "base_date": base_date_value,
        "count": len(all_results),
        "best_stock": best_stock,
        "results": all_results[:20],
        "api_status": api_status,
        "note": (
            "KRX stock search uses BAS_DD-style base date parameter. "
            "If no results are returned, check approved API URLs, AUTH_KEY, base_date, and response field mapping."
        )
    }


@app.get("/krx/daily-price")
def krx_daily_price(
    stock_code: str = Query(..., description="종목코드. 예: 005930"),
    start_date: str = Query(..., description="조회 시작일 YYYYMMDD"),
    end_date: str = Query(..., description="조회 종료일 YYYYMMDD"),
    market: str = Query(
        "AUTO",
        description="시장구분: AUTO, ALL, KOSPI, KOSDAQ, KONEX, ETF"
    )
):
    """
    KRX 일별매매정보를 조회합니다.

    KRX 일별매매정보 API가 기간조회가 아니라 BAS_DD 기준일 조회 방식일 수 있으므로,
    start_date~end_date 기간의 각 날짜별로 API를 반복 호출합니다.

    기본 market=AUTO는 KOSPI, KOSDAQ, KONEX, ETF 순서로 조회하여,
    해당 종목코드가 포함된 시장의 데이터를 우선 반환합니다.
    """
    market_upper = market.upper()
    urls = get_daily_price_api_urls_by_market(market_upper)

    if not urls:
        raise HTTPException(
            status_code=400,
            detail="market은 AUTO, ALL, KOSPI, KOSDAQ, KONEX, ETF 중 하나여야 합니다."
        )

    target_dates = date_range_yyyymmdd(start_date, end_date)

    all_results = []
    api_status = []

    for market_name, api_url in urls:
        if not api_url:
            api_status.append({
                "market": market_name,
                "status": "skipped",
                "reason": "API URL is not configured"
            })
            continue

        market_results = []

        for target_date in target_dates:
            params = {
                KRX_PARAM_BASE_DATE: target_date
            }

            # 기본값은 false입니다.
            # KRX API가 종목코드 파라미터를 요구하는 경우에만 Render 환경변수
            # KRX_SEND_STOCK_CODE_PARAM=true로 바꿔 사용합니다.
            if KRX_SEND_STOCK_CODE_PARAM:
                params[KRX_PARAM_STOCK_CODE] = stock_code

            try:
                data = call_krx_api(api_url, params=params)
            except HTTPException as e:
                api_status.append({
                    "market": market_name,
                    "date": target_date,
                    "status": "error",
                    "detail": e.detail
                })
                continue

            items = extract_krx_items(data)

            matched_items = []
            for item in items:
                normalized = normalize_krx_daily_item(item, market_hint=market_name)
                item_stock_code = normalized.get("stock_code") or ""

                # 일부 API가 요청한 단일 종목 데이터만 반환하고 종목코드 필드를 생략할 수 있음
                if not item_stock_code and KRX_SEND_STOCK_CODE_PARAM:
                    normalized["stock_code"] = stock_code
                    item_stock_code = stock_code

                if item_stock_code == stock_code:
                    # 응답에 기준일이 없으면 요청 기준일로 보완
                    if not normalized.get("base_date"):
                        normalized["base_date"] = target_date

                    matched_items.append(normalized)

            api_status.append({
                "market": market_name,
                "date": target_date,
                "status": "ok",
                "item_count": len(items),
                "matched_count": len(matched_items)
            })

            market_results.extend(matched_items)

        all_results.extend(market_results)

        # AUTO 모드에서는 처음으로 결과가 나온 시장만 사용
        if market_upper == "AUTO" and market_results:
            break

    all_results = sorted(
        all_results,
        key=lambda x: x.get("base_date") or ""
    )

    return {
        "stock_code": stock_code,
        "start_date": start_date,
        "end_date": end_date,
        "market": market,
        "count": len(all_results),
        "prices": all_results,
        "api_status": api_status,
        "note": (
            "KRX daily trading data is requested by BAS_DD for each date and filtered by stock_code on the server. "
            "If results are empty, check whether the API URL returns all market rows for BAS_DD, "
            "or whether KRX_SEND_STOCK_CODE_PARAM should be set to true."
        )
    }


@app.get("/krx/raw")
def krx_raw(
    api_type: str = Query(
        ...,
        description=(
            "API 유형: KOSPI_STOCK_INFO, KOSDAQ_STOCK_INFO, KONEX_STOCK_INFO, "
            "KOSPI_DAILY, KOSDAQ_DAILY, KONEX_DAILY, ETF_DAILY"
        )
    ),
    base_date: str = Query(
        None,
        description="기준일 YYYYMMDD. 미입력 시 한국시간 기준 오늘 날짜 사용"
    )
):
    """
    KRX 응답 구조 확인용 원시 응답 엔드포인트입니다.
    GPT 스키마에는 넣지 않아도 됩니다.
    """
    base_date_value = base_date or yyyymmdd_today_kst()

    api_type_upper = api_type.upper()

    api_map = {
        "KOSPI_STOCK_INFO": KRX_KOSPI_STOCK_INFO_API_URL,
        "KOSDAQ_STOCK_INFO": KRX_KOSDAQ_STOCK_INFO_API_URL,
        "KONEX_STOCK_INFO": KRX_KONEX_STOCK_INFO_API_URL,
        "KOSPI_DAILY": KRX_KOSPI_DAILY_PRICE_API_URL,
        "KOSDAQ_DAILY": KRX_KOSDAQ_DAILY_PRICE_API_URL,
        "KONEX_DAILY": KRX_KONEX_DAILY_PRICE_API_URL,
        "ETF_DAILY": KRX_ETF_DAILY_PRICE_API_URL,
    }

    api_url = api_map.get(api_type_upper)

    if not api_url:
        raise HTTPException(
            status_code=400,
            detail=f"지원하지 않는 api_type입니다: {api_type}"
        )

    params = {
        KRX_PARAM_BASE_DATE: base_date_value
    }

    data = call_krx_api(api_url, params=params)
    items = extract_krx_items(data)

    return {
        "api_type": api_type_upper,
        "base_date": base_date_value,
        "item_count": len(items),
        "sample_items": items[:5],
        "raw": data
    }


# MCP shares the existing lookup implementation and server-side credentials.
from mcp_bridge import install_mcp

mcp_server = install_mcp(app)
