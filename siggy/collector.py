"""0단계 데이터 수집기 (REQUIREMENTS.md §12 0단계, 2026-12-10).

첫 실행: 과거 이력 전체를 받는다. 그 뒤: 매일 장 마감 뒤(16:30 KST 이후) 최근 며칠을 다시 받아 이어 붙인다.
  KODEX 200(069500) 일봉: 한국투자증권 Open API (model/fetch_kis_daily.py의 fetch_range 재사용)
  VIX, VIX3M: yfinance (runs/20261208_합의필터/fetch.py와 같은 방식)
저장: 전략알림/data/kodex200.csv (한국 달력), us.csv (미국 달력), collect_log.csv
읽기: load_D() -> 전략 입력 D (o h l c v vix vix3m). 미국 값은 Q2 A안(한국 t일보다 앞선 값).

키: 환경 변수 KIS_APP_KEY, KIS_APP_SECRET만 읽는다. 기본은 모의투자 서버(KIS_ENV=demo). 키 값은 출력하지 않는다.
실행 (전략알림 폴더에서):
  python -X utf8 collector.py update   # 받기·이어 붙이기
  python -X utf8 collector.py check    # 팀이 쓰던 자료와 대조 (C5)
"""
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

HERE = Path(__file__).parent
MODEL = HERE.parent / "model"
DATA = HERE / "data"
KODEX, US, LOG = DATA / "kodex200.csv", DATA / "us.csv", DATA / "collect_log.csv"
KST = ZoneInfo("Asia/Seoul")
HIST_START = "20110101"  # 팀 KIS 파일과 같은 시작일 (200일선 준비 기간 포함)
US_START = "2012-01-01"  # 합의필터 fetch.py와 같음
OVERLAP_DAYS = 10        # 매일 이 만큼 거슬러 다시 받아 겹친 날로 이어 붙임을 검사
RAW_COLS = ["open", "high", "low", "close", "volume"]


class CollectError(RuntimeError):
    pass


# ---------- 날짜 ----------
def now_kst():
    return datetime.now(KST)


def last_complete_kr_day(now=None):
    """16:30 전이면 오늘 일봉은 아직 미완성이므로 어제까지만 받는다."""
    now = now or now_kst()
    d = now.date() if (now.hour, now.minute) >= (16, 30) else now.date() - timedelta(days=1)
    return pd.Timestamp(d)


# ---------- KIS (키 필요) ----------
def _kis():
    missing = [k for k in ("KIS_APP_KEY", "KIS_APP_SECRET") if not os.environ.get(k)]
    if missing:
        raise CollectError(f"환경 변수 {', '.join(missing)}가 없습니다. 키는 채팅에 적지 말고 터미널에서 직접 넣어 주세요.")
    sys.path.insert(0, str(MODEL))
    import fetch_kis_daily as kis  # 모듈이 import 때 환경 변수를 읽는다
    return kis


def _scrub(e, token=None):
    """예외 메시지 첫 줄에서 키·시크릿 값을 지운다 (요청 본문이 메시지에 섞여도 새지 않게)."""
    s = str(e)
    for v in (os.environ.get("KIS_APP_KEY"), os.environ.get("KIS_APP_SECRET"), token):
        if v:
            s = s.replace(v, "***")
    return (s.splitlines() or [""])[0][:200]


def _token(kis, *, credentials=None):
    """접근 토큰을 발급한다. 토큰은 호출자가 메모리에 보관한다."""
    import requests
    key, secret = credentials if credentials is not None else (kis.APP_KEY, kis.APP_SECRET)
    try:
        r = requests.post(f"{kis.BASE}/oauth2/tokenP", timeout=10,
                          json={"grant_type": "client_credentials", "appkey": key, "appsecret": secret})
    except requests.RequestException:
        raise CollectError("KIS 인증 서버에 연결할 수 없습니다.") from None
    if r.status_code != 200:
        raise CollectError(f"KIS 토큰 발급 실패 (HTTP {r.status_code})")
    try:
        token = r.json()["access_token"]
    except (ValueError, KeyError, TypeError):
        raise CollectError("KIS 인증 응답에 접근 토큰이 없습니다.") from None
    if not isinstance(token, str) or not token.strip():
        raise CollectError("KIS 인증 응답의 접근 토큰이 비어 있습니다.")
    return token


