"""팀 전략 계산과 확정 신호의 일별 기록."""
import sqlite3
import sys
from contextlib import closing

import pandas as pd

from collector import DATA, MODEL, build_D
from strategy_registry import StrategySpec

STRATEGY = "drp+VIX"
STATE = DATA / "signals.sqlite3"

sys.path.insert(0, str(MODEL / "runs" / "20261205_제미나이루프"))
from round9 import drawdown_rank_vol_parity


def weights(data):
    base = drawdown_rank_vol_parity(data)
    return base.where(~(data["vix"] / data["vix3m"]).gt(0.95), 0.0)


TEAM = StrategySpec(STRATEGY, "자체", weights, frozenset({"h", "l", "c", "vix", "vix3m"}),
                    "change", "positive")


def changes(targets):
    # 부동소수점 잔차만 제거하고 전략상 문턱은 적용하지 않는다.
    delta = targets.diff()
    return delta.mask(delta.abs() <= 1e-12, 0.0)


def provisional_inputs(prices, us, day, quote):
    """정규장 스냅샷을 한 행 붙이고 직전 확정일의 수정 배율을 적용한다."""
    history = prices.loc[prices.index < day]
    prior = history.iloc[-1]
    row = {
        **quote,
        "adj_close": quote["close"] * prior["adj_close"] / prior["close"],
        "adj_volume": quote["volume"] * prior["adj_volume"] / prior["volume"],
    }
    temporary = pd.concat([history, pd.DataFrame([row], index=[day])])
    return temporary, build_D(temporary, us)


def record_confirmed(targets, path=STATE, *, strategy=STRATEGY, harness="원본"):
    """직전 기록과 재계산을 대조하고, 일치하면 최신 확정 비중을 한 번 저장한다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    day = targets.index[-1].date().isoformat()
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS signals (
            strategy TEXT, harness TEXT, day TEXT, weight REAL NOT NULL,
            PRIMARY KEY (strategy, harness, day))""")
        db.execute("BEGIN IMMEDIATE")
        rows = db.execute(
            "SELECT day, weight FROM signals WHERE strategy=? AND harness=? AND day<=? "
            "ORDER BY day DESC LIMIT 2", (strategy, harness, day),
        ).fetchall()
        for saved_day, saved_weight in rows:
            date = pd.Timestamp(saved_day)
            if date not in targets.index or abs(float(targets.loc[date]) - saved_weight) > 1e-12:
                return False
        db.execute(
            "INSERT OR IGNORE INTO signals VALUES (?, ?, ?, ?)",
            (strategy, harness, day, float(targets.iloc[-1])),
        )
    return True
