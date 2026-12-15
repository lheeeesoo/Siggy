"""팀원 RiskMachine v6의 보관된 2014–2025 자료를 Siggy 백테스트에 연결한다."""
import sys
from dataclasses import replace
from functools import lru_cache

import pandas as pd

from collector import MODEL
from strategy_registry import StrategyError

TEAMMATE = "팀원 하네스 v6"
FIRST_DAY = pd.Timestamp("2014-01-02")
LAST_DAY = pd.Timestamp("2025-12-30")


@lru_cache(maxsize=1)
def load_risk_machine():
    archive = MODEL / "runs" / "20261208_하네스2425" / "rm"
    if not (archive / "risk_machine" / "__init__.py").is_file():
        raise StrategyError("팀원 하네스의 보관 자료를 찾을 수 없습니다.")
    sys.path.insert(0, str(archive))
    try:
        from risk_machine.core import LookAheadError, run_machine
        from risk_machine.harness import RiskHarness, load_dev_context

        return RiskHarness, run_machine, LookAheadError, load_dev_context()
    except ImportError as exc:
        raise StrategyError("팀원 하네스를 실행하려면 Siggy의 requirements.txt 의존성을 설치해 주세요.") from exc
    except OSError as exc:
        raise StrategyError("팀원 하네스의 보관 자료를 읽을 수 없습니다.") from exc
    finally:
        sys.path.remove(str(archive))


def apply_teammate(targets, begin, end):
    if begin < FIRST_DAY or end > LAST_DAY:
        raise StrategyError("팀원 하네스는 2014-01-02부터 2025-12-30까지 지원합니다.")
    harness_class, run_machine, lookahead_error, context = load_risk_machine()
    stop = context.idx.searchsorted(end, side="right")
    execution_dates = context.idx[:stop]
    if not execution_dates[execution_dates >= begin].equals(targets.loc[begin:end].index):
        raise StrategyError("선택 기간의 Siggy 일봉과 팀원 하네스 자료의 거래일이 다릅니다.")
    positions = targets.index.get_indexer(execution_dates)
    if (positions < 1).any():
        raise StrategyError("팀원 하네스에 필요한 이전 거래일의 전략 비중이 없습니다.")
    signal_dates = targets.index[positions - 1]
    raw = pd.Series(targets.loc[signal_dates].to_numpy(), index=execution_dates)
    # 예측값은 팀의 walk-forward 산출값이며, 원본 손익과 하네스 상태는 종료일까지 계산한다.
    prefix = replace(context, price=context.price.loc[context.price.date <= end],
                     idx=execution_dates, close=context.close.iloc[:stop],
                     pred=context.pred[:stop], tau=context.tau[:stop])
    machine = harness_class(prefix)
    try:
        inputs = machine.regime_inputs(raw)
        result = run_machine(raw, inputs, machine.cfg, ref_close=prefix.close)
    except (lookahead_error, ValueError, AssertionError) as exc:
        raise StrategyError(f"팀원 하네스가 이 전략·구간을 계산할 수 없습니다. {exc}") from exc
    adjusted = targets.copy()
    # v6 비중은 시가 체결일 기준이다. Siggy 엔진이 하루 미루므로 전 거래일에 되돌려 놓는다.
    adjusted.loc[signal_dates] = result.w_safe.to_numpy()
    return adjusted
