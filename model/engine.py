"""S4 체결 엔진: 어제 장 마감에 정한 목표 비중을 오늘 시가에 맞춘다 (S3-5).

mode   change  = 목표가 바뀐 날만 거래 (목표 1이면 남는 현금으로 분배금 재투자. backtest.run과 같음)
       kappa   = 매일 |목표 − 현재| ÷ 목표 > κ면 맞춤. 보유 0에서 처음 사거나 목표 0이면 항상 거래 (scan2 run_w와 같음)
       monthly = 월말 결정 다음 날마다 목표에 정확히 맞춤
cost   비용 배수 (1 = 수수료 0.015% + 슬리피지 5원, 2 = 둘 다 2배)
delay  주문 추가 지연 일수 (1 = 결정 후 이틀째 시가)
stop   장중 급락 커트 비율 (예 0.04). 시가 체결 뒤 그날 저가가 전날 종가×(1−stop) 이하이면 보유 전부를
       min(시가, 전날 종가×(1−stop))에 판다(슬리피지·수수료 동일). 다음 날 시가에 그날 목표로 다시 맞춘다.
비용·분배금·1주 단위는 backtest.py와 같다.
"""
import numpy as np
import pandas as pd

import backtest as bt
from strategies import KAPPA, month_end


def run(px, div, D, start, end, target, mode="change", cost=1, delay=0, kappa=KAPPA, bond=None, stop=None):
    """target: 날짜별 목표 Series 또는 정책 객체(start(), (날짜, 종가 평가액, D) → 다음 목표).
    bond: None이면 남는 돈은 현금. DataFrame(ret = 채권 하루 총수익, cost = 채권 1원 사고팔 때 비용률)이면 남는 돈을 채권에 둔다.
    돌려주는 것: 날짜별 (평가금액, 비중), 요약 {거래횟수, 총거래비용}"""
    fee, tick = bt.FEE * cost, bt.TICK * cost
    idx = px.loc[start:end].index
    first = px.index.get_loc(idx[0])
    O, C, DIV = px["open"].to_numpy(), px["close"].to_numpy(), div.to_numpy()
    L = px["low"].to_numpy() if stop else None
    n_stop = 0
    me = month_end(px.index).to_numpy()
    policy = not isinstance(target, pd.Series)
    if policy:
        decided = [target.start()] * (delay + 1)  # 시작 전 결정 = 정책의 시작 비중
    else:
        w = target.reindex(px.index).fillna(0).to_numpy()
    cash, sh, n_trades, paid, rows = float(bt.CAPITAL), 0, 0, 0.0, []
    BR = bond["ret"].reindex(px.index).fillna(0).to_numpy() if bond is not None else None
    BC = bond["cost"].reindex(px.index).ffill().bfill().to_numpy() * cost if bond is not None else None
    if bond is not None:  # 시작 자금으로 채권을 산다
        paid += cash * BC[first]
        cash *= 1 - BC[first]
    prev_tw, n_sig = None, 0

    def trade(k, price_sign):
        nonlocal cash, sh, n_trades, paid
        p = o + price_sign * tick
        if k > 0:
            out = k * p * (1 + fee)
            cash -= out * (1 + bc)  # 주식 살 돈만큼 채권을 판다
            paid += out * bc
            sh += k
        else:
            inn = -k * p * (1 - fee)
            cash += inn * (1 - bc)  # 판 돈으로 채권을 산다
            paid += inn * bc
            sh += k
        n_trades += 1
        paid += abs(k) * (tick + p * fee)

    for j, t in enumerate(idx):
        i = first + j
        if sh and DIV[i]:
            cash += sh * DIV[i]
        tw = decided[j] if policy else w[i - 1 - delay]
        o = O[i]
        bc = BC[i] if bond is not None else 0.0
        buyf = (o + tick) * (1 + fee) * (1 + bc)
        eq_o = cash + sh * o
        cur = sh * o / eq_o
        reinvest = tw >= 1 and cash >= buyf  # 목표 100%면 분배금 현금을 바로 다시 산다
        if mode == "change":
            go = tw != prev_tw or reinvest
        elif mode == "kappa":
            go = (tw <= 0 and sh > 0) or (tw > 0 and (sh == 0 or abs(tw - cur) / tw > kappa))
        else:  # monthly
            go = tw != prev_tw or me[i - 1 - delay] or reinvest
        if go:
            if tw <= 0:
                if sh:
                    trade(-sh, -1)
            else:
                n = int(tw * eq_o // o) if tw < 1 else sh + int(cash // buyf)
                if n > sh:
                    k = min(n - sh, int(cash // buyf))
                    if k > 0:
                        trade(k, +1)
                elif n < sh:
                    trade(n - sh, -1)
        n_sig += prev_tw is not None and tw != prev_tw  # 계획서의 '거래횟수' = 목표가 바뀐 횟수
        prev_tw = tw
        if stop and sh and i > 0 and L[i] <= C[i - 1] * (1 - stop):
            o = min(O[i], C[i - 1] * (1 - stop))  # 커트 체결가 (trade가 o를 체결가로 씀)
            trade(-sh, -1)
            n_stop += 1
            prev_tw = None  # 다음 날 시가에 목표로 다시 맞추게 함
        assert cash >= -1e-6, f"{t.date()} 현금 음수"
        if bond is not None:
            cash *= 1 + BR[i]  # shortcut: 채권 하루 수익을 종가→종가로 남은 돈 전체에 붙임(시가 매매분의 반나절 차이 무시). 채권 하루 변동이 0.1% 수준이라 영향 작음
        v = cash + sh * C[i]
        rows.append((t, v, sh * C[i] / v))
        if policy:
            decided.append(target(t, v, D))
    eq = pd.DataFrame(rows, columns=["date", "평가금액", "비중"]).set_index("date")
    return eq, {"거래횟수": n_trades, "신호변경": n_sig, "총거래비용": paid, "커트": n_stop}


def metrics(eq, info):
    v = eq["평가금액"]
    years = (v.index[-1] - v.index[0]).days / 365.25
    cagr = (v.iloc[-1] / bt.CAPITAL) ** (1 / years) - 1
    mdd = (v / v.cummax() - 1).min()
    r = v.pct_change().dropna()
    dn = np.sqrt((r.clip(upper=0) ** 2).mean())
    return {"누적수익률": v.iloc[-1] / bt.CAPITAL - 1, "CAGR": cagr, "MDD": mdd,
            "Calmar": cagr / abs(mdd) if mdd < 0 else np.nan,
            "Sharpe": r.mean() / r.std() * np.sqrt(252) if r.std() > 0 else np.nan,
            "Sortino": r.mean() / dn * np.sqrt(252) if dn > 0 else np.nan,
            "신호변경": info["신호변경"], "체결횟수": info["거래횟수"], "총거래비용": info["총거래비용"],
            "평균 시장노출": eq["비중"].mean(), "최종자산": v.iloc[-1]}
