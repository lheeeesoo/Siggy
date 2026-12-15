"""하네스 1(100일선 문지기+청산)과 하네스 2(스위치 A·B·B′·C)를 71개 원본에 씌운다. 조건·고르는 규칙은 NOTES.md (돌리기 전에 적음).
실행: model 폴더에서 python -X utf8 runs/20261204_하네스/harness.py"""
import ast
import sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parents[1]))
import numpy as np
import pandas as pd

import backtest as bt
import engine as E
import strategies as st

END = "2023-12-28"
# 사다리 실험의 targets를 그대로 가져온다(파일 실행 없이 함수만).
_src = (HERE.parent / "20261202_사다리" / "ladder.py").read_text(encoding="utf-8")
_ns = {"np": np, "pd": pd, "START": "2014-01-02", "LEVELS": [0.0, 0.10, 0.30, 0.70]}
for node in ast.parse(_src).body:
    if isinstance(node, ast.FunctionDef) and node.name in ("sma", "targets"):
        exec(compile(ast.Module([node], []), "ladder.py", "exec"), _ns)
ladder_targets = _ns["targets"]

HALF = {"TR12", "CH05", "CH06", "CH07", "MR14", "VO02", "VO03", "DD01", "DD02", "CB01", "CB02", "CB03", "CB04", "CB05"}
CONT = {"VO01", "VO04"}


def on_state(sid, w):  # 손절 실험과 같은 켜짐 기준
    if sid in HALF:
        return w >= 0.999
    if sid in CONT:
        return w >= 0.5
    return w > 0


def h1(w, on, above, re):
    """하네스 1. 진입: 원본 켜짐 & 100일선 위 ((나)는 새로 켜진 날만). 청산: 100일선 아래(원본 매도는 무시)."""
    f = np.zeros(len(w))
    held, ent = False, 0.0
    for i in range(len(w)):
        if held and not above[i]:
            held = False
        if not held and above[i] and on[i] and (re == "가" or i == 0 or not on[i - 1]):
            held, ent = True, w[i]
        f[i] = max(w[i], ent) if held else 0.0
    return f


def h2(w, on, sw, lad, kind, re):
    """하네스 2. sw=상승장, lad=사다리 비중(하락장용). (나): 스위치가 바뀐 날 원본이 켜져 있으면 한 번 꺼질 때까지 원본 몫 0."""
    f = np.zeros(len(w))
    armed = True
    for i in range(len(w)):
        if i > 0 and sw[i] != sw[i - 1]:
            armed = not on[i]
        elif not on[i]:
            armed = True
        part = w[i] if (re == "가" or armed) else 0.0
        if kind == "A":
            f[i] = part if sw[i] else 0.0
        elif kind == "B":
            f[i] = part if sw[i] else lad[i]
        elif kind == "B′":
            f[i] = part if sw[i] else max(lad[i], part)
        else:  # C
            f[i] = 1.0 if sw[i] else part
    return f


VARIANTS = [("H1", "가"), ("H1", "나")] + [(k, r) for k in ("A", "B", "B′", "C") for r in ("가", "나")]


def apply(w, on, ctx, kind, re):
    if kind == "H1":
        return h1(w, on, ctx["above"], re)
    return h2(w, on, ctx["sw"], ctx["lad"], kind, re)


def context(D, close_raw, *, decision_day=False):
    c = D.c
    above = (c > c.rolling(100).mean()).to_numpy()
    s30, s125, s200 = (close_raw.rolling(n).mean() for n in (30, 125, 200))
    sw = ((close_raw > s125) & (s30 > s200) & s125.notna() & s200.notna()).to_numpy()
    ladder = ladder_targets(close_raw, decision_day=decision_day)
    # 기존 실험은 보관된 체결일 배열을 사용했다. 서비스는 오늘 종가의 결정값까지 사용한다.
    lad = (ladder if decision_day else ladder.shift(-1).fillna(0.0)).to_numpy()
    lad = np.where(sw, 0.0, lad)
    return {"above": above, "sw": sw, "lad": lad}


