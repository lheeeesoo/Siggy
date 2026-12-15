"""한국투자증권 Open API에서 KODEX 200 일봉을 조회합니다."""
import os
import time
from datetime import datetime, timedelta

import requests

CODE = "069500"  # KODEX 200
BASE = {
    "demo": "https://openapivts.koreainvestment.com:29443",
    "real": "https://openapi.koreainvestment.com:9443",
}[os.environ.get("KIS_ENV", "demo")]
APP_KEY = os.environ["KIS_APP_KEY"]
APP_SECRET = os.environ["KIS_APP_SECRET"]
# 기본은 수정주가(분배금 반영, 지표 계산용). raw면 원주가(실제 체결 가격).
# 파일 이름을 'daily'와 다르게 해서 build_dataset.py가 지표용으로 잘못 집어 가지 않게 한다
RAW_PRICE = False

# API 필드명 → 우리 컬럼명. flng_cls_code는 배당락·권리락 표시라 배당 처리에 쓸 수 있어 남긴다.
COLS = {
    "stck_bsop_date": "date", "stck_oprc": "open", "stck_hgpr": "high",
    "stck_lwpr": "low", "stck_clpr": "close", "acml_vol": "volume",
    "acml_tr_pbmn": "value", "flng_cls_code": "flng_cls_code",
}


def fetch_page(token, start, end):
    """start–end(YYYYMMDD) 범위에서 end 쪽(최신)부터 최대 100개 일봉을 최신순으로 돌려준다."""
    r = requests.get(
        f"{BASE}/uapi/domestic-stock/v1/quotations/inquire-daily-itemchartprice",
        headers={
            "authorization": f"Bearer {token}", "appkey": APP_KEY, "appsecret": APP_SECRET,
            "tr_id": "FHKST03010100", "custtype": "P",
        },
        params={
            "FID_COND_MRKT_DIV_CODE": "J", "FID_INPUT_ISCD": CODE,
            "FID_INPUT_DATE_1": start, "FID_INPUT_DATE_2": end,
            "FID_PERIOD_DIV_CODE": "D", "FID_ORG_ADJ_PRC": "1" if RAW_PRICE else "0",  # 0 수정주가, 1 원주가
        },
        timeout=10,
    )
    r.raise_for_status()
    d = r.json()
    if d.get("rt_cd") != "0":
        raise RuntimeError(f"KIS 오류 {d.get('msg_cd')}: {d.get('msg1')}")
    time.sleep(1.0)  # 모의투자 서버 호출 한도(초당 약 1회). 넘으면 EGW00201
    return [row for row in d["output2"] if row.get("stck_bsop_date")]  # 빈 행 제거


def fetch_range(token, start, end):
    """start–end 전체 일봉을 모아 돌려준다. fetch_page는 한 번에 100개까지만 주므로 나눠 부른다."""
    rows, cur = [], end
    for _ in range(100):  # 100쪽 = 약 40년치. 그 안에 안 끝나면 응답이 이상한 것
        page = fetch_page(token, start, cur)
        if not page:
            return rows
        rows += page
        oldest = min(r["stck_bsop_date"] for r in page)
        if oldest <= start:
            return rows
        cur = (datetime.strptime(oldest, "%Y%m%d") - timedelta(days=1)).strftime("%Y%m%d")
    raise RuntimeError("100쪽을 받아도 시작일에 닿지 않음")
