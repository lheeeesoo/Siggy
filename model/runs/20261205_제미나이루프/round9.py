"""라운드 9 (2026-12-08): 기존 후보의 약점(계단식 하락 휩쏘, V자 반등 늦은 진입, 한 길이 의존, S&P 부진)을 피하도록 Gemini(neon medium)가 설계. Claude 검수."""
import numpy as np
import pandas as pd

# D: 거래일 인덱스 DataFrame. 열은 정확히 o h l c v (수정 시가·고가·저가·종가, 거래량). 다른 열 금지.
# fn(D, **params) -> 날짜별 목표 비중 Series(0–1, D.index). t일 값은 t일 종가까지만. shift(1) 금지(엔진이 t+1 시가 체결). shift(-1)·전체 기간 통계 금지. 준비 기간은 0. 상태가 필요하면 for 루프로 과거→현재.


def multi_sortino_vol_ramp(D, base_win=90, dv_ratio=1.50):
    c = D["c"].astype(float)
    log_c = np.log(c.clip(lower=1e-12))
    ret = log_c.diff()
    neg_sq = np.minimum(ret, 0.0) ** 2

    dv_fast = np.sqrt(neg_sq.rolling(15, min_periods=15).mean())
    dv_slow = np.sqrt(neg_sq.rolling(120, min_periods=60).mean())

    horizons = [max(10, int(round(float(base_win) * f))) for f in (0.25, 0.5, 1.0, 2.0)]
    sigs = []
    z_fast = None
    for idx, L in enumerate(horizons):
        r_L = log_c.diff(L)
        dv_L = np.sqrt(neg_sq.rolling(L, min_periods=L).mean()).clip(lower=1e-4)
        z_L = r_L / (dv_L * np.sqrt(float(L)))
        if idx == 0:
            z_fast = z_L
        sigs.append(((z_L - 0.05) / 0.60).clip(0.0, 1.0))

    trend = pd.concat(sigs, axis=1).mean(axis=1)
    base_w = (trend / 0.75).clip(0.0, 1.0)

    vol_cool = (dv_fast < dv_slow).astype(float)
    fast_thrust = ((z_fast - 0.80) / 0.80).clip(0.0, 1.0) * vol_cool
    raw = np.maximum(base_w, 0.65 * fast_thrust)

    stress = dv_fast / dv_slow.clip(lower=1e-4)
    damp = 1.0 - ((stress - float(dv_ratio)) / 0.75).clip(0.0, 1.0)

    w = (raw * damp).fillna(0.0).ewm(span=3, adjust=False).mean()
    ready = log_c.diff(max(horizons)).notna() & dv_slow.notna()
    return w.where(ready, 0.0).fillna(0.0).clip(0.0, 1.0)


def adaptive_er_channel_lock(D, lookback=80, atr_mult=3.0):
    h = D["h"].astype(float).to_numpy()
    l = D["l"].astype(float).to_numpy()
    c_ser = D["c"].astype(float)
    c = c_ser.to_numpy()
    n = len(c)

    tr = np.zeros(n, dtype=float)
    if n > 0:
        tr[0] = max(0.0, h[0] - l[0]) if not (np.isnan(h[0]) or np.isnan(l[0])) else np.nan
    for i in range(1, n):
        if np.isnan(h[i]) or np.isnan(l[i]) or np.isnan(c[i - 1]):
            tr[i] = np.nan
        else:
            tr[i] = max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
    atr = pd.Series(tr, index=D.index).rolling(20, min_periods=20).mean().to_numpy()

    wins = [max(15, int(round(float(lookback) * f))) for f in (0.5, 1.0, 2.0)]
    pos_list = []
    for w_len in wins:
        hi = D["h"].astype(float).rolling(w_len, min_periods=w_len).max()
        lo = D["l"].astype(float).rolling(w_len, min_periods=w_len).min()
        pos_list.append(((c_ser - lo) / (hi - lo).clip(lower=1e-12)).clip(0.0, 1.0))
    pos_avg = pd.concat(pos_list, axis=1).mean(axis=1).to_numpy()
    pos_slow = pos_list[-1].to_numpy()

    net15 = c_ser.diff(15).abs()
    path15 = c_ser.diff().abs().rolling(15, min_periods=15).sum()
    er15 = (net15 / path15.clip(lower=1e-12)).clip(0.0, 1.0).to_numpy()
    hi20 = D["h"].astype(float).rolling(20, min_periods=20).max().to_numpy()

    warmup = max(max(wins), 25)
    out = np.zeros(n, dtype=float)
    pos = 0.0
    peak = 0.0
    entry_px = np.nan
    lock_rem = 0

    for i in range(n):
        if (
            i < warmup
            or np.isnan(c[i])
            or np.isnan(atr[i])
            or np.isnan(pos_avg[i])
            or np.isnan(pos_slow[i])
            or np.isnan(er15[i])
            or np.isnan(hi20[i - 1])
        ):
            pos = 0.0
            peak = 0.0
            entry_px = np.nan
            lock_rem = 0
            out[i] = 0.0
            continue

        thrust = (c[i] > c[i - 15]) and (er15[i] > 0.45) and (c[i] > hi20[i - 1])

        if pos > 0.0:
            if c[i] > peak:
                peak = c[i]
            stop_hit = (c[i] < peak - float(atr_mult) * atr[i]) or (pos_avg[i] < 0.35)
            if stop_hit:
                if (not np.isnan(entry_px) and c[i] < entry_px) or (pos_slow[i] < 0.50):
                    lock_rem = 15
                pos = 0.0
                peak = 0.0
                entry_px = np.nan
            else:
                if pos < 1.0 and pos_avg[i] >= 0.55:
                    pos = 1.0
                elif pos == 1.0 and pos_avg[i] < 0.45:
                    pos = 0.60
        else:
            if thrust:
                lock_rem = 0
                pos = 1.0 if pos_avg[i] >= 0.60 else 0.60
                peak = c[i]
                entry_px = c[i]
            elif lock_rem > 0:
                lock_rem -= 1
            else:
                if pos_avg[i] >= 0.58 and pos_slow[i] >= 0.45:
                    pos = 1.0
                    peak = c[i]
                    entry_px = c[i]
                elif pos_avg[i] >= 0.52 and pos_slow[i] >= 0.50:
                    pos = 0.60
                    peak = c[i]
                    entry_px = c[i]

        out[i] = pos

    return pd.Series(out, index=D.index, dtype=float).clip(0.0, 1.0)