if __name__ == "__main__":
    px, adj, div, D = st.load_data()
    px, adj, div, D = px.loc[:END], adj.loc[:END], div.loc[:END], D.loc[:END]
    idx = px.index
    D = D.reindex(idx)
    ctx = context(D, px["close"])
    ones = np.ones(len(idx))
    on1 = ones > 0

    # ── 검사 1–3: 원본 "항상 100%" ──
    assert np.array_equal(h1(ones, on1, ctx["above"], "가"), ctx["above"].astype(float)), "검사1"
    lad_full = ladder_targets(px["close"]).shift(-1).fillna(0.0).to_numpy()
    assert np.allclose(h2(ones, on1, ctx["sw"], ctx["lad"], "B", "가")[:-1], lad_full[:-1]), "검사2"
    assert np.array_equal(h2(ones, on1, ctx["sw"], ctx["lad"], "A", "가"), ctx["sw"].astype(float)), "검사3"
    # ── 검사 4: 손으로 만든 예시 ──
    sw_ = np.array([1, 0, 0, 1, 1, 1], bool)
    w_ = np.array([1, 1, 1, 1, 0, 1.0])
    z = np.zeros(6)
    ex = {("A", "가"): [1, 0, 0, 1, 0, 1], ("A", "나"): [1, 0, 0, 0, 0, 1], ("C", "가"): [1, 1, 1, 1, 1, 1], ("C", "나"): [1, 0, 0, 1, 1, 1]}
    for (k, r), want in ex.items():
        assert h2(w_, w_ > 0, sw_, z, k, r).tolist() == want, (k, r)
    w7 = np.array([1, 1, 1, 1, 0, 0, 1.0])
    ab7 = np.array([1, 0, 1, 1, 1, 1, 1], bool)
    assert h1(w7, w7 > 0, ab7, "가").tolist() == [1, 0, 1, 1, 1, 1, 1]
    assert h1(w7, w7 > 0, ab7, "나").tolist() == [1, 0, 0, 0, 0, 0, 1]
    # ── 검사 5: 미래 정보 없음 ──
    cut = "2019-12-30"
    n = idx.get_loc(pd.Timestamp(cut)) + 1
    ctx_c = context(D.loc[:cut], px["close"].loc[:cut])
    w_t = st.S["TR03"][1](D).reindex(idx).fillna(0.0)
    w_c = st.S["TR03"][1](D.loc[:cut]).reindex(idx[:n]).fillna(0.0)
    for k, r in VARIANTS:
        a = apply(w_t.to_numpy(), on_state("TR03", w_t).to_numpy(), ctx, k, r)[:n]
        b = apply(w_c.to_numpy(), on_state("TR03", w_c).to_numpy(), ctx_c, k, r)
        assert np.allclose(a, b), ("검사5", k, r)
    print("검사 1–5 통과")

    # ── 본 실험 ──
    run = lambda tgt, mode, **kw: E.run(px, div, D, "2014", "2023", pd.Series(tgt, index=idx), mode, **kw)
    bh_eq, bh_info = E.run(px, div, D, "2014", "2023", bt.hold_all(adj), "change")
    bh = E.metrics(bh_eq, bh_info)
    BASE = {"계속 보유": None, "100일선 단독": ctx["above"].astype(float), "스위치 단독": ctx["sw"].astype(float),
            "전략 2 단독": h2(ones, on1, ctx["sw"], ctx["lad"], "B", "가")}
    base_rows, base_eq = [], {}
    for k, t in BASE.items():
        eq, info = (bh_eq, bh_info) if t is None else run(t, "change")
        base_rows.append({"이름": k, **E.metrics(eq, info)})
        base_eq[k] = eq["평가금액"]
    B = pd.DataFrame(base_rows).set_index("이름")
    B.to_csv(HERE / "baselines.csv", encoding="utf-8-sig")

    IDS = [s for s in st.S if s not in st.POLICY]
    W, ON, MODE, rows = {}, {}, {}, []
    for sid in IDS:
        name, fn, mode = st.S[sid]
        MODE[sid] = "change" if mode == "monthly" else mode
        w = fn(D).reindex(idx).fillna(0.0)
        W[sid], ON[sid] = w.to_numpy(), on_state(sid, w).to_numpy()
        rows.append({"전략_ID": sid, "전략명": name, "판": "원본", **E.metrics(*run(W[sid], MODE[sid]))})
        for k, r in VARIANTS:
            f = apply(W[sid], ON[sid], ctx, k, r)
            rows.append({"전략_ID": sid, "전략명": name, "판": f"{k}-{r}", **E.metrics(*run(f, MODE[sid]))})
    R = pd.DataFrame(rows)
    R["두 목표"] = (R["MDD"] >= -0.15) & (R["CAGR"] > bh["CAGR"] + 1e-9)
    ref = {"H1": B.loc["100일선 단독", "Calmar"]}
    ref.update({k: B.loc["전략 2 단독", "Calmar"] for k in ("A", "B", "B′", "C")})
    R["기준 Calmar"] = R["판"].map(lambda p: ref.get(p.split("-")[0], np.nan))
    R["기준 넘음"] = R["Calmar"] > R["기준 Calmar"]
    base = R[R["판"] == "원본"].set_index("전략_ID")
    R["Calmar 변화"] = R["Calmar"] - R["전략_ID"].map(base["Calmar"])
    R.to_csv(HERE / "results.csv", index=False, encoding="utf-8-sig")
    S = R.groupby("판", sort=False).agg(
        Calmar_오름=("Calmar 변화", lambda s: int((s > 1e-9).sum())), 두_목표=("두 목표", "sum"), 기준_넘음=("기준 넘음", "sum"),
        두목표_및_기준=("두 목표", lambda s: int((s & R.loc[s.index, "기준 넘음"]).sum())),
        CAGR_중간=("CAGR", "median"), MDD_중간=("MDD", "median"), Calmar_중간=("Calmar", "median"), 노출_중간=("평균 시장노출", "median"), 체결_중간=("체결횟수", "median"))
    S.to_csv(HERE / "summary.csv", encoding="utf-8-sig")
    # (가) vs (나): 같은 방식끼리 Calmar 비교
    P = R[R["판"] != "원본"].assign(방식=lambda x: x["판"].str.split("-").str[0], 재진입=lambda x: x["판"].str.split("-").str[1])
    GN = P.pivot_table(index=["전략_ID", "방식"], columns="재진입", values="Calmar").reset_index()
    GN = GN.groupby("방식", sort=False).apply(lambda g: pd.Series({"가 우세": int((g["가"] > g["나"] + 1e-9).sum()), "나 우세": int((g["나"] > g["가"] + 1e-9).sum())}))
    GN.to_csv(HERE / "ga_na.csv", encoding="utf-8-sig")
    pd.set_option("display.width", 250)
    print(B[["CAGR", "MDD", "Calmar", "Sharpe", "평균 시장노출", "체결횟수"]].round(4).to_string())
    print(S.round(4).to_string())
    print(GN.to_string())

    # ── 1차 통과 후보: 강건성 + 무작위 판 ──
    def half(v):
        mid = v.loc[:"2018"].iloc[-1]
        return (mid / bt.CAPITAL) ** (252 / len(v.loc[:"2018"])) - 1, (v.iloc[-1] / mid) ** (252 / len(v.loc["2019":])) - 1

    def ex2020(v):
        y = v.resample("YE").last()
        y = y.pct_change().fillna(y.iloc[0] / bt.CAPITAL - 1)
        y = y[y.index.year != 2020]
        return (1 + y).prod() ** (1 / len(y)) - 1

    bh_v = bh_eq["평가금액"]
    bh_h, bh_x = half(bh_v), ex2020(bh_v)
    bh2 = E.metrics(*E.run(px, div, D, "2014", "2023", bt.hold_all(adj), "change", cost=2))
    bh3 = E.metrics(*E.run(px, div, D, "2014", "2023", bt.hold_all(adj), "change", delay=1))
    rng = np.random.default_rng(1)
    rob = []
    for _, r in R[R["두 목표"]].iterrows():
        sid, p = r["전략_ID"], r["판"]
        k, re_ = p.split("-") if p != "원본" else (None, None)
        f = W[sid] if p == "원본" else apply(W[sid], ON[sid], ctx, k, re_)
        eq, _ = run(f, MODE[sid])
        a1, b1 = half(eq["평가금액"])
        m2 = E.metrics(*run(f, MODE[sid], cost=2))
        m3 = E.metrics(*run(f, MODE[sid], delay=1))
        rc = []
        for _ in range(200):
            sh = int(rng.integers(1, len(idx)))
            wr = np.roll(W[sid], sh)
            fr = wr if p == "원본" else apply(wr, np.roll(ON[sid], sh), ctx, k, re_)
            rc.append(E.metrics(*run(fr, MODE[sid]))["Calmar"])
        rc = np.array(rc)
        rob.append({"전략_ID": sid, "전략명": r["전략명"], "판": p, "CAGR": r["CAGR"], "MDD": r["MDD"], "Calmar": r["Calmar"], "기준 넘음": r["기준 넘음"],
                    "무작위 백분위": (rc < r["Calmar"]).mean(), "무작위 Calmar 중간": np.median(rc),
                    "비용2배 CAGR": m2["CAGR"], "비용2배 MDD": m2["MDD"], "1일지연 CAGR": m3["CAGR"], "1일지연 MDD": m3["MDD"],
                    "앞절반": a1, "뒤절반": b1, "2020제외": ex2020(eq["평가금액"]),
                    "비용2배 통과": m2["MDD"] >= -0.15 and m2["CAGR"] > bh2["CAGR"], "1일지연 통과": m3["MDD"] >= -0.15 and m3["CAGR"] > bh3["CAGR"],
                    "절반 통과": a1 > bh_h[0] and b1 > bh_h[1], "2020제외 통과": ex2020(eq["평가금액"]) > bh_x})
    RB = pd.DataFrame(rob)
    if len(RB):
        RB["무작위 통과"] = RB["무작위 백분위"] >= 0.95
        RB["모두 통과"] = RB[["기준 넘음", "무작위 통과", "비용2배 통과", "1일지연 통과", "절반 통과", "2020제외 통과"]].all(axis=1)
        RB = RB.sort_values("Calmar", ascending=False)
    RB.to_csv(HERE / "candidates.csv", index=False, encoding="utf-8-sig")
    print("보유: 앞/뒤 절반", [round(x, 4) for x in bh_h], "2020제외", round(bh_x, 4), "비용2배", round(bh2["CAGR"], 4), "1일지연", round(bh3["CAGR"], 4))
    print(RB.round(3).to_string(index=False))
