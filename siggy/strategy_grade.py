"""C9 등급. 신호 계산과 독립적으로 팀의 고정 평가 자료를 사용한다."""
from math import isfinite

import pandas as pd

from collector import MODEL, align_prev
from public_strategies import engine, krx_sessions, public_specs
from signal_core import TEAM
from strategy_registry import StrategyError, evaluate


PERIODS = ("개발 14–23", "KOSPI 03–13", "24–25", "2026")
# 팀 과최적화 검사 결과. 출처: 20261208_합의필터/NOTES.md.
TEAM_DSR = 0.88
TEAM_PBO = 0.67


def reference_periods():
    from evalr2 import BH, PERIODS as team_periods

    folder = MODEL / "runs" / "20261208_합의필터" / "data"
    volatility = {
        key: pd.read_csv(folder / f"{ticker}.csv", index_col=0, parse_dates=True)["Close"].dropna()
        for key, ticker in (("vix", "VIX"), ("vix3m", "VIX3M"))
    }
    periods = {}
    for name in PERIODS:
        prices, _, dividends, data, start, end, _ = team_periods[name]
        inputs = data.assign(**{key: align_prev(series, data.index) for key, series in volatility.items()})
        periods[name] = (prices, dividends, inputs, start, end, BH[name])
    return periods


def grade(results, *, dsr=None, pbo=None):
    def beats_hold(result):
        if result is None:
            return False
        strategy, hold = result
        return isfinite(strategy["Calmar"]) and strategy["Calmar"] > hold["Calmar"]

    def passes(result):
        return beats_hold(result) and abs(result[0]["MDD"]) <= 0.5 * abs(result[1]["MDD"])

    development = results.get(PERIODS[0])
    if not beats_hold(development):
        return 5
    if not passes(development):
        return 4
    if not all(passes(results.get(name)) for name in PERIODS):
        return 3
    return 1 if dsr is not None and dsr >= 0.95 and pbo is not None and pbo < 0.5 else 2


def assess(spec_for_index, periods, *, dsr=None, pbo=None):
    results = {}
    targets_by_index = {}
    for name, (prices, dividends, data, start, end, hold) in periods.items():
        # KODEX의 세 구간은 입력 이력을 공유한다.
        key = data.index[0], data.index[-1]
        if key not in targets_by_index:
            spec = spec_for_index(data.index)
            try:
                targets_by_index[key] = evaluate(spec, data), spec.exec_mode
            except StrategyError:
                targets_by_index[key] = None
        evaluated = targets_by_index[key]
        if evaluated is None:
            continue
        targets, mode = evaluated
        performance = engine.metrics(*engine.run(prices, dividends, data, start, end, targets, mode))
        results[name] = performance, hold
    return grade(results, dsr=dsr, pbo=pbo), results


def builtin_grades(periods):
    specs = {}
    for _, _, data, _, _, _ in periods.values():
        key = data.index[0], data.index[-1]
        if key not in specs:
            specs[key] = public_specs(krx_sessions(data.index))
    team, _ = assess(lambda _: TEAM, periods, dsr=TEAM_DSR, pbo=TEAM_PBO)
    grades = {"팀": team}
    for sid in next(iter(specs.values())):
        grades[sid], _ = assess(lambda index: specs[index[0], index[-1]][sid], periods)
    return grades