def range_asymmetry_regime(D, fast_win=20, enter_th=0.45):
    h = D["h"].astype(float).to_numpy()
    l = D["l"].astype(float).to_numpy()
    c = D["c"].astype(float).to_numpy()
    n = len(c)

    dp = np.zeros(n, dtype=float)
    for i in range(n):
        if np.isnan(h[i]) or np.isnan(l[i]) or np.isnan(c[i]):
            dp[i] = np.nan
            continue
        rng = h[i] - l[i]
        clv = (2.0 * c[i] - h[i] - l[i]) / rng if rng > 1e-12 else 0.0
        clv = max(-1.0, min(1.0, clv))
        if i == 0 or np.isnan(c[i - 1]):
            ret_norm = 0.0
        else:
            tr_i = max(rng, abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
            ret_norm = (c[i] - c[i - 1]) / tr_i if tr_i > 1e-12 else 0.0
            ret_norm = max(-1.0, min(1.0, ret_norm))
        dp[i] = 0.5 * clv + 0.5 * ret_norm

    dp_ser = pd.Series(dp, index=D.index, dtype=float)
    fw = int(fast_win)
    mw = 3 * fw
    sw = 6 * fw

    dp_std = dp_ser.rolling(120, min_periods=60).std().clip(lower=0.10)
    t_fast = (dp_ser.ewm(span=fw, adjust=False).mean() / (dp_std * np.sqrt(2.0 / (fw + 1.0)))).to_numpy()
    t_mid = (dp_ser.ewm(span=mw, adjust=False).mean() / (dp_std * np.sqrt(2.0 / (mw + 1.0)))).to_numpy()
    t_slow = (dp_ser.ewm(span=sw, adjust=False).mean() / (dp_std * np.sqrt(2.0 / (sw + 1.0)))).to_numpy()

    out = np.zeros(n, dtype=float)
    state = 0.0
    th = float(enter_th)

    for i in range(n):
        if i < sw or np.isnan(t_fast[i]) or np.isnan(t_mid[i]) or np.isnan(t_slow[i]):
            state = 0.0
            out[i] = 0.0
            continue

        score = (t_fast[i] + t_mid[i] + t_slow[i]) / 3.0
        if state == 0.0:
            if score > th and t_mid[i] > 0.0 and t_slow[i] > -0.20:
                state = 1.0
            elif score > th or (t_fast[i] > th + 0.80 and t_fast[i] > t_mid[i]):
                state = 0.55
        elif state < 1.0:
            if score < -0.15 or (t_fast[i] < -1.00 and t_mid[i] < 0.0):
                state = 0.0
            elif score > th and t_mid[i] > 0.0 and t_slow[i] > -0.20:
                state = 1.0
        else:
            if score < -0.15 or (t_fast[i] < -1.00 and t_mid[i] < 0.0):
                state = 0.0
            elif score < 0.15 * th or t_fast[i] < -0.50:
                state = 0.55

        out[i] = state

    return pd.Series(out, index=D.index, dtype=float).clip(0.0, 1.0)


def drawdown_rank_vol_parity(D, dd_cap=0.09, vol_cut=0.75):
    h = D["h"].astype(float)
    l = D["l"].astype(float)
    c = D["c"].astype(float)
    log_c = np.log(c.clip(lower=1e-12))

    horizons = (15, 30, 60, 100, 150)
    r_map = {L: log_c.diff(L) for L in horizons}
    breadth = pd.concat([(r_map[L] > 0.0).astype(float) for L in horizons], axis=1).mean(axis=1)
    base = (breadth / 0.75).clip(0.0, 1.0)

    peak_126 = c.rolling(126, min_periods=60).max()
    dd = (1.0 - c / peak_126.clip(lower=1e-12)).clip(lower=0.0)

    hl_sq = np.log((h / l.clip(lower=1e-12)).clip(lower=1.0)) ** 2
    pvol = np.sqrt((252.0 / (4.0 * np.log(2.0))) * hl_sq.rolling(20, min_periods=10).mean())
    vol_rk = pvol.rolling(252, min_periods=60).apply(lambda x: float(np.mean(x <= x[-1])), raw=True)
    vol_falling = pvol < pvol.ewm(span=10, adjust=False).mean()

    rebound_ok = vol_falling & (r_map[15] > 0.0) & (r_map[30] > 0.0)
    in_dd = dd > float(dd_cap)

    w = base.copy()
    w = w.where(~(in_dd & ~rebound_ok), np.where(breadth >= 0.60, 0.50 * base, 0.0))
    w = w.where(~(in_dd & rebound_ok), np.maximum(base, 0.60))

    denom = max(1e-6, 1.0 - float(vol_cut))
    excess = ((vol_rk - float(vol_cut)) / denom).clip(0.0, 1.0)
    vol_damp = np.where(vol_falling, 1.0, 1.0 - 0.75 * excess)
    w = (w * vol_damp).fillna(0.0).ewm(span=3, adjust=False).mean()

    ready = r_map[150].notna() & vol_rk.notna() & peak_126.notna()
    return w.where(ready, 0.0).fillna(0.0).clip(0.0, 1.0)


def vol_adaptive_obv_trend(D, base_span=100, band=0.02):
    c_ser = D["c"].astype(float)
    v_ser = D["v"].astype(float).fillna(0.0).clip(lower=0.0)
    log_c = np.log(c_ser.clip(lower=1e-12))
    ret = log_c.diff()

    v15 = ret.rolling(15, min_periods=10).std()
    v120 = ret.rolling(120, min_periods=60).std()
    vr = (v15 / v120.clip(lower=1e-8)).clip(0.5, 2.0).fillna(1.0).to_numpy()

    signed_v = pd.Series(
        np.where(ret > 0.0, v_ser, np.where(ret < 0.0, -v_ser, 0.0)),
        index=D.index,
        dtype=float,
    )
    vol_sum = v_ser.rolling(20, min_periods=10).sum()
    vol_bal = (
        signed_v.rolling(20, min_periods=10).sum() / vol_sum.replace(0.0, np.nan)
    ).fillna(0.0).clip(-1.0, 1.0).to_numpy()

    c = c_ser.to_numpy()
    v120_arr = v120.to_numpy()
    n = len(c)

    vema_fast = np.full(n, np.nan, dtype=float)
    vema_slow = np.full(n, np.nan, dtype=float)
    bs = float(base_span)
    for i in range(n):
        if np.isnan(c[i]):
            if i > 0:
                vema_fast[i] = vema_fast[i - 1]
                vema_slow[i] = vema_slow[i - 1]
            continue
        if i == 0 or np.isnan(vema_slow[i - 1]):
            vema_fast[i] = c[i]
            vema_slow[i] = c[i]
        else:
            sp_s = max(20.0, bs / vr[i])
            sp_f = max(8.0, 0.35 * bs / vr[i])
            a_s = 2.0 / (sp_s + 1.0)
            a_f = 2.0 / (sp_f + 1.0)
            vema_slow[i] = vema_slow[i - 1] + a_s * (c[i] - vema_slow[i - 1])
            vema_fast[i] = vema_fast[i - 1] + a_f * (c[i] - vema_fast[i - 1])

    warmup = max(int(base_span), 120)
    out = np.zeros(n, dtype=float)
    pos = 0.0
    b = float(band)

    for i in range(n):
        if i < warmup or np.isnan(c[i]) or np.isnan(v120_arr[i]) or np.isnan(vema_slow[i]):
            pos = 0.0
            out[i] = 0.0
            continue

        slow_rising = vema_slow[i] > vema_slow[i - 10]
        if pos == 0.0:
            if c[i] > vema_slow[i] * (1.0 + b) and c[i] > vema_fast[i]:
                pos = 1.0 if slow_rising else 0.60
            elif c[i] > vema_fast[i] * (1.0 + 0.5 * b) and vol_bal[i] > 0.15 and c[i] > c[i - 10]:
                pos = 0.60
        elif pos < 1.0:
            if c[i] < vema_fast[i] * (1.0 - b):
                pos = 0.0
            elif c[i] > vema_slow[i] * (1.0 + b) and slow_rising:
                pos = 1.0
        else:
            if c[i] < vema_slow[i] * (1.0 - b) and c[i] < vema_fast[i]:
                pos = 0.0
            elif c[i] < vema_fast[i] * (1.0 - b) and not slow_rising:
                pos = 0.60

        out[i] = pos

    return pd.Series(out, index=D.index, dtype=float).clip(0.0, 1.0)


CANDIDATES = [
    {
        "name": "multi_sortino_vol_ramp",
        "fn": multi_sortino_vol_ramp,
        "default": {"base_win": 90, "dv_ratio": 1.50},
        "grid": [
            {"base_win": bw, "dv_ratio": dr}
            for bw in (60, 90, 120)
            for dr in (1.25, 1.50, 1.75)
        ],
        "why": "4개 기간 하방 준편차 정규화 추세로 단일 기간·시장 수준 의존(문제 3·4)을 없애고 하방 변동성 비율 감쇠와 수축기 단기 추진력으로 계단식 하락(문제 1)을 피하며 V자 반등(문제 2)에 빠르게 진입한다.",
        "source": "Sortino & Price (1994); Baltas & Kosowski (2015); Moreira & Muir (2017)",
    },
    {
        "name": "adaptive_er_channel_lock",
        "fn": adaptive_er_channel_lock,
        "default": {"lookback": 80, "atr_mult": 3.0},
        "grid": [
            {"lookback": lb, "atr_mult": am}
            for lb in (60, 80, 100)
            for am in (2.5, 3.0, 3.5)
        ],
        "why": "3중 기간 무차원 고저 채널로 단일 기간·시장 수준 의존(문제 3·4)을 줄이고 ATR 트레일링 스탑과 15일 쿨다운으로 계단식 하락 휩쏘(문제 1)를 막되 Kaufman ER 고점 돌파 시 쿨다운을 해제해 V자 반등(문제 2)을 포착한다.",
        "source": "Kaufman (1995); Le Beau (1999) Chandelier Exit; Kaminski & Lo (2014)",
    },
    {
        "name": "range_asymmetry_regime",
        "fn": range_asymmetry_regime,
        "default": {"fast_win": 20, "enter_th": 0.45},
        "grid": [
            {"fast_win": fw, "enter_th": et}
            for fw in (15, 20, 25)
            for et in (0.25, 0.45, 0.65)
        ],
        "why": "일중 종가위치값과 TR 정규화 수익률의 3중 기간 방향 압력 t-통계량으로 단일 기간·시장 수준 의존(문제 3·4)을 피하고 히스테리시스 상태로 계단식 반등 함정(문제 1)을 거르면서 단기 매수 압력 급증 시 V자 반등(문제 2)에 선제 진입한다.",
        "source": "Chaikin (1980s) Close Location Value; Wilder (1978); Baltas & Kosowski (2020)",
    },
    {
        "name": "drawdown_rank_vol_parity",
        "fn": drawdown_rank_vol_parity,
        "default": {"dd_cap": 0.09, "vol_cut": 0.75},
        "grid": [
            {"dd_cap": dc, "vol_cut": vc}
            for dc in (0.06, 0.09, 0.12)
            for vc in (0.65, 0.75, 0.85)
        ],
        "why": "5개 기간 TSMOM 확산도와 252일 Parkinson 변동성 백분위로 단일 기간·시장 수준 의존(문제 3·4)을 제거하고 낙폭 국면 비중 제한으로 계단식 하락(문제 1)을 방어하되 변동성 수축과 단기 반등 확인 시 즉시 상한을 풀어 V자 반등(문제 2)을 추종한다.",
        "source": "Moskowitz, Ooi & Pedersen (2012); Parkinson (1980); George & Hwang (2004)",
    },
    {
        "name": "vol_adaptive_obv_trend",
        "fn": vol_adaptive_obv_trend,
        "default": {"base_span": 100, "band": 0.02},
        "grid": [
            {"base_span": bs, "band": bd}
            for bs in (70, 100, 130)
            for bd in (0.01, 0.02, 0.03)
        ],
        "why": "변동성 비율로 기간이 조절되는 이중 적응형 EMA로 단일 이평·시장 의존(문제 3·4)을 피하고 느린 선 기울기와 히스테리시스 밴드로 계단식 하락 반등(문제 1)을 차단하며 20일 거래량 매수 우위 확인 시 V자 반등(문제 2)에 조기 진입한다.",
        "source": "Chande (1992) VIDYA; Blume, Easley & O'Hara (1994); Zakamulin (2017)",
    },
]
