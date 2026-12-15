"""확정 일봉으로만 실행하는 Siggy 백테스트."""
from dataclasses import dataclass

import numpy as np
import pandas as pd

import collector
from public_strategies import engine
from price_adjustments import dividends_from_prices
from signal_core import TEAM
from signal_harness import ORIGINAL, apply_harness
from strategy_registry import StrategyError, evaluate
from teammate_harness import TEAMMATE, apply_teammate


@dataclass(frozen=True)
class BacktestResult:
    strategy: str
    harness: str
    equity: pd.DataFrame
    performance: dict
    baseline: dict
    latest: pd.Timestamp
    notes: tuple[str, ...]
    original: dict | None = None


def load_history(cutoff):
    prices = collector._read(collector.KODEX)
    if prices is None:
        raise StrategyError("저장된 KODEX 200 일봉이 없습니다. 신호 화면에서 자료를 갱신해 주세요.")
    prices = prices.loc[:cutoff]
    if len(prices) < 3:
        raise StrategyError("평가 전 거래일을 포함한 확정 일봉이 최소 3개 필요합니다.")
    us = collector._read(collector.US)
    us = pd.DataFrame(index=pd.DatetimeIndex([])) if us is None else us
    return prices, collector.build_D(prices, us.reindex(columns=["vix", "vix3m"]))


def run_backtest(prices, data, spec_for_index, start, end, harness=ORIGINAL):
    start, end = pd.Timestamp(start), pd.Timestamp(end)
    index = prices.index
    if not isinstance(index, pd.DatetimeIndex) or index.hasnans or not index.is_unique or not index.is_monotonic_increasing:
        raise StrategyError("확정 일봉의 거래일이 중복되었거나 시간순이 아닙니다.")
    if not index.equals(data.index) or len(index) < 3:
        raise StrategyError("가격과 전략 자료의 거래일이 다르거나 자료가 부족합니다.")
    if pd.isna(start) or pd.isna(end) or start > end:
        raise StrategyError("시작일과 종료일을 확인해 주세요.")
    if start < index[0] or end > index[-1]:
        raise StrategyError("저장된 확정 일봉의 날짜 범위 안에서 선택해 주세요.")
    first = index.searchsorted(start, side="left")
    stop = index.searchsorted(end, side="right")
    if first == 0:
        raise StrategyError("첫 체결에 사용할 전일 자료가 필요합니다. 두 번째 거래일 이후로 선택해 주세요.")
    if stop - first < 2:
        raise StrategyError("평가할 거래일이 최소 2일 필요합니다.")

    history = prices.iloc[:stop]
    inputs = data.iloc[:stop]
    required = history[["open", "close", "adj_close"]].to_numpy(dtype=float)
    if not np.isfinite(required).all() or (required <= 0).any():
        raise StrategyError("원주가 또는 수정주가가 누락되었거나 잘못되었습니다.")
    spec = spec_for_index(inputs.index)
    notes = []
    required_inputs = sorted(spec.needs - {"vix", "vix3m"})
    if required_inputs:
        candles = inputs.reindex(columns=required_inputs).to_numpy(dtype=float)
        if not np.isfinite(candles).all():
            raise StrategyError("전략에 필요한 가격 또는 거래량 자료가 누락되었습니다.")
    market_fields = sorted(spec.needs & {"vix", "vix3m"})
    if market_fields:
        market = inputs.reindex(columns=market_fields).iloc[first-1:]
        usable = market.notna().all(axis=1) & np.isfinite(market).all(axis=1) & market.gt(0).all(axis=1)
        if not usable.any():
            raise StrategyError("선택 기간의 VIX·VIX3M 입력 자료가 부족합니다.")
        if not usable.all():
            # 팀 전략은 VIX 자료가 시작되기 전 DRP 비중을 그대로 쓴다.
            first_usable = int(np.flatnonzero(usable)[0])
            leading_missing = market.iloc[:first_usable].isna().any(axis=1).all()
            if spec is not TEAM or not leading_missing or not usable.iloc[first_usable:].all():
                raise StrategyError("평가 기간에 필요한 VIX·VIX3M 값이 누락되었거나 잘못되었습니다.")
            notes.append("VIX 자료 시작 전에는 팀 전략의 낙폭·변동성 비중을 적용했습니다.")
    if spec is TEAM and harness != TEAMMATE:
        harness = ORIGINAL
    targets = evaluate(spec, inputs)
    dividends = dividends_from_prices(history["close"], history["adj_close"])
    begin, finish = index[first], index[stop - 1]
    original = None
    if harness == TEAMMATE:
        original = engine.metrics(*engine.run(history, dividends, inputs, begin, finish, targets, spec.exec_mode))
        targets = apply_teammate(targets, begin, finish)
        notes.append("팀원 하네스는 보관된 시장·위험 자료를 사용합니다. 적용 전후 모두 Siggy 체결 조건으로 평가했습니다.")
    else:
        targets = apply_harness(targets, inputs, history["close"], harness, spec.on_rule)
    equity, trades = engine.run(history, dividends, inputs, begin, finish, targets, spec.exec_mode)
    hold, hold_trades = engine.run(history, dividends, inputs, begin, finish, engine.bt.hold_all(inputs["c"]))
    return BacktestResult(
        spec.name, harness,
        pd.DataFrame({"전략": equity["평가금액"], "계속 보유": hold["평가금액"]}),
        engine.metrics(equity, trades), engine.metrics(hold, hold_trades), index[-1], tuple(notes), original,
    )