def fetch_kodex(start, end, *, token=None):
    """start–end(YYYYMMDD) 원주가 OHLCV + 수정 종가(adj_close). 날짜 인덱스."""
    kis = _kis()
    try:
        token = token or _token(kis)
        out = {}
        for raw in (True, False):
            kis.RAW_PRICE = raw  # fetch_page가 이 전역으로 원주가/수정주가를 고른다
            df = pd.DataFrame(kis.fetch_range(token, start, end))
            df = df[list(kis.COLS)].rename(columns=kis.COLS).drop_duplicates("date")
            df["date"] = pd.to_datetime(df["date"], format="%Y%m%d")
            out[raw] = df.set_index("date").sort_index()[RAW_COLS].apply(pd.to_numeric).astype(float)
    except CollectError:
        raise
    except Exception as e:
        raise CollectError(f"KIS 일봉 받기 실패: {type(e).__name__}: {_scrub(e, token)}") from None
    raw, adj = out[True], out[False]
    if not raw.index.equals(adj.index):
        raise CollectError("KIS 원주가와 수정주가의 거래일이 다릅니다")
    k = raw.assign(adj_close=adj["close"], adj_volume=adj["volume"])  # 팀 D.v는 수정주가 호출의 거래량
    bad = (k[["open", "high", "low", "close"]] <= 0).any(axis=1) | (k["high"] < k["low"])
    if bad.any():
        raise CollectError(f"가격 이상 {int(bad.sum())}일: {list(k.index[bad].date[:3])}")
    return k


def fetch_kodex_snapshot(now, *, token):
    """오늘 정규장의 현재가와 시가·고가·저가·누적 거래량을 읽는다."""
    import time

    import requests

    kis = _kis()
    params = {"FID_COND_MRKT_DIV_CODE": "J", "FID_INPUT_ISCD": kis.CODE}
    headers = {"authorization": f"Bearer {token}", "appkey": kis.APP_KEY,
               "appsecret": kis.APP_SECRET, "custtype": "P"}

    def get(endpoint, tr_id, query):
        response = requests.get(
            f"{kis.BASE}/uapi/domestic-stock/v1/quotations/{endpoint}",
            params=query, headers={**headers, "tr_id": tr_id}, timeout=10,
        )
        response.raise_for_status()
        payload = response.json()
        if payload["rt_cd"] != "0":
            raise CollectError("KIS에서 장중 시세를 받지 못했습니다.")
        return payload

    try:
        # 현재가 응답에는 영업일자가 없어 날짜가 있는 당일 분봉으로 교차 확인한다.
        bars = get("inquire-time-itemchartprice", "FHKST03010200", {
            **params, "FID_INPUT_HOUR_1": now.strftime("%H%M%S"),
            "FID_PW_DATA_INCU_YN": "N", "FID_ETC_CLS_CODE": "",
        })["output2"]
        if not any(bar["stck_bsop_date"] == now.strftime("%Y%m%d") and
                   "150500" <= bar["stck_cntg_hour"] <= now.strftime("%H%M%S") for bar in bars):
            raise CollectError("오늘 장의 최근 체결을 확인하지 못했습니다.")
        time.sleep(1.0)  # 모의투자 서버 초당 시세 조회 간격
        quote = get("inquire-price", "FHKST01010100", params)["output"]
        fields = ("stck_oprc", "stck_hgpr", "stck_lwpr", "stck_prpr", "acml_vol")
        row = {col: float(quote[field]) for col, field in zip(RAW_COLS, fields)}
    except (requests.RequestException, ValueError, KeyError, TypeError):
        raise CollectError("KIS 장중 현재가 조회에 실패했습니다.") from None
    if (not np.isfinite(list(row.values())).all() or row["volume"] <= 0 or
            not (0 < row["low"] <= min(row["open"], row["close"]) <=
                 max(row["open"], row["close"]) <= row["high"])):
        raise CollectError("KIS 장중 현재가 응답이 올바르지 않습니다.")
    return row


# ---------- 미국 (키 없음) ----------
def fetch_us(start, end_exclusive):
    import yfinance as yf
    cols = {}
    for t, name in (("^VIX", "vix"), ("^VIX3M", "vix3m")):
        d = yf.download(t, start=start, end=end_exclusive, progress=False, auto_adjust=False)
        if d is None or d.empty:
            raise CollectError(f"yfinance {t} 받기 실패 (빈 응답)")
        d.columns = [c[0] if isinstance(c, tuple) else c for c in d.columns]
        cols[name] = d["Close"].astype(float)
    us = pd.DataFrame(cols).dropna()  # 둘 다 있는 날만 (팀 RATIO = (VIX/VIX3M).dropna()와 같음)
    us.index = pd.DatetimeIndex(us.index).tz_localize(None).normalize()
    us.index.name = "date"
    return us


def complete_us(us, now=None):
    """미국 d일 장은 한국 d+1일 아침에 끝난다. 한국 오늘 날짜 이상인 행은 미완성일 수 있어 버린다."""
    today = pd.Timestamp((now or now_kst()).date())
    return us[us.index < today]


