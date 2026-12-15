"""S4 전략 74개 (전략카탈로그.md S1 규칙, S3 기본값, S3-5 구현 규칙). CB06·CB07은 S6에서.

모든 규칙은 '오늘 장 마감에 정한 내일 목표 비중(0–1)'을 날짜별 Series로 돌려준다.
예외: DD03·DD04·DD05는 계좌 자산을 보며 정하므로 엔진(engine.py)이 하루씩 부르는 정책 객체다.
신호 가격은 수정주가. 고가·저가·시가에는 수정 배율(수정 종가 ÷ 원 종가)을 곱한다 (S3-5 C6).
"""
from pathlib import Path

import numpy as np
import pandas as pd

import backtest as bt

HERE = Path(__file__).parent


# ---------- 데이터 ----------
def load_data():
    """(원주가 OHLC, 수정주가 종가, 분배금, 신호용 표 D). D: o·h·l·c(수정), v(거래량), frg·inst(순매수 금액), spx·vix·krw(하루 늦은 값)"""
    px, adj, div = bt.load()
    f = adj / px["close"]
    D = pd.DataFrame({"o": px["open"] * f, "h": px["high"] * f, "l": px["low"] * f, "c": adj})
    daily = pd.read_csv(next(bt.RAW.glob("kis_069500_daily_*.csv")), parse_dates=["date"], index_col="date")
    D["v"] = daily["volume"].astype(float)
    k = pd.concat(pd.read_csv(p, encoding="cp949") for p in sorted(bt.RAW.glob("krx_069500_investor_*.csv")))
    k.index = pd.to_datetime(k.pop("일자"))
    k = k.sort_index()
    D["frg"] = (k["외국인"] + k["기타외국인"]).reindex(D.index)
    D["inst"] = k[["금융투자", "보험", "투신", "사모", "은행", "기타금융", "연기금 등"]].sum(axis=1).reindex(D.index)
    for name, col in {"GSPC": "spx", "VIX": "vix", "KRW": "krw"}.items():
        s = pd.read_csv(bt.RAW / f"yf_{name}.csv", parse_dates=["Date"], index_col="Date")["Close"].dropna()
        EXT[col] = s  # 해외 자기 달력의 원래 값. 신호를 거기서 계산한 뒤 prev_known으로 한국 날짜에 하루 늦게 붙인다
    return px, adj, div, D


EXT = {}  # spx·vix·krw (load_data가 채움)


def prev_known(s, idx):
    """idx 각 날짜보다 '앞선' 가장 최근 값 (build_dataset.py와 같음). 한국 15:30에 미국 당일 값은 아직 없다"""
    u = s.index.union(idx)
    return s.reindex(u).ffill().shift(1).reindex(idx)


FOMC = pd.to_datetime(pd.read_csv(HERE / "data" / "fomc_scheduled.csv", dtype=str)["statement_date"])


# ---------- 지표 ----------
def wilder(s, n):
    return s.ewm(alpha=1 / n, adjust=False).mean()


def ema(s, n):
    return s.ewm(span=n, adjust=False).mean()


def rsi(c, n):
    d = c.diff()
    return 100 - 100 / (1 + wilder(d.clip(lower=0), n) / wilder(-d.clip(upper=0), n))


def atr(D, n):
    c1 = D.c.shift(1)
    tr = pd.concat([D.h - D.l, (D.h - c1).abs(), (D.l - c1).abs()], axis=1).max(axis=1)
    return wilder(tr, n)


def month_end(idx):
    """그 달 마지막 거래일인가 (거래일 달력은 미리 알려져 있음)"""
    s = idx.to_series()
    return pd.Series(s.dt.to_period("M") != s.shift(-1).dt.to_period("M"), index=idx)


def monthly(D, me_value):
    """월말 값(월말 날짜 인덱스)을 다음 월말까지 유지"""
    return me_value.reindex(D.index).ffill().fillna(0)


machine = bt.machine


def risk_half(risk):
    """팀원 규칙: 위험이면 0.5, 아니면 1"""
    return pd.Series(np.where(risk, 0.5, 1.0), index=risk.index)


