"""백테스트: 오리지널 봇(4 터틀, 2026-11-18 확정)과 처음 후보 3개(A·B·C), KODEX 200 계속 보유를 같은 조건으로 비교한다.

실행: python backtest.py            개발 구간 2014–2023
      python backtest.py --test     시험 구간 2024–2025. 전략과 맞춤 조건을 고정한 뒤 한 번만 돌린다
결과: runs/날짜_시각_backtest_구간/ 와 report/실험기록.md 한 줄
규칙과 비용은 report/전략후보.md에 결과를 보기 전에 정해 두었다. 여기서 바꾸면 그 문서의 변경 기록에도 적는다.
"""
import hashlib
import json
import math
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
from price_adjustments import dividends_from_prices

HERE = Path(__file__).parent
RAW = HERE / "data" / "raw"
CAPITAL = 10_000_000
FEE = 0.00015  # 수수료 편도
TICK = 5       # KODEX 200 호가 단위. 슬리피지 편도 1호가


# ---------- 데이터 ----------
def load():
    """(원주가 OHLC, 수정주가 종가, 주당 분배금). 날짜는 둘 다 같아야 한다."""
    adj = pd.read_csv(next(RAW.glob("kis_069500_daily_*.csv")), parse_dates=["date"], index_col="date")
    raw = pd.read_csv(next(RAW.glob("kis_069500_rawprice_*.csv")), parse_dates=["date"], index_col="date")
    assert adj.index.equals(raw.index), "수정주가와 원주가 파일의 거래일이 다름"
    div = dividends_from_prices(raw["close"], adj["close"])
    return raw[["open", "high", "low", "close"]].astype(float), adj["close"].astype(float), div


# ---------- 원본 규칙 (장 마감 뒤 정하는 '다음 날 보유 여부' 0/1) ----------
def faber(c, months=10):
    """월말 종가가 최근 months개월 월말 종가 평균 위면 1. 다음 월말까지 유지."""
    month_end = c.index.to_period("M") != c.index.to_series().shift(-1).dt.to_period("M")
    me = c[month_end]
    return (me > me.rolling(months).mean()).astype(float).where(me.rolling(months).count() == months) \
        .reindex(c.index).ffill().fillna(0)


def rsi2(c, th=10):
    """종가 > 200일 평균이고 RSI(2) < th면 매수, 종가 > 5일 평균이면 매도."""
    d = c.diff()
    w = lambda s: s.ewm(alpha=1 / 2, adjust=False).mean()
    rsi = 100 - 100 / (1 + w(d.clip(lower=0)) / w(-d.clip(upper=0)))
    return machine((c > c.rolling(200).mean()) & (rsi < th), c > c.rolling(5).mean())