# ---------- 이어 붙이기 ----------
def merge_kodex(old, new):
    """겹친 날의 원주가가 같아야 이어 붙인다. 분배금으로 KIS 수정주가 기준이 바뀌었으면 옛 수정 종가를 같은 배율로 맞춘다."""
    if old is None or old.empty:
        return new.copy()
    ov = old.index.intersection(new.index)
    if len(ov) == 0:
        raise CollectError(f"겹치는 날이 없습니다 (저장 끝 {old.index.max().date()}, 새 자료 시작 {new.index.min().date()})")
    diff = (old.loc[ov, RAW_COLS] - new.loc[ov, RAW_COLS]).abs().to_numpy().max()
    if diff > 0:
        raise CollectError(f"겹친 {len(ov)}일의 원주가·거래량이 저장본과 다릅니다 (최대 차이 {diff})")
    old = old.copy()
    for col in ("adj_close", "adj_volume"):
        ratio = new.loc[ov, col] / old.loc[ov, col]
        if ratio.max() / ratio.min() - 1 > 1e-3:  # KIS 수정값은 정수라 반올림 잡음만 허용
            raise CollectError(f"겹친 날 {col} 배율이 일정하지 않습니다")
        k = float(ratio.median())
        if abs(k - 1) > 1e-4:
            old[col] *= k
    out = pd.concat([old[old.index < new.index.min()], new])
    assert out.index.is_unique and out.index.is_monotonic_increasing
    return out


def merge_us(old, new):
    """같은 날짜는 새 값으로 바꾼다(재실행해도 행이 늘지 않음). 바뀐 값 수를 돌려준다."""
    if old is None or old.empty:
        return new.copy(), 0
    ov = old.index.intersection(new.index)
    changed = int((~np.isclose(old.loc[ov].to_numpy(), new.loc[ov].to_numpy(), rtol=0, atol=1e-6)).any(axis=1).sum())
    out = pd.concat([old[~old.index.isin(new.index)], new]).sort_index()
    assert out.index.is_unique
    return out, changed


# ---------- 저장·읽기 ----------
def _read(p):
    return pd.read_csv(p, index_col="date", parse_dates=["date"]) if p.exists() else None


def _log(status, msg):
    DATA.mkdir(exist_ok=True)
    row = pd.DataFrame([{"run_kst": now_kst().strftime("%Y-%m-%d %H:%M"), "status": status, "msg": msg}])
    row.to_csv(LOG, mode="a", header=not LOG.exists(), index=False, encoding="utf-8")


def update(now=None, *, token=None):
    """받기·이어 붙이기. 한쪽이 실패해도 다른 쪽은 저장하고, 실패를 알린 뒤 False를 돌려준다."""
    now = now or now_kst()
    DATA.mkdir(exist_ok=True)
    ok, msgs = True, []
    end = last_complete_kr_day(now)

    try:
        old = _read(KODEX)
        start = HIST_START if old is None else (old.index.max() - timedelta(days=OVERLAP_DAYS)).strftime("%Y%m%d")
        if old is not None and old.index.max() >= end:
            msgs.append(f"KODEX 이미 최신 ({old.index.max().date()})")
        else:
            new = merge_kodex(old, fetch_kodex(start, end.strftime("%Y%m%d"), token=token))
            new.to_csv(KODEX)
            msgs.append(f"KODEX {0 if old is None else len(old)}→{len(new)}행, 끝 {new.index.max().date()}")
    except CollectError as e:
        ok = False
        msgs.append(f"KODEX 실패: {e}")

    try:
        old = _read(US)
        start = US_START if old is None else (old.index.max() - timedelta(days=OVERLAP_DAYS)).strftime("%Y-%m-%d")
        new, changed = merge_us(old, complete_us(fetch_us(start, (now.date() + timedelta(days=1)).isoformat()), now))
        new.to_csv(US)
        msgs.append(f"미국 {0 if old is None else len(old)}→{len(new)}행, 끝 {new.index.max().date()}, 값 바뀜 {changed}")
    except CollectError as e:
        ok = False
        msgs.append(f"미국 실패: {e}")
    except Exception as e:
        ok = False
        msgs.append(f"미국 실패: {type(e).__name__}: {str(e).splitlines()[0][:200] if str(e) else ''}")

    msg = " | ".join(msgs)
    _log("ok" if ok else "error", msg)
    print(("완료: " if ok else "문제 있음: ") + msg)
    return ok


def align_prev(s, idx):
    """한국 각 날짜보다 '앞선' 가장 최근 미국 값 (strategies.prev_known, filt.align 'A'와 같음)."""
    u = s.index.union(idx)
    return s.reindex(u).ffill().shift(1).reindex(idx)


