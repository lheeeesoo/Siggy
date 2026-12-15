"""상승장/하락장 스위치 + 하락장 사다리 매수 전략 백테스트 (2026-12-02). 요청 조건은 NOTES.md.
비교: 사다리 t2 = 22 / 24 / 26, 스위치만(하락장 0%), 계속 보유. 2014-01-02 – 2023-12-28.
실행: model 폴더에서 python -X utf8 runs/20261202_사다리/ladder.py"""
import contextlib
import io
import runpy
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).parent
with contextlib.redirect_stdout(io.StringIO()):
    ns = runpy.run_path(str(HERE.parents[0] / "20261202_팀장전략/sim.py"), run_name="ladder")  # 같은 데이터·지표 계산기
metrics, simulate01, END, bt, CAP = ns["metrics"], ns["simulate"], ns["END"], ns["bt"], ns["CAP"]
START = "2014-01-02"
LEVELS = [0.0, 0.10, 0.30, 0.70]


def sma(s, n):
    return s.rolling(n).mean()  # n일 미만이면 NaN


def targets(close, t2=0.24, ladder=True, l1=0.12, l3=0.36, n_mid=125, n_s=30, n_l=200, *, decision_day=False):
    """기본은 다음 거래일 적용 비중, decision_day=True이면 종가로 계산한 당일 결정 비중."""
    s30, s125, s200 = sma(close, n_s), sma(close, n_mid), sma(close, n_l)  # 기본값 = 요청값, 민감도 점검용으로만 바꿈
    on = (close > s125) & (s30 > s200) & s125.notna() & s200.notna()
    nan = s30.isna() | s125.isna() | s200.isna()
    c = close.to_numpy()
    idx = close.index
    i0 = idx.searchsorted(pd.Timestamp(START))
    w = np.zeros(len(c))
    stage, peak = 0, np.nan
    for s in range(len(c)):
        if s >= i0:  # 고점은 2014-01-02부터의 종가만
            peak = c[s] if np.isnan(peak) else max(peak, c[s])
        dd = c[s] / peak - 1 if not np.isnan(peak) else np.nan
        if nan.iloc[s]:
            w[s], stage = 0.0, 0
        elif on.iloc[s]:
            w[s], stage = 1.0, 0
        elif not ladder or np.isnan(dd) or dd >= 0:
            w[s], stage = 0.0, (0 if (np.isnan(dd) or dd >= 0) else stage)
        else:
            lvl = 3 if dd <= -l3 else 2 if dd <= -t2 else 1 if dd <= -l1 else 0
            stage = max(stage, lvl)
            w[s] = LEVELS[stage]
    decided = pd.Series(w, index=idx)
    return decided if decision_day else decided.shift(1).fillna(0.0)


