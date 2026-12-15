"""KODEX 200 주당 분배금을 수정주가 배율로 계산한다."""


def dividends_from_prices(close, adjusted_close):
    factor = adjusted_close / close
    # 분배락 전후의 배율 차이로 분배금을 역산한다. 원 단위 반올림 잡음은 제외한다.
    dividends = close.shift(1) * (1 - factor.shift(1) / factor)
    return dividends.where(factor.pct_change().abs() > 5e-4, 0.0).fillna(0).round()