def build_D(k, us):
    f = k["adj_close"] / k["close"]
    D = pd.DataFrame({"o": k["open"] * f, "h": k["high"] * f, "l": k["low"] * f, "c": k["adj_close"], "v": k["adj_volume"]})
    for col in ("vix", "vix3m"):
        D[col] = align_prev(us[col], D.index)
    return D


def load_D():
    k, us = _read(KODEX), _read(US)
    if k is None or us is None:
        raise CollectError("저장된 자료가 없습니다. 먼저 collector.py update를 실행해 주세요.")
    return build_D(k, us)


# ---------- C5 대조: 팀이 쓰던 자료와 같은가 ----------
def check():
    """저장본(없으면 미국만 새로 받아서)을 팀 자료와 대조한다. 결과 줄 목록과 전체 통과 여부."""
    lines, ok = [], True
    team_us = MODEL / "runs" / "20261208_합의필터" / "data"
    us = _read(US)
    if us is None:
        us = complete_us(fetch_us(US_START, "2026-12-08"))
    for col, f in (("vix", "VIX"), ("vix3m", "VIX3M")):
        t = pd.read_csv(team_us / f"{f}.csv", index_col=0, parse_dates=True)["Close"].dropna()
        ov = us.index.intersection(t.index)
        d = float((us.loc[ov, col] - t.loc[ov]).abs().max())
        good = d < 1e-6 and len(ov) > 3000
        ok &= good
        lines.append(f"{col}: 겹친 {len(ov)}일, 최대 차이 {d:.2e} {'✔' if good else '✘'}")

    # 날짜 맞춤: 팀 기준 게이트(recalc_s1_gate)와 같은 날 켜지는지
    sys.path.insert(0, str(MODEL / "runs" / "20261208_위험재계산S1"))
    import recalc_s1_gate as G
    kr_idx = pd.read_csv(MODEL / "runs" / "20261208_위험재계산S1" / "weights_S1.csv", index_col=0, parse_dates=True).index
    kr_idx = kr_idx[(kr_idx >= "2012-02-01") & (kr_idx <= us.index.max())]
    ratio = align_prev(us["vix"], kr_idx) / align_prev(us["vix3m"], kr_idx)
    mine = pd.Series(np.where(ratio > 0.95, 0.0, 1.0), index=kr_idx)
    n_diff = int((mine != G.gate(kr_idx)).sum())
    ok &= n_diff == 0
    lines.append(f"VIX 게이트(A안) 팀 기준과 다른 날: {n_diff} / {len(kr_idx)} {'✔' if n_diff == 0 else '✘'}")

    k = _read(KODEX)
    if k is None:
        lines.append("KODEX: 저장본 없음 (KIS 키로 update 먼저) – 대조 못 함")
        ok = False
    else:
        raw_t = pd.read_csv(next((MODEL / "data" / "raw").glob("kis_069500_rawprice_*.csv")), index_col="date", parse_dates=["date"])
        adj_t = pd.read_csv(next((MODEL / "data" / "raw").glob("kis_069500_daily_*.csv")), index_col="date", parse_dates=["date"])
        ov = k.index.intersection(raw_t.index)
        d_raw = float((k.loc[ov, RAW_COLS] - raw_t.loc[ov, RAW_COLS]).abs().to_numpy().max())
        # 수정주가는 분배금마다 기준이 바뀌므로 값이 아닌 하루 수익률로 대조 (drp는 비율만 씀)
        d_ret = float((k.loc[ov, "adj_close"].pct_change() - adj_t.loc[ov, "close"].pct_change()).abs().max())
        vr = k.loc[ov, "adj_volume"] / adj_t.loc[ov, "volume"]
        d_vol = float(vr.max() / vr.min() - 1)  # 수정 거래량도 기준만 바뀔 수 있어 배율이 일정한지 봄
        good = d_raw == 0 and d_ret < 2e-4 and d_vol < 1e-3 and len(ov) > 3000
        ok &= good
        lines.append(f"KODEX: 겹친 {len(ov)}일, 원주가 최대 차이 {d_raw}, 수정 수익률 최대 차이 {d_ret:.1e}, "
                     f"수정 거래량 배율 흔들림 {d_vol:.1e} {'✔' if good else '✘'}")
    return lines, ok


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "update"
    if cmd == "update":
        sys.exit(0 if update() else 1)
    elif cmd == "check":
        ls, good = check()
        print("\n".join(ls))
        print("대조 통과" if good else "대조 미통과 항목 있음")
        sys.exit(0 if good else 1)
    else:
        sys.exit("사용법: collector.py update | check")
