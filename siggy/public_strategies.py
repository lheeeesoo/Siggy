"""팀 원본 함수로 구성한 공개 전략 목록."""
import sys
from functools import partial

import exchange_calendars as xcals
import numpy as np
import pandas as pd

from collector import MODEL
from strategy_registry import StrategySpec

sys.path.insert(0, str(MODEL))
import strategies as original
import engine

GROUPS = {
    "추세": ("TR01", "TR17"),
    "채널": ("CH01", "CH02"),
    "되돌림": ("MR01", "MR11"),
    "달력": ("CA02", "CA01"),
    "변동성": ("VO01", "VO02"),
    "낙폭": ("DD02", "DD06"),
    "결합": ("CB05", "CB01"),
}
NEEDS_HL = {"TR17", "CH01", "CH02", "CB05"}
HALF = {"VO02", "DD02", "CB01", "CB05"}
CALENDAR_IDS = {"TR01", "CA01", "CA02"}


def krx_sessions(observed):
    """확정된 거래일은 원자료를 사용하고, 그 뒤는 XKRX 일정으로 잇는다."""
    last = observed[-1]
    end = last + pd.Timedelta(days=45)
    calendar = xcals.get_calendar("XKRX", start=last, end=end)
    upcoming = calendar.sessions
    return observed.append(upcoming[upcoming > last])


def _calendar_rule(data, *, sid, sessions):
    periods = sessions.to_period("M")
    month_ends = np.flatnonzero(periods[:-1] != periods[1:])
    at = sessions.get_indexer(data.index)
    if (at < 0).any() or (at + 1 >= len(sessions)).any():
        raise ValueError("전략 계산일과 다음 거래일이 달력에 필요합니다.")
    if sid == "TR01":
        month_close = data.loc[data.index.isin(sessions[month_ends]), "c"]
        average = month_close.rolling(10).mean()
        return (month_close > average).astype(float).reindex(data.index).ffill().fillna(0.0)
    next_at = at + 1
    if sid == "CA01":
        month = sessions[next_at].month
        hold = ((month >= 11) | (month <= 4)) & ~((month == 4) & np.isin(next_at, month_ends))
    else:
        nearest = month_ends.searchsorted(next_at, side="right") - 1
        hold = (nearest >= 0) & (next_at - month_ends[nearest.clip(min=0)] <= 3) if len(month_ends) else np.zeros(len(at), dtype=bool)
    return pd.Series(hold, index=data.index, dtype=float)


def public_specs(sessions):
    specs = {}
    for ids in GROUPS.values():
        for sid in ids:
            label, fn, mode = original.S[sid]
            if sid in CALENDAR_IDS:
                fn = partial(_calendar_rule, sid=sid, sessions=sessions)
            needs = frozenset({"h", "l", "c"} if sid in NEEDS_HL else {"c"})
            on_rule = "half" if sid in HALF else "cont" if sid == "VO01" else "positive"
            specs[sid] = StrategySpec(f"{sid} {label}", "공개", fn, needs, mode, on_rule)
    return specs


def kappa_movements(prices, targets):
    """팀 체결 엔진을 따라온 가상 보유 비중과 오늘 목표 비중을 비교한다."""
    ratio = prices["adj_close"] / prices["close"]
    div = (prices["close"].shift(1) * (1 - ratio.shift(1) / ratio)).where(
        ratio.pct_change(fill_method=None).abs() > 5e-4, 0.0
    ).fillna(0.0).round()
    eq, _ = engine.run(prices, div, None, prices.index[1], prices.index[-1], targets, "kappa")
    assumed = eq["비중"].reindex(targets.index, fill_value=0.0)
    moves = targets - assumed
    eligible = ((targets <= 0) & (assumed > 0)) | ((targets > 0) & (
        (assumed == 0) | (moves.abs() > engine.KAPPA * targets)
    ))
    return assumed, moves.where(eligible, 0.0)