def next_day_in(D, days):
    """내일(다음 거래일)이 days에 들어 있으면 1. 달력 전략용"""
    idx = D.index
    return pd.Series(idx.isin(days), index=idx).shift(-1, fill_value=False).astype(float)


# ---------- 추세 TR ----------
def tr01(D, months=10):
    return bt.faber(D.c, months)


def tr02(D, n=200, band=0.01):
    ma = D.c.rolling(n).mean()
    return machine(D.c > ma * (1 + band), D.c < ma * (1 - band))


def tr03(D, short=50, long=200):
    return (D.c.rolling(short).mean() > D.c.rolling(long).mean()).astype(float)


def tsmom(D, months=12):
    me = D.c[month_end(D.index)]
    s = (me / me.shift(months) - 1 > 0).where(me.shift(months).notna(), False)
    return monthly(D, s.astype(float))


tr04 = tsmom


def tr05(D, n=20, skip=True, stop=True):
    """터틀 시스템 1 (S3-5). skip=False, stop=False면 backtest.turtle과 같은 단순판"""
    c, o = D.c.to_numpy(), D.o.to_numpy()
    hh = D.h.shift(1).rolling(n).max().to_numpy()
    hh55 = D.h.shift(1).rolling(55).max().to_numpy()
    ll = D.l.shift(1).rolling(n // 2).min().to_numpy()
    N = atr(D, 20).to_numpy()
    T = len(c)
    fill = lambda i: o[i + 1] if i + 1 < T else c[i]
    out = np.zeros(T)
    hold, stop_px = False, -np.inf
    v_hold, v_entry, v_stop, last_win = False, 0.0, -np.inf, False  # 모든 20일 돌파를 가상으로 따라가는 시스템
    for i in range(T):
        brk = c[i] > hh[i]
        # 실제 포지션
        if hold:
            if c[i] < ll[i] or (stop and c[i] < stop_px):
                hold = False
        elif brk and not (skip and last_win):
            hold, stop_px = True, fill(i) - 2 * N[i]
        elif skip and c[i] > hh55[i]:
            hold, stop_px = True, fill(i) - 2 * N[i]
        # 가상 20일 시스템 (오늘 돌파의 진입 판단 뒤에 갱신해야 '직전' 돌파 결과를 쓴다)
        if v_hold:
            if c[i] < ll[i] or (stop and c[i] < v_stop):
                v_hold, last_win = False, fill(i) > v_entry
        elif brk:
            v_hold, v_entry, v_stop = True, fill(i), fill(i) - 2 * N[i]
        out[i] = hold
    return pd.Series(out, index=D.index)


def tr06(D, n=10, mult=3.0):
    hl2, a = ((D.h + D.l) / 2).to_numpy(), atr(D, n).to_numpy()
    c = D.c.to_numpy()
    up_b, dn_b = hl2 - mult * a, hl2 + mult * a
    out = np.zeros(len(c))
    up, dn, trend = np.nan, np.nan, -1
    for i in range(len(c)):
        if np.isnan(a[i]) or i == 0:
            up, dn = up_b[i], dn_b[i]
            continue
        nu = max(up_b[i], up) if c[i - 1] > up else up_b[i]  # 밴드 고착(래칫)
        nd = min(dn_b[i], dn) if c[i - 1] < dn else dn_b[i]
        if trend == -1 and c[i] > dn:
            trend = 1
        elif trend == 1 and c[i] < up:
            trend = -1
        up, dn = nu, nd
        out[i] = trend == 1
    return pd.Series(out, index=D.index)


def tr07(D, fast=12, slow=26, sig=9):
    m = ema(D.c, fast) - ema(D.c, slow)
    return (m > ema(m, sig)).astype(float)


def tr08(D, a=9, b=26, c_=52):
    hh = lambda n: D.h.rolling(n).max()
    ll = lambda n: D.l.rolling(n).min()
    tenkan, kijun = (hh(a) + ll(a)) / 2, (hh(b) + ll(b)) / 2
    A, B = ((tenkan + kijun) / 2).shift(b), ((hh(c_) + ll(c_)) / 2).shift(b)  # 26일 전에 계산한 선행스팬
    top, bot = np.maximum(A, B), np.minimum(A, B)
    return machine(D.c > top, D.c < bot)


def tr09(D, stop=0.02):
    m10, m30 = D.c.rolling(10).mean().to_numpy(), D.c.rolling(30).mean().to_numpy()
    c = D.c.to_numpy()
    out = np.zeros(len(c))
    hold, blocked = False, False
    for i in range(1, len(c)):
        up = m10[i] > m30[i]
        if not up:
            blocked = False  # 아래로 내려갔으니 다음 골든크로스부터 다시 진입 가능
        if hold:
            if not up:
                hold = False
            elif c[i] < c[i - 1] * (1 - stop):
                hold, blocked = False, True
        elif up and not blocked:
            hold = True
        out[i] = hold
    return pd.Series(out, index=D.index)


def tr10(D, scale=1.0):
    a, b, k = (round(x * scale) for x in (3, 10, 21))
    m1, m2, m3 = (D.c.rolling(x).mean() for x in (a, b, k))
    return machine((m1 > m2) & (m2 > m3), m1 <= m2)


def vol_weight(D, target=0.12, n=20):
    sig = D.c.pct_change(fill_method=None).rolling(n).std() * np.sqrt(252)
    return (target / sig).clip(upper=1).fillna(0)


def tr11(D, months=12, target=0.12):
    return tsmom(D, months) * vol_weight(D, target)


def tr12(D, n=60):
    return risk_half(D.c < D.c.rolling(n).mean())


def dmi(D, n=14):
    up, dn = D.h.diff(), -D.l.diff()
    pdm = up.where((up > dn) & (up > 0), 0.0)
    ndm = dn.where((dn > up) & (dn > 0), 0.0)
    a = atr(D, n)
    pdi, ndi = 100 * wilder(pdm, n) / a, 100 * wilder(ndm, n) / a
    adx = wilder(100 * (pdi - ndi).abs() / (pdi + ndi), n)
    return pdi, ndi, adx


def tr13(D, n=14, th=25):
    pdi, ndi, adx = dmi(D, n)
    return ((pdi > ndi) & (adx > th)).astype(float)


def tr14(D, step=0.02, mx=0.2):
    h, l = D.h.to_numpy(), D.l.to_numpy()
    out = np.zeros(len(h))
    up, af, ep, sar = True, step, h[0], l[0]
    for i in range(2, len(h)):
        sar = sar + af * (ep - sar)
        if up:
            sar = min(sar, l[i - 1], l[i - 2])
            if l[i] < sar:
                up, sar, ep, af = False, ep, l[i], step
            elif h[i] > ep:
                ep, af = h[i], min(af + step, mx)
        else:
            sar = max(sar, h[i - 1], h[i - 2])
            if h[i] > sar:
                up, sar, ep, af = True, ep, h[i], step
            elif l[i] < ep:
                ep, af = l[i], min(af + step, mx)
        out[i] = up
    return pd.Series(out, index=D.index)


def tr15(D, n=25):
    up = D.h.rolling(n + 1).apply(np.argmax, raw=True) / n * 100
    dn = D.l.rolling(n + 1).apply(np.argmin, raw=True) / n * 100
    return (up > dn).astype(float)


def kama(c, n=10, fast=2, slow=30):
    er = (c - c.shift(n)).abs() / c.diff().abs().rolling(n).sum()
    sc = ((er * (2 / (fast + 1) - 2 / (slow + 1)) + 2 / (slow + 1)) ** 2).to_numpy()
    x, out = c.to_numpy(), np.full(len(c), np.nan)
    first = np.argmax(~np.isnan(sc))
    out[first] = x[first - n + 1:first + 1].mean()  # 시드 = SMA(n)
    for i in range(first + 1, len(x)):
        out[i] = out[i - 1] + (0.0 if np.isnan(sc[i]) else sc[i]) * (x[i] - out[i - 1])
    return pd.Series(out, index=c.index)


def tr16(D, n=10):
    return (D.c > kama(D.c, n)).astype(float)


def cci(D, n=20):
    tp = (D.h + D.l + D.c) / 3
    md = tp.rolling(n).apply(lambda x: np.abs(x - x.mean()).mean(), raw=True)
    return (tp - tp.rolling(n).mean()) / (0.015 * md)


def tr17(D, n=20, buy=100, sell=100):
    x = cci(D, n)
    return machine(x > buy, x < sell)


def tr18(D, n=13):
    e = ema(D.c, n)
    m = ema(D.c, 12) - ema(D.c, 26)
    hist = m - ema(m, 9)
    up, dn = (e > e.shift(1)) & (hist > hist.shift(1)), (e < e.shift(1)) & (hist < hist.shift(1))
    return machine(up, dn)


def tr19(D, a=14, b=11, w=10):
    me = D.c[month_end(D.index)]
    s = (me / me.shift(a) - 1) + (me / me.shift(b) - 1)
    k = np.arange(1, w + 1)
    cop = s.rolling(w).apply(lambda x: (x * k).sum() / k.sum(), raw=True)
    p1, p2 = cop.shift(1), cop.shift(2)
    buy = (p1 < 0) & (cop > p1) & (p1 <= p2)   # 0 아래에서 꺾여 오름
    sell = (p1 > 0) & (cop < p1) & (p1 >= p2)  # 0 위에서 꺾여 내림
    return monthly(D, machine(buy, sell))


def fisher(D, n=10):
    mid = ((D.h + D.l) / 2)
    mx, mn = mid.rolling(n).max().to_numpy(), mid.rolling(n).min().to_numpy()
    m = mid.to_numpy()
    out = np.full(len(m), np.nan)
    v = fish = 0.0
    for i in range(len(m)):
        if np.isnan(mx[i]):
            continue
        rng = mx[i] - mn[i]
        term = 0.0 if rng == 0 else (m[i] - mn[i]) / rng - 0.5
        v = float(np.clip(0.33 * 2 * term + 0.67 * v, -0.999, 0.999))
        fish = 0.5 * np.log((1 + v) / (1 - v)) + 0.5 * fish
        out[i] = fish
    return pd.Series(out, index=D.index)


def tr20(D, n=10):
    f = fisher(D, n)
    return machine(f > 0, f < 0)


def tr21(D, n=10):
    f = fisher(D, n)
    return machine(f > f.shift(1), f < f.shift(1))


def mom_score(D, longest=12):
    me = D.c[month_end(D.index)]
    sc = sum((me > me.shift(m)).astype(float) for m in range(1, longest + 1)) / longest
    return sc.where(me.shift(longest).notna())


def tr22(D, longest=12):
    return monthly(D, mom_score(D, longest).fillna(0))


def tr23(D, cash_score=1.0):
    s = mom_score(D).fillna(0)
    return monthly(D, s / (s + cash_score))


def tr24(D, n=252, th=0.9):
    return (D.c / D.c.rolling(n).max() >= th).astype(float)


# ---------- 채널·돌파 CH ----------
def ch01(D, n=20, a=10, mult=2.0):
    e = ema(D.c, n)
    return machine(D.c > e + mult * atr(D, a), D.c < e)


def ch02(D, n=20, k=22, mult=3.0):
    return machine(D.c > D.h.shift(1).rolling(n).max(), D.c < D.h.rolling(k).max() - mult * atr(D, k))


def boll(c, n=20, k=2.0):
    m, s = c.rolling(n).mean(), c.rolling(n).std(ddof=0)
    return m - k * s, m, m + k * s


def ch03(D, look=5, base=126):
    lb, m, ub = boll(D.c)
    bw = (ub - lb) / m
    sq = (bw <= bw.rolling(base).min()).astype(float).rolling(look).max() > 0
    return machine(sq & (D.c > ub), D.c < m)


def ch04(D, n=7, hold=5):
    rng = D.h - D.l
    nr = (rng <= rng.rolling(n).min()).to_numpy()
    c, h = D.c.to_numpy(), D.h.to_numpy()
    out = np.zeros(len(c))
    left = 0  # 신호일부터 hold일 동안 목표 1 → 체결일이 1일째, hold일째 종가에 매도 결정 (S3-5 C4)
    for i in range(1, len(c)):
        if left:
            out[i], left = 1, left - 1
        elif nr[i - 1] and c[i] > h[i - 1]:
            out[i], left = 1, hold - 1
    return pd.Series(out, index=D.index)


def donchian_pos(D, n=20):
    hh, ll = D.h.rolling(n).max(), D.l.rolling(n).min()
    return ((D.c - ll) / (hh - ll)).where(hh > ll, 0.5)


def ch05(D, th=0.2):
    return risk_half(donchian_pos(D) <= th)


def ch06(D, start=0.2, end=0.5):
    p = donchian_pos(D)
    return risk_half(machine(p <= start, p >= end).astype(bool))


def ch07(D, k=2.0):
    lb, _, _ = boll(D.c, 20, k)
    return risk_half(D.c < lb)


# ---------- 되돌림 MR ----------
def ma200(D):
    return D.c > D.c.rolling(200).mean()


def mr01(D, th=10):
    return bt.rsi2(D.c, th)


def mr02(D, k=2.0):
    lb, m, _ = boll(D.c, 20, k)
    return machine(D.c < lb, D.c > m)


def mr03(D, n=7):
    return machine(ma200(D) & (D.c <= D.c.rolling(n).min()), D.c >= D.c.rolling(n).max())


def mr04(D, th=0.2):
    rng = D.h - D.l
    v = ((D.c - D.l) / rng).where(rng > 0, 0.5)
    return machine(v < th, v > 1 - th)


def mr05(D):
    P = ((D.h + D.l + D.c) / 3).shift(1)
    R1 = 2 * P - D.l.shift(1)
    return machine((D.c > P) & (D.c < R1), (D.c >= R1) | (D.c < P))


def mr06(D, th=35, sell=65):
    r = rsi(D.c, 2)
    return machine(ma200(D) & (r + r.shift(1) < th), r > sell)


def mr07(D, today=10, first=60, sell=70):
    r = rsi(D.c, 2)
    down3 = (r < r.shift(1)) & (r.shift(1) < r.shift(2)) & (r.shift(2) < r.shift(3))
    return machine(ma200(D) & down3 & (r.shift(2) < first) & (r < today), r > sell)


def mr08(D, th=0.2, n=5, k=2.0):
    lb, _, ub = boll(D.c, n, k)
    b = (D.c - lb) / (ub - lb)
    low3 = (b < th) & (b.shift(1) < th) & (b.shift(2) < th)
    return machine(ma200(D) & low3, b > 1 - th)


def mr09(D, k=4):
    m5 = D.c.rolling(5).mean()
    downs = (D.c < D.c.shift(1)).astype(float).rolling(5).sum()
    return machine(ma200(D) & (D.c < m5) & (downs >= k), D.c > m5)


def mr10(D, k=3):
    m5 = D.c.rolling(5).mean()
    lower = ((D.h < D.h.shift(1)) & (D.l < D.l.shift(1))).astype(float).rolling(k).sum() >= k
    return machine(ma200(D) & (D.c < m5) & lower, D.c > m5)


def mr11(D, th=25, sell=55):
    r = rsi(D.c, 4)
    return machine(ma200(D) & (r < th), r > sell)


def mr12(D, n=14):
    k = (D.c - D.l.rolling(n).min()) / (D.h.rolling(n).max() - D.l.rolling(n).min()) * 100
    return machine((k > 20) & (k.shift(1) <= 20), (k < 80) & (k.shift(1) >= 80))


def mr13(D, n=10, buy=-80, sell=-20):
    hh, ll = D.h.rolling(n).max(), D.l.rolling(n).min()
    wr = (hh - D.c) / (hh - ll) * -100
    return machine(wr < buy, wr > sell)


def mr14(D, start=30, end=50):
    r = rsi(D.c, 14)
    return risk_half(machine(r <= start, r >= end).astype(bool))


def mr15(D, th=25, sell=70):
    r, ok = rsi(D.c, 2).to_numpy(), ma200(D).to_numpy()
    c, o = D.c.to_numpy(), D.o.to_numpy()
    W = [0.0, 0.1, 0.3, 0.6, 1.0]
    out = np.zeros(len(c))
    stage, last = 0, 0.0
    for i in range(1, len(c)):
        nxt = o[i + 1] if i + 1 < len(c) else c[i]  # 체결가 = 다음 날 시가 (그날 종가 비교부터 씀)
        if stage == 0:
            if ok[i] and r[i] < th and r[i - 1] < th:
                stage, last = 1, nxt
        elif r[i] > sell:
            stage = 0
        elif stage < 4 and c[i] < last:
            stage, last = stage + 1, nxt
        out[i] = W[stage]
    return pd.Series(out, index=D.index)


def mr16(D, n=20, gap=4, hold=5):
    c, l, o = D.c.to_numpy(), D.l.to_numpy(), D.o.to_numpy()
    T = len(c)
    out = np.zeros(T)
    state, entry_i, fill_low = 0, -1, -np.inf  # entry_i = 체결일 (1일째)
    for s in range(n + 1, T):
        j = s - 1  # 종가가 신저가 아래로 마감한 날
        win = l[j - n:j]
        low, age = win.min(), n - int(np.argmin(win))  # age: j에서 그 저가가 생긴 날까지 거래일 수
        if state == 1 and s >= entry_i:
            if c[s] < fill_low or s - entry_i + 1 >= hold:
                state = 0
        elif state == 0 and c[j] < low and age >= gap and c[s] > low:
            state, entry_i = 1, s + 1
            fill_low = l[s + 1] if s + 1 < T else -np.inf  # 체결일 저가. s+1일 종가부터 비교에 쓴다
        out[s] = state
    return pd.Series(out, index=D.index)


# ---------- 달력 CA ----------
def ca01(D, start=11):
    idx = D.index
    months = [(start + k - 1) % 12 + 1 for k in range(6)]
    nxt = pd.Series(idx, index=idx).shift(-1)
    last_apr = (month_end(idx) & (idx.month == (start + 5 - 1) % 12 + 1)).to_numpy()
    return pd.Series(nxt.dt.month.isin(months) & ~nxt.isin(idx[last_apr]), index=idx).astype(float)


def ca02(D, days=3):
    idx = D.index
    me = month_end(idx).to_numpy()
    held = set()
    for i in np.flatnonzero(me):
        held.update(idx[i:i + days + 1])
    return next_day_in(D, list(held))


def ca03(D):
    idx = D.index
    days = [idx[idx.searchsorted(s, side="right")] for s in FOMC if idx[0] <= s < idx[-1]]
    return next_day_in(D, days)


def ca04(D):
    nxt = pd.Series(D.index, index=D.index).shift(-1)
    return (nxt.dt.weekday != 0).astype(float)


def ca05(D):
    idx = D.index
    gap_wd = [np.busday_count(a.date(), b.date()) > 1 for a, b in zip(idx[:-1], idx[1:])] + [False]
    return next_day_in(D, list(idx[np.array(gap_wd)]))  # 다음 거래일까지 평일 휴장이 끼는 날


def ca06(D):
    nxt = pd.Series(D.index, index=D.index).shift(-1)
    return (nxt.dt.month == 1).astype(float)


# ---------- 변동성 VO ----------
def vo01(D, target=0.12, n=20):
    return vol_weight(D, target, n)


def vo02(D, q=0.75):
    v = D.c.pct_change(fill_method=None).rolling(20).std() * np.sqrt(252)
    return risk_half(v > v.rolling(252).quantile(q))


def vo03(D, q=0.75):
    a = atr(D, 14) / D.c
    return risk_half(a > a.rolling(252).quantile(q))


def vo04(D, target=0.12, n=22):
    var = D.c.pct_change(fill_method=None).rolling(n).var() * 252
    return (target ** 2 / var).clip(upper=1).fillna(0)


# ---------- 낙폭 DD ----------
def dd01(D, n=60, th=-0.10):
    return risk_half(D.c / D.c.rolling(n).max() - 1 <= th)


def dd02(D, n=252, th=-0.15):
    return risk_half(D.c / D.c.rolling(n).max() - 1 <= th)


class DD03:
    """CPPI (계속 보유 위). 바닥 = 최근 252일 계좌 고점의 85%"""
    def __init__(self, mult=3.0, floor=0.85, n=252):
        self.mult, self.floor, self.n, self.hist = mult, floor, n, []

    def start(self):
        return float(np.clip(self.mult * (1 - self.floor), 0, 1))

    def __call__(self, t, equity, D):
        self.hist.append(equity)
        peak = max(self.hist[-self.n:])
        return float(np.clip(self.mult * (equity - self.floor * peak) / equity, 0, 1))


class DD04:
    """계좌 고점 대비 stop 이하면 현금, 멈춘 뒤 KODEX 200 저점 대비 resume 반등하면 재개 (고점 리셋)"""
    def __init__(self, stop=-0.10, resume=0.05):
        self.stop, self.resume, self.peak, self.on, self.low = stop, resume, None, True, None

    def start(self):
        return 1.0

    def __call__(self, t, equity, D):
        c = D.c.loc[t]
        if self.on:
            self.peak = equity if self.peak is None else max(self.peak, equity)
            if equity / self.peak - 1 <= self.stop:
                self.on, self.low = False, c
        else:
            self.low = min(self.low, c)
            if c / self.low - 1 >= self.resume:
                self.on, self.peak = True, equity
        return 1.0 if self.on else 0.0


class DD05:
    """이번 달 손실(전월 말 계좌 대비)이 limit을 넘으면 월말까지 현금"""
    def __init__(self, limit=-0.05):
        self.limit, self.ref, self.on = limit, None, True

    def start(self):
        return 1.0

    def __call__(self, t, equity, D):
        if self.ref is None:
            self.ref, self.me = equity, set(D.index[month_end(D.index).to_numpy()])
        if t in self.me:
            self.ref, self.on = equity, True
        elif equity / self.ref - 1 < self.limit:
            self.on = False
        return 1.0 if self.on else 0.0


def dd06(D, n=252, H=0.15):
    dd = 1 - D.c / D.c.rolling(n).max()
    return (1 - dd / H).clip(lower=0).fillna(0)


# ---------- 거래량·수급 VL ----------
def vl01(D, n=20):
    obv = (np.sign(D.c.diff()).fillna(0) * D.v).cumsum()
    return (obv > obv.rolling(n).mean()).astype(float)


def vl02(D, n=5):
    return (D.frg.rolling(n).sum() > 0).astype(float)


def vl03(D, n=20):
    return ((D.frg.rolling(n).sum() > 0) & (D.inst.rolling(n).sum() > 0)).astype(float)


# ---------- 시장 간 EX ----------
def ex01(D, n=200):
    s = EXT["spx"]
    return prev_known((s > s.rolling(n).mean()).astype(float), D.index).fillna(0)


def ex02(D, th=0.20):
    s = EXT["vix"]
    risk = prev_known((s / s.rolling(20).mean() - 1 > th).astype(float), D.index)
    return (1 - risk).fillna(0)


def ex03(D, th=0.03):
    s = EXT["krw"]
    risk = prev_known((s / s.rolling(20).mean() - 1 > th).astype(float), D.index)
    return (1 - risk).fillna(0)


# ---------- 조합 CB ----------
def is_risk(w):
    return w < 1


def cb01(D):
    return risk_half(is_risk(tr12(D)) & is_risk(vo02(D)))


def cb02(D):
    return risk_half((tr02(D) == 0) & is_risk(vo02(D)))


def cb03(D):
    return risk_half(is_risk(ch05(D)) & is_risk(dd01(D)))


def cb04(D, z=2.0):
    m, s = D.v.shift(1).rolling(20).mean(), D.v.shift(1).rolling(20).std()
    return risk_half(is_risk(tr12(D)) & ((D.v - m) / s >= z))


def cb05(D):
    votes = (tr02(D) == 0).astype(int) + is_risk(ch05(D)).astype(int) + is_risk(vo02(D)).astype(int)
    return risk_half(votes >= 2)


# ---------- 목록 ----------
# id: (전략명, 규칙, 체결 방식). 체결 방식: change = 목표가 바뀔 때만, kappa = 매일 κ 검사, monthly = 월말마다 목표에 맞춤
KAPPA = 0.2
S = {
    "TR01": ("10개월 이동평균", tr01, "change"), "TR02": ("200일 이동평균", tr02, "change"),
    "TR03": ("골든크로스", tr03, "change"), "TR04": ("12개월 시계열 모멘텀", tr04, "change"),
    "TR05": ("터틀", tr05, "change"), "TR06": ("슈퍼트렌드", tr06, "change"), "TR07": ("MACD", tr07, "change"),
    "TR08": ("일목 구름", tr08, "change"), "TR09": ("이동평균 2개 + 손절", tr09, "change"),
    "TR10": ("이동평균 3개", tr10, "change"), "TR11": ("변동성 조정 추세추종", tr11, "kappa"),
    "TR12": ("60일 추세", tr12, "change"), "TR13": ("DMI·ADX", tr13, "change"), "TR14": ("파라볼릭 SAR", tr14, "change"),
    "TR15": ("아룬", tr15, "change"), "TR16": ("KAMA", tr16, "change"), "TR17": ("CCI 추세", tr17, "change"),
    "TR18": ("엘더 임펄스", tr18, "change"), "TR19": ("코폭 곡선", tr19, "change"),
    "TR20": ("피셔 0선 교차", tr20, "change"), "TR21": ("피셔 트리거 교차", tr21, "change"),
    "TR22": ("평균 모멘텀 스코어", tr22, "monthly"), "TR23": ("고정비율 + 평균 모멘텀", tr23, "monthly"),
    "TR24": ("52주 신고가 근접도", tr24, "change"),
    "CH01": ("켈트너 채널 돌파", ch01, "change"), "CH02": ("돈치안 + 샹들리에", ch02, "change"),
    "CH03": ("볼린저 스퀴즈 돌파", ch03, "change"), "CH04": ("NR7 돌파", ch04, "change"),
    "CH05": ("돈치안 위치", ch05, "change"), "CH06": ("돈치안 히스테리시스", ch06, "change"),
    "CH07": ("볼린저 하단 이탈", ch07, "change"),
    "MR01": ("RSI(2) 되돌림", mr01, "change"), "MR02": ("볼린저 되돌림", mr02, "change"),
    "MR03": ("더블 세븐", mr03, "change"), "MR04": ("IBS 되돌림", mr04, "change"), "MR05": ("피벗 지지·저항", mr05, "change"),
    "MR06": ("누적 RSI", mr06, "change"), "MR07": ("R3", mr07, "change"), "MR08": ("%b", mr08, "change"),
    "MR09": ("여러 날 하락", mr09, "change"), "MR10": ("3일 고저", mr10, "change"), "MR11": ("RSI 25/75", mr11, "change"),
    "MR12": ("스토캐스틱", mr12, "change"), "MR13": ("윌리엄스 %R", mr13, "change"), "MR14": ("RSI 회복 확인", mr14, "change"),
    "MR15": ("Connors TPS 분할매수", mr15, "change"), "MR16": ("터틀 수프 (종가판)", mr16, "change"),
    "CA01": ("할로윈", ca01, "change"), "CA02": ("월말 효과", ca02, "change"), "CA03": ("FOMC 발표일", ca03, "change"),
    "CA04": ("주말 효과", ca04, "change"), "CA05": ("공휴일 전날", ca05, "change"), "CA06": ("1월 효과", ca06, "change"),
    "VO01": ("변동성 타기팅", vo01, "kappa"), "VO02": ("실현변동성 분위", vo02, "change"),
    "VO03": ("ATR 분위", vo03, "change"), "VO04": ("역분산 변동성 관리", vo04, "kappa"),
    "DD01": ("60일 낙폭", dd01, "change"), "DD02": ("252일 낙폭", dd02, "change"),
    "DD03": ("CPPI", DD03, "kappa"), "DD04": ("계좌 낙폭 스톱 + 반등 재개", DD04, "change"),
    "DD05": ("월간 손실 한도", DD05, "change"), "DD06": ("롤링 낙폭 연동 비중", dd06, "kappa"),
    "VL01": ("OBV 추세", vl01, "change"), "VL02": ("외국인 순매수", vl02, "change"),
    "VL03": ("외국인·기관 동반 순매수", vl03, "change"),
    "EX01": ("미국 시장 추세", ex01, "change"), "EX02": ("VIX 급등 회피", ex02, "change"),
    "EX03": ("환율 급등 회피", ex03, "change"),
    "CB01": ("추세 + 변동성", cb01, "change"), "CB02": ("200일선 + 변동성", cb02, "change"),
    "CB03": ("돈치안 + 낙폭", cb03, "change"), "CB04": ("추세 + 거래량", cb04, "change"),
    "CB05": ("2-of-3 합의", cb05, "change"),
}
POLICY = {"DD03", "DD04", "DD05"}  # 계좌를 보며 하루씩 정하는 규칙 (class)
