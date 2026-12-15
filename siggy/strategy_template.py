"""종가가 20일 이동평균을 넘으면 1, 아니면 0을 내는 전략 예시."""
import pandas as pd

name = "20일 이동평균 예시"
source = "사용자"
needs = ["c"]
exec_mode = "change"
on_rule = "positive"
params = {"window": 20}


def fn(D, **params) -> pd.Series:
    close = D["c"]
    average = close.rolling(params["window"]).mean()
    return (close > average).astype(float)
