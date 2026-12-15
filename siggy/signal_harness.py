"""팀 하네스의 Siggy 신호일 어댑터."""
from importlib.util import module_from_spec, spec_from_file_location

import pandas as pd

from collector import MODEL

ORIGINAL = "원본"
HARNESSES = {ORIGINAL: None, "하네스 1": "H1", "하네스 2": "B"}
TEAM_VARIANTS = {"하네스 1": "H1-가", "하네스 2": "B-가"}

spec = spec_from_file_location("siggy_team_harness", MODEL / "runs" / "20261204_하네스" / "harness.py")
team_harness = module_from_spec(spec)
spec.loader.exec_module(team_harness)


def apply_harness(targets, data, close_raw, selection, on_rule):
    if selection == ORIGINAL:
        return targets
    if on_rule == "half":
        on = targets.eq(1.0)
    elif on_rule == "cont":
        on = targets.ge(0.5)
    else:
        on = targets.gt(0)
    ctx = team_harness.context(data, close_raw, decision_day=True)
    result = team_harness.apply(targets.to_numpy(), on.to_numpy(), ctx, HARNESSES[selection], "가")
    return pd.Series(result, index=targets.index)