def simulate(O, C, w, div, start=START, fee=0.0005, slip=0.0005, pay_lag=2):
    """목표 비중이 바뀐 날만 시가에 리밸런싱(정수 주식). 분배금: 분배락 직전 보유분을 지급일(분배락+pay_lag 거래일)에 받고,
    다음 거래일 목표가 0보다 크면 그 금액만큼 추가 매수.
    shortcut: 지급일 자료가 없어 분배락 2거래일 뒤를 지급일로 둠, 자료가 생기면 바꾼다."""
    idx = O.loc[start:].index
    o, c = O.loc[idx].to_numpy(), C.loc[idx].to_numpy()
    ww, dv = w.reindex(idx).fillna(0).to_numpy(), div.reindex(idx).fillna(0).to_numpy()
    cash, sh, cost, trades, pend, reinv = float(CAP), 0, 0.0, 0, {}, {}
    eq, expo = np.empty(len(idx)), np.empty(len(idx))
    prev = 0.0
    for i in range(len(idx)):
        if dv[i] > 0 and sh > 0:
            j = min(i + pay_lag, len(idx) - 1)
            pend[j] = pend.get(j, 0.0) + sh * dv[i]
        pb, ps = o[i] * (1 + slip), o[i] * (1 - slip)
        if ww[i] != prev:  # 목표가 바뀐 날만 리밸런싱
            want = int((cash + sh * o[i]) * ww[i] // (pb * (1 + fee))) if ww[i] < 1 else sh + int(cash // (pb * (1 + fee)))
            if ww[i] <= 0:
                want = 0
            if want > sh:
                n = min(want - sh, int(cash // (pb * (1 + fee))))
                if n > 0:
                    cash -= n * pb * (1 + fee); cost += n * (pb - o[i]) + n * pb * fee; sh += n; trades += 1
            elif want < sh:
                n = sh - want
                cash += n * ps * (1 - fee); cost += n * (o[i] - ps) + n * ps * fee; sh -= n; trades += 1
        elif i in reinv and ww[i] > 0:  # 분배금 재투자
            n = int((cash if ww[i] >= 1 else min(reinv[i], cash)) // (pb * (1 + fee)))  # 100%면 남은 현금 전부(이전 계산기와 같게)
            if n > 0:
                cash -= n * pb * (1 + fee); cost += n * (pb - o[i]) + n * pb * fee; sh += n; trades += 1
        prev = ww[i]
        if i in pend:
            amt = pend.pop(i); cash += amt; reinv[i + 1] = reinv.get(i + 1, 0.0) + amt
        eq[i] = cash + sh * c[i] + sum(pend.values())
        expo[i] = sh * c[i] / eq[i]
    return pd.DataFrame({"평가금액": eq, "비중": expo}, index=idx), {"체결횟수": trades, "총거래비용": cost}


# ── 데이터 (2023-12-28 이후 잘라냄) ──
px, adj, div = bt.load()
px, adj, div = px.loc[:END], adj.loc[:END], div.loc[:END]
O, C = px["open"], px["close"]

# ── 검사 1: 0/1 비중이면 이전 계산기(sim.py)와 같은 결과 ──
A01 = ns["A"]
e_new, _ = simulate(O, C, A01, div)
e_old, _ = simulate01(O, C, A01, div)
assert np.allclose(e_new["평가금액"].to_numpy(), e_old["평가금액"].to_numpy(), rtol=1e-9), "0/1 경우 이전 계산기와 다름"
# ── 검사 2: 손으로 만든 사다리 예시 ──
ix = pd.bdate_range("2014-01-02", periods=8)
cc = pd.Series([100, 90, 87, 80, 70, 62, 75, 101.0], ix)
on_f = pd.Series(False, ix)
s0, peak, ws = 0, np.nan, []
for v in cc:  # 스위치 OFF에서 사다리만 손으로 따라감: dd = −10%, −13%, −20%, −30%, −38%, −25%, +1%
    peak = v if np.isnan(peak) else max(peak, v)
    dd = v / peak - 1
    if dd >= 0:
        s0 = 0
    else:
        s0 = max(s0, 3 if dd <= -0.36 else 2 if dd <= -0.24 else 1 if dd <= -0.12 else 0)
    ws.append(LEVELS[s0] if dd < 0 else 0.0)
assert ws == [0.0, 0.0, 0.1, 0.1, 0.3, 0.7, 0.7, 0.0], ws
# ── 검사 3: 미래 정보 없음 (2019년 말에서 잘라도 그때까지 목표 비중이 같아야) ──
assert targets(C.loc[:"2019-12-30"]).equals(targets(C).loc[:"2019-12-30"])

RUNS = {"사다리 t2=22": targets(C, 0.22), "사다리 t2=24 (기본)": targets(C, 0.24), "사다리 t2=26": targets(C, 0.26),
        "스위치만 (하락장 0%)": targets(C, ladder=False), "계속 보유": pd.Series(1.0, index=C.index)}
res, curves = {}, {}
for k, w in RUNS.items():
    eq, info = simulate(O, C, w, div)
    res[k] = metrics(eq, info)
    m2 = metrics(*simulate(O, C, w, div, fee=0.001, slip=0.001))
    res[k]["비용 2배 CAGR"], res[k]["비용 2배 MDD"] = m2["CAGR"], m2["MDD"]
    v = eq["평가금액"]
    mid = v.loc[:"2018"].iloc[-1]
    res[k]["앞절반"] = (mid / CAP) ** (252 / len(v.loc[:"2018"])) - 1
    res[k]["뒤절반"] = (v.iloc[-1] / mid) ** (252 / len(v.loc["2019":])) - 1
    wd = w.loc[START:]
    res[k]["상승장 비율"] = (wd == 1).mean()
    res[k]["사다리 보유일"] = int(((wd > 0) & (wd < 1)).sum())
    curves[k] = v
assert abs(res["계속 보유"]["CAGR"] - 0.0499) < 0.002
R = pd.DataFrame(res).T
Y = pd.DataFrame(curves).resample("YE").last()
Y = Y.pct_change().fillna(Y / CAP - 1)
Y.index = Y.index.year
R.to_csv(HERE / "results.csv", encoding="utf-8-sig")
Y.to_csv(HERE / "yearly.csv", encoding="utf-8-sig")
pd.DataFrame(curves).to_csv(HERE / "equity_daily.csv", encoding="utf-8-sig")
w24 = RUNS["사다리 t2=24 (기본)"].loc[START:]
stages = w24.value_counts().sort_index()
pd.set_option("display.width", 250)
print(R.T.round(4).to_string())
print((Y * 100).round(2).to_string())
print("t2=24 목표 비중별 날짜 수:", stages.to_dict())
dd_mkt = (C.loc[START:] / C.loc[START:].cummax() - 1).min()
print("KODEX 200 원가격 최대 낙폭(2014–2023):", round(dd_mkt, 4))
