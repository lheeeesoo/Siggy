"""collector.py 자체 검사 (네트워크·키 없이). 실행: 전략알림 폴더에서 python -X utf8 test_collector.py"""
import os
from datetime import datetime

import pandas as pd

import collector as C


def kodex(dates, scale=1.0):
    i = pd.DatetimeIndex(dates)
    base = pd.Series(range(100, 100 + len(i)), index=i, dtype=float)
    return pd.DataFrame({"open": base, "high": base + 1, "low": base - 1, "close": base,
                         "volume": 1000.0, "adj_close": base * 0.9 * scale, "adj_volume": 1200.0}, index=i)


def raises(fn, text):
    try:
        fn()
    except C.CollectError as e:
        assert text in str(e), str(e)
        return str(e)
    raise AssertionError("오류가 나야 함")


# 기준 3: 같은 날 두 번 이어 붙여도 행이 늘지 않음
a = kodex(pd.bdate_range("2026-11-02", "2026-11-20"))
once = C.merge_kodex(a, a.loc["2026-11-12":])
twice = C.merge_kodex(once, a.loc["2026-11-12":])
assert len(once) == len(twice) == len(a) and twice.equals(once)
us = pd.DataFrame({"vix": [15.0, 16.0], "vix3m": [17.0, 18.0]}, index=pd.to_datetime(["2026-11-02", "2026-11-03"]))
u1, _ = C.merge_us(us, us)
u2, ch = C.merge_us(u1, us)
assert len(u2) == 2 and ch == 0

# 분배금으로 KIS 수정주가 기준이 바뀌면 옛 수정 종가를 같은 배율로 맞춤 (원주가는 그대로)
full = kodex(pd.bdate_range("2026-11-02", "2026-11-30"))
old, new = full.loc[:"2026-11-20"], kodex(pd.bdate_range("2026-11-02", "2026-11-30"), scale=0.98).loc["2026-11-12":]
m = C.merge_kodex(old, new)
assert abs(m.loc["2026-11-02", "adj_close"] / full.loc["2026-11-02", "adj_close"] - 0.98) < 1e-12
assert m["adj_close"].pct_change().sub(full["adj_close"].pct_change()).abs().max() < 1e-12

# 겹친 날 원주가가 다르면 거부, 겹친 날이 없으면 거부
bad = new.copy()
bad.loc["2026-11-13", "close"] += 5
raises(lambda: C.merge_kodex(old, bad), "원주가")
raises(lambda: C.merge_kodex(old.loc[:"2026-11-05"], new), "겹치는 날이 없습니다")

# 기준 2: 휴장일이 달라도 한국 t일에는 t일보다 앞선 미국 값만 붙음
us = pd.DataFrame({"vix": [10.0, 11.0, 12.0, 13.0], "vix3m": 20.0},
                  index=pd.to_datetime(["2026-11-24", "2026-11-25", "2026-11-28", "2026-12-01"]))  # 미국 11-27 휴장
kr = pd.to_datetime(["2026-11-25", "2026-11-26", "2026-11-27", "2026-11-30", "2026-12-01", "2026-12-02"])
got = C.align_prev(us["vix"], kr)
assert got.tolist() == [10.0, 11.0, 11.0, 12.0, 12.0, 13.0], got.tolist()
for t, v in got.items():  # 쓰인 값의 미국 날짜가 항상 한국 날짜보다 앞섬
    assert us.index[us["vix"] == v].max() < t

# 미완성 날 처리: 16:30 전엔 어제까지, 미국은 한국 오늘 날짜 미만만
kst = C.KST
assert C.last_complete_kr_day(datetime(2026, 12, 10, 15, 10, tzinfo=kst)) == pd.Timestamp("2026-12-09")
assert C.last_complete_kr_day(datetime(2026, 12, 10, 16, 30, tzinfo=kst)) == pd.Timestamp("2026-12-10")
us2 = pd.DataFrame({"vix": [1.0, 2.0], "vix3m": 1.0}, index=pd.to_datetime(["2026-12-09", "2026-12-10"]))
assert C.complete_us(us2, datetime(2026, 12, 10, 23, 50, tzinfo=kst)).index.tolist() == [pd.Timestamp("2026-12-09")]

# 기준 4: 키가 없으면 알림, 키가 있어도 실패 메시지에 키 값이 없음
saved = {k: os.environ.pop(k, None) for k in ("KIS_APP_KEY", "KIS_APP_SECRET")}
raises(lambda: C.fetch_kodex("20261201", "20261210"), "KIS_APP_KEY")
os.environ.update(KIS_APP_KEY="FAKEKEY_abc123", KIS_APP_SECRET="FAKESECRET_xyz789")
import requests
real_post = requests.post
requests.post = lambda *a, **k: (_ for _ in ()).throw(requests.ConnectionError(f"실패 {k.get('json')}"))
try:
    msg = raises(lambda: C.fetch_kodex("20261201", "20261210"), "KIS")
    assert "FAKEKEY" not in msg and "FAKESECRET" not in msg, msg
finally:
    requests.post = real_post
    for k, v in saved.items():
        os.environ.pop(k, None)
        if v is not None:
            os.environ[k] = v

print("자체 검사 통과")