def turtle(px, adj, n=20):
    """터틀 시스템 1 (종가 신호): 종가 > 직전 n일 최고가면 매수, 종가 < 직전 n/2일 최저가면 매도.
    고가·저가는 원주가 × (수정 종가 ÷ 원 종가)로 수정주가 단위에 맞춘다."""
    f = adj / px["close"]
    h, l = px["high"] * f, px["low"] * f
    return machine(adj > h.shift(1).rolling(n).max(), adj < l.shift(1).rolling(n // 2).min())


def machine(entry, leave):
    """진입 조건이면 보유 시작, 청산 조건이면 끝. 그 사이는 유지."""
    e, x = entry.to_numpy(), leave.to_numpy()
    hold, out = False, np.zeros(len(e))
    for i in range(len(e)):
        hold = (not x[i]) if hold else bool(e[i])
        out[i] = hold
    return pd.Series(out, index=entry.index)


def hold_all(c):
    return pd.Series(1.0, index=c.index)


# ---------- 체결 ----------
def run(px, div, start, end, target=None, vb_k=None):
    """하루씩 진행한다. target: 장 마감에 정한 다음 날 보유 여부. vb_k: 변동성 돌파의 k (target 대신).
    돌려주는 것: 날짜별 (평가금액, 보유 여부), 거래 목록"""
    cash, sh, trades, rows = float(CAPITAL), 0, [], []
    pos = {t: i for i, t in enumerate(px.index)}
    O, H, L, C = (px[k].to_numpy() for k in ("open", "high", "low", "close"))

    def buy(price, t, why):
        nonlocal cash, sh
        p = price + TICK
        n = int(cash // (p * (1 + FEE)))
        if n > 0:
            cash -= n * p * (1 + FEE)
            sh += n
            trades.append((t, "매수", n, p, why))
        assert cash >= -1e-6

    def sell(price, t, why):
        nonlocal cash, sh
        p = price - TICK
        cash += sh * p * (1 - FEE)
        trades.append((t, "매도", sh, p, why))
        sh = 0

    for t in px.loc[start:end].index:
        i = pos[t]
        if sh and div.iloc[i]:
            cash += sh * div.iloc[i]  # shortcut: 실제 지급은 분배락일 며칠 뒤. 그 사이 현금을 못 쓰는 효과는 무시
        if vb_k is not None:
            if sh:
                sell(O[i], t, "다음 날 시가 청산")
            line = math.ceil((O[i] + vb_k * (H[i - 1] - L[i - 1])) / TICK) * TICK  # 기준선을 호가 단위로 올림
            if H[i] >= line:
                buy(max(O[i], line), t, "돌파")  # 시가부터 기준선 위면 시가에 산다
        else:
            want = target.iloc[i - 1]  # 어제 장 마감에 정한 목표를 오늘 시가에 실행
            if want and cash >= O[i] + TICK:
                buy(O[i], t, "신호 매수" if sh == 0 else "분배금 재투자")
            elif not want and sh:
                sell(O[i], t, "신호 매도")
        rows.append((t, cash + sh * C[i], sh > 0))
    eq = pd.DataFrame(rows, columns=["date", "평가금액", "보유"]).set_index("date")
    return eq, pd.DataFrame(trades, columns=["date", "구분", "수량", "가격", "이유"])


def stats(eq, trades):
    v = eq["평가금액"]
    years = (v.index[-1] - v.index[0]).days / 365.25
    cagr = (v.iloc[-1] / CAPITAL) ** (1 / years) - 1
    mdd = (v / v.cummax() - 1).min()
    return {"최종금액(만원)": round(v.iloc[-1] / 1e4), "누적수익률": v.iloc[-1] / CAPITAL - 1, "연수익률": cagr,
            "MDD": mdd, "칼마": cagr / abs(mdd), "보유일비율": eq["보유"].mean(),
            "매수횟수": int((trades["이유"] == "신호 매수").sum() + (trades["이유"] == "돌파").sum()) if len(trades) else 0,
            "월평균매매": len(trades) / (years * 12)}


STRATS = {  # 이름: (규칙, 원본 값, 주변 값들)
    "A 변동성 돌파": ("vb", 0.5, [0.4, 0.5, 0.6]),
    "B 10개월 이동평균": (faber, 10, [9, 10, 11]),
    "C RSI(2) 되돌림": (rsi2, 10, [5, 10, 15]),
    "4 터틀": (turtle, 20, [15, 20, 25]),  # 오리지널 봇. 전략후보.md 4절
}


def backtest(px, adj, div, start, end, rule, value):
    if rule == "vb":
        return run(px, div, start, end, vb_k=value)
    if rule is turtle:
        return run(px, div, start, end, target=turtle(px, adj, value))
    return run(px, div, start, end, target=rule(adj, value))


def self_check(px, adj, div):
    """① 미래 정보: 데이터를 중간에서 잘라도 그 전날까지의 목표가 같아야 한다
    ② 계속 보유의 연수익률이 수정주가 종가로 계산한 연수익률과 비슷해야 한다 (분배금·비용 처리가 맞다는 뜻)"""
    rules = {"faber": lambda p, a: faber(a, 10), "rsi2": lambda p, a: rsi2(a, 10), "turtle": lambda p, a: turtle(p, a, 20)}
    for name, rule in rules.items():
        full = rule(px, adj)
        for t in adj.index[np.random.default_rng(0).choice(np.arange(300, len(adj) - 5), 8, replace=False)]:
            cut = rule(px.loc[:t], adj.loc[:t])
            assert cut.iloc[:-1].equals(full.loc[:t].iloc[:-1]), f"{name}: {t.date()}에서 미래 정보가 섞임"
    eq, _ = run(px, div, "2014", "2023", target=hold_all(adj))
    a = adj.loc["2014":"2023"]
    years = (a.index[-1] - a.index[0]).days / 365.25
    first_open = px["open"].loc[a.index[0]] * a.iloc[0] / px["close"].loc[a.index[0]]  # 첫날 시가를 수정주가 단위로. 백테스트도 첫날 시가에 산다
    ref = (a.iloc[-1] / first_open) ** (1 / years) - 1
    got = stats(eq, pd.DataFrame(columns=["이유"]))["연수익률"]
    assert abs(got - ref) < 0.003, f"계속 보유 연수익률 {got:.4f}가 수정주가 기준 {ref:.4f}와 0.3%p 넘게 다름"
    return ref, got


def svg_equity(curves, title):
    W, H, L, R, T, B = 680, 380, 70, 150, 48, 40
    cols = ["#888780", "#185FA5", "#993C1D", "#0F6E56", "#7F4FA0"]
    idx = curves.index
    lo, hi = curves.min().min(), curves.max().max()
    X = lambda i: L + i * (W - L - R) / (len(idx) - 1)
    Y = lambda v: T + (hi - v) * (H - T - B) / (hi - lo)
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" '
         f'font-family="\'Malgun Gothic\',sans-serif"><rect width="{W}" height="{H}" fill="#fff"/>',
         f'<text x="{L}" y="26" font-size="16" font-weight="700" fill="#2C2C2A">{title}</text>']
    for v in np.linspace(lo, hi, 5):
        o += [f'<line x1="{L}" y1="{Y(v):.1f}" x2="{W - R}" y2="{Y(v):.1f}" stroke="#E5E3DC"/>',
              f'<text x="{L - 8}" y="{Y(v) + 4:.1f}" font-size="11" fill="#5F5E5A" text-anchor="end">{v / 1e4:,.0f}만</text>']
    for yr in sorted(set(idx.year)):
        i = idx.get_indexer([idx[idx.year == yr][0]])[0]
        o.append(f'<text x="{X(i):.1f}" y="{H - B + 18}" font-size="11" fill="#5F5E5A" text-anchor="middle">{yr}</text>')
    for k, (name, s) in enumerate(curves.items()):
        step = max(1, len(s) // 600)
        pts = " ".join(f"{X(i):.1f},{Y(v):.1f}" for i, v in list(enumerate(s))[::step])
        o.append(f'<polyline points="{pts}" fill="none" stroke="{cols[k]}" stroke-width="1.6"/>')
        o.append(f'<text x="{W - R + 10}" y="{T + 18 * k + 4}" font-size="12" fill="{cols[k]}">— {name}</text>')
    return "\n".join(o + ["</svg>"])


def pct(x):
    return f"{x * 100:+.1f}%" if isinstance(x, float) else str(x)


if __name__ == "__main__":
    test = "--test" in sys.argv
    start, end = ("2024", "2025") if test else ("2014", "2023")
    px, adj, div = load()
    ref, got = self_check(px, adj, div)
    print(f"자체 검사 통과: 미래 정보 없음, 계속 보유 연수익률 {got:.2%} (수정주가 기준 {ref:.2%})")

    out = HERE / "runs" / f"{datetime.now():%Y%m%d_%H%M}_backtest_{start}_{end}"
    out.mkdir(parents=True)

    res, curves, yearly, robust = {}, {}, {}, []
    eq, tr = run(px, div, start, end, target=hold_all(adj))
    res["계속 보유"], curves["계속 보유"] = stats(eq, tr), eq["평가금액"]
    for name, (rule, v0, vals) in STRATS.items():
        for v in vals:
            eq, tr = backtest(px, adj, div, start, end, rule, v)
            s = stats(eq, tr)
            robust.append({"전략": name, "값": v, **s})
            if v == v0:
                res[name], curves[name] = s, eq["평가금액"]
                tr.to_csv(out / f"trades_{name.split()[0]}.csv", index=False, encoding="utf-8-sig")
    curves = pd.DataFrame(curves)
    curves.to_csv(out / "equity.csv", encoding="utf-8-sig")
    yearly = curves.resample("YE").last().pct_change()
    yearly.iloc[0] = curves.resample("YE").last().iloc[0] / CAPITAL - 1
    yearly.index = yearly.index.year
    R = pd.DataFrame(res).T
    RB = pd.DataFrame(robust)
    R.to_csv(out / "results.csv", encoding="utf-8-sig")
    RB.to_csv(out / "robustness.csv", index=False, encoding="utf-8-sig")
    (out / "자산곡선.svg").write_text(svg_equity(curves, f"평가금액 ({start}–{end}, 비용 반영)"), encoding="utf-8")

    fmt = lambda df, cols: "\n".join(
        ["| " + " | ".join([""] + cols) + " |", "|" + "---|" * (len(cols) + 1)]
        + [f"| {i} | " + " | ".join(pct(r[c]) if c in ("누적수익률", "연수익률", "MDD", "보유일비율")
                                    else f"{r[c]:.2f}" if isinstance(r[c], float) else str(r[c]) for c in cols) + " |"
           for i, r in df.iterrows()])
    S = [f"# 백테스트 {start}–{end} ({'시험 구간' if test else '개발 구간'})", "",
         "규칙과 비용은 [전략후보.md](../../report/전략후보.md). 수수료 0.015%, 슬리피지 1호가, 거래세 0%, 1주 단위, 분배금 현금 수령.", "",
         f"자체 검사: 미래 정보 없음. 계속 보유 연수익률 {got:.2%} vs 수정주가 기준 {ref:.2%}", "",
         "## 1. 원본 규칙 성과", "",
         fmt(R, ["최종금액(만원)", "누적수익률", "연수익률", "MDD", "칼마", "보유일비율", "매수횟수", "월평균매매"]), "",
         "![자산 곡선](자산곡선.svg)", "", "## 2. 주변 값 확인 (선택 기준 3)", "",
         fmt(RB.set_index(RB["전략"] + " / " + RB["값"].astype(str)), ["연수익률", "MDD", "칼마", "매수횟수"]), "",
         "## 3. 연도별 수익률", "",
         "| 연도 | " + " | ".join(yearly.columns) + " |", "|" + "---|" * (len(yearly.columns) + 1)]
    S += [f"| {y} | " + " | ".join(pct(float(v)) for v in r) + " |" for y, r in yearly.iterrows()]
    (out / "summary.md").write_text("\n".join(S) + "\n", encoding="utf-8")

    sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()[:16]
    cfg = {"구간": [start, end], "자본": CAPITAL, "수수료": FEE, "슬리피지_원": TICK,
           "backtest_py": sha(Path(__file__)), "가격파일": {p.name: sha(p) for p in sorted(RAW.glob("kis_069500_*.csv"))}}
    (out / "config.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    best = R.drop(index="계속 보유")["칼마"].astype(float).idxmax()
    with (HERE / "report" / "실험기록.md").open("a", encoding="utf-8") as f:
        f.write(f"| [{out.name}](../runs/{out.name}/summary.md) | 오리지널 봇 터틀과 처음 후보 3개 백테스트 ({start}–{end}) | "
                f"`{cfg['가격파일'][next(RAW.glob('kis_069500_rawprice_*.csv')).name][:8]}` | "
                + "; ".join(f"{n} 칼마 {float(r['칼마']):.2f}, MDD {float(r['MDD']):.1%}" for n, r in R.iterrows())
                + f" | 칼마 1위: {best} |\n")
    print(R.to_string())
    print(RB.to_string())
    print(f"결과: {out}")
