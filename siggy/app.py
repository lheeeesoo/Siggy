"""Siggy의 확정 신호와 KODEX 200 일봉 화면."""
import json
import os
import re
from datetime import date, time, timedelta
from html import escape
from pathlib import Path
import sqlite3
from urllib.parse import quote

import pandas as pd
import plotly.graph_objects as go
from plotly.offline import get_plotlyjs
import streamlit as st
from streamlit.components.v1 import html as render_html

import collector
from public_strategies import GROUPS, kappa_movements, krx_sessions, public_specs
from signal_backtest import load_history, run_backtest
from teammate_harness import FIRST_DAY as TEAMMATE_FIRST_DAY, LAST_DAY as TEAMMATE_LAST_DAY, TEAMMATE
from signal_core import STRATEGY, TEAM, changes, provisional_inputs, record_confirmed
from signal_harness import HARNESSES, ORIGINAL, apply_harness
from strategy_grade import assess, builtin_grades, reference_periods
from strategy_registry import (
    MAX_SOURCE_BYTES, StrategyError, evaluate, parse_strategy, register,
    register_user, registered_sources,
)

BLUE, ORANGE, GRAY = "#003E6D", "#C2410C", "#3D4852"
MA = {50: "#B45309", 100: "#7C3AED", 200: "#475569"}
PERIODS = {"1M": 1, "3M": 3, "6M": 6, "1Y": 12}
PUBLIC_PREVIEW = ("TR17", "CH02", "MR11", "VO02", "CA01", "CB01")
SIGNALS, BACKTEST = "신호", "백테스트"
DEVELOPMENT = "개발 구간 2014–2023"
TEST_PERIODS = {DEVELOPMENT: (date(2014, 1, 1), date(2023, 12, 28)),
                "2024–2025": (date(2024, 1, 1), date(2025, 12, 30)), "2026": (date(2026, 1, 1), None)}
CONFIRMED, PROVISIONAL = "확정 · 종가", "잠정 · 15:10"
PROVISIONAL_NOTICE = (
    "잠정 신호는 15:10 무렵의 현재가로 계산합니다. 종가에 따라 신호가 바뀔 수 있습니다. "
    "당일 종가 체결은 발표 당시 백테스트의 다음 거래일 시가 체결과 달라 성과가 달라질 수 있습니다."
)

st.set_page_config(page_title="Siggy", layout="wide")
st.html("""
<style>
.stApp { background:#F6F6F6; color:#14202B }
.stMainBlockContainer { max-width:1440px; padding:0 32px 32px }
[data-testid="stHeader"] { display:none }
.siggy-brand { display:flex; align-items:center; gap:12px; color:#003E6D;
    font-size:22px; font-weight:700; padding:16px 0; position:relative }
.siggy-brand::before { content:""; position:absolute; inset:0; z-index:-1; background:#fff;
    border-bottom:1px solid #E1E5EA; box-shadow:0 0 0 100vmax #fff; clip-path:inset(0 -100vmax) }
.siggy-brand { isolation:isolate }
.siggy-brand img { background:#003E6D; border-radius:8px; padding:5px; box-sizing:border-box }
.st-key-siggy-view [role="radiogroup"] { width:fit-content; gap:3px; padding:3px;
    background:#EDF1F5; border-radius:10px; flex-wrap:nowrap }
.st-key-siggy-view [role="radiogroup"] label { margin:0; padding:7px 16px; border-radius:8px; cursor:pointer }
.st-key-siggy-view [role="radiogroup"] label > div:first-child { position:absolute; opacity:0; width:1px }
.st-key-siggy-view [role="radiogroup"] label p { color:#455668; font-weight:600 }
.st-key-siggy-view [role="radiogroup"] label:has(input:checked) { background:#003E6D }
.st-key-siggy-view [role="radiogroup"] label:has(input:checked) p { color:#fff; font-weight:700 }
.st-key-siggy-view label:has(input:focus-visible) { outline:2px solid #0E74B5; outline-offset:2px }
.st-key-siggy-test-controls, .st-key-siggy-test-result {
    background:#fff; border:1px solid #E1E5EA; border-radius:16px; padding:20px 24px }
.st-key-siggy-test-controls h1, .st-key-siggy-test-result h2 { font-size:24px; padding:0 }
.st-key-siggy-test-controls button[data-testid="stBaseButton-primary"] { background:#003E6D; border-color:#003E6D }
.siggy-test-metrics { display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); gap:9px }
.siggy-test-metrics div { padding:10px 12px; border:1px solid #E7EDF2; border-radius:9px; background:#F5F8FB }
.siggy-test-metrics strong { display:block; font-size:23px; color:#003E6D; font-variant-numeric:tabular-nums }
.siggy-test-metrics span, .siggy-test-metrics small { color:#5B6670; font-size:12px }
.st-key-siggy-workspace > [data-testid="stVerticalBlock"] > [data-testid="stHorizontalBlock"] { gap:24px }
.st-key-siggy-card { background:#fff; border:1px solid #E1E5EA; border-radius:16px; padding:24px }
.st-key-siggy-card > [data-testid="stVerticalBlock"] { gap:12px }
.st-key-siggy-strategies [data-testid="stVerticalBlock"] { gap:4px }
.siggy-nav-label { color:#5B6670; font-size:12px; font-weight:700; margin:0 0 3px; padding:0 }
.siggy-nav-label small { font-size:inherit; font-weight:400 }
.siggy-nav-section { margin-top:16px }
.st-key-siggy-strategies button { position:relative; display:block; text-align:left;
    min-height:52px; padding:7px 64px 7px 12px; border:1px solid transparent; border-radius:10px;
    background:transparent; color:#14202B; white-space:normal }
.st-key-siggy-strategies button:hover { background:#EAF0F5; color:#14202B; border-color:transparent }
.st-key-siggy-strategies button[data-testid="stBaseButton-primary"] {
    border-color:#003E6D; background:#fff; color:#14202B; box-shadow:inset 3px 0 #003E6D }
.st-key-siggy-strategies button:focus-visible { outline:2px solid #0E74B5; outline-offset:2px }
.st-key-siggy-strategies button > div { width:100%; justify-content:flex-start }
.st-key-siggy-strategies button p { color:#5B6670; font-size:12px; line-height:1.35; text-align:left; overflow-wrap:anywhere }
.st-key-siggy-strategies button strong { display:block; color:#14202B; font-size:14px; font-weight:600; margin-bottom:2px }
.st-key-siggy-strategies button code { position:absolute; right:10px; top:50%; transform:translateY(-50%);
    padding:3px 8px; border-radius:999px; background:var(--grade-bg); color:var(--grade-ink);
    font-family:inherit; font-size:12px; font-weight:600; white-space:nowrap }
[class*="st-key-siggy-pick-1-"], .siggy-badge[data-grade="1"] { --grade-bg:#DDF1E6; --grade-ink:#17603C }
[class*="st-key-siggy-pick-2-"], .siggy-badge[data-grade="2"] { --grade-bg:#E3EDF5; --grade-ink:#003E6D }
[class*="st-key-siggy-pick-3-"], .siggy-badge[data-grade="3"] { --grade-bg:#FFF0C2; --grade-ink:#6B4E00 }
[class*="st-key-siggy-pick-4-"], .siggy-badge[data-grade="4"] { --grade-bg:#FDE9D7; --grade-ink:#8A3B00 }
[class*="st-key-siggy-pick-5-"], .siggy-badge[data-grade="5"] { --grade-bg:#FDE4E1; --grade-ink:#A01E12 }
.st-key-siggy-public-toggle button { min-height:32px; padding:3px 12px }
.st-key-siggy-public-toggle button p { color:#003E6D; font-size:13px }
.siggy-nav-empty { margin:0; border:1px dashed #C9D1DA; border-radius:10px;
    padding:10px 12px; color:#5B6670; font-size:13px }
.siggy-card-title { display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:8px }
.siggy-card-title h2 { color:#14202B; font-size:24px; margin:0; padding:0 }
.st-key-siggy-mode [data-testid="stButtonGroup"] { display:flex; justify-content:flex-end }
.st-key-siggy-mode button[data-testid="stBaseButton-segmented_controlActive"] {
    color:#003E6D; background:#E3EDF5; border-color:#E3EDF5; font-weight:700 }
.siggy-date { font-size:12px; color:#5B6670 }
.siggy-chart-title { display:flex; align-items:baseline; flex-wrap:wrap; gap:6px 12px;
    color:#5B6670; font-size:12px; font-variant-numeric:tabular-nums }
.siggy-chart-title strong { color:#14202B; font-size:14px }
.st-key-siggy-period [data-testid="stButtonGroup"] { display:flex; justify-content:flex-end }
.st-key-siggy-period button { color:#5B6670; font-size:12px; border:0; border-radius:6px;
    padding:2px 10px; min-height:28px; background:transparent }
.st-key-siggy-period button[data-testid="stBaseButton-segmented_controlActive"] {
    color:#003E6D; background:#E3EDF5; font-weight:700 }
.st-key-siggy-period button:focus-visible { outline:2px solid #003E6D; outline-offset:2px }
.st-key-siggy-card iframe { border:1px solid #E1E5EA; border-radius:8px }
@media (max-width:640px) {
    .stMainBlockContainer { padding-inline:16px }
    .st-key-siggy-card { padding:14px }
    .st-key-siggy-test-controls, .st-key-siggy-test-result { padding:14px }
    .siggy-test-metrics { grid-template-columns:repeat(2,minmax(0,1fr)) }
    .st-key-siggy-period [data-testid="stButtonGroup"] { justify-content:flex-start }
}
.siggy-status { border-radius:12px; padding:16px; display:flex; gap:16px;
    align-items:center; flex-wrap:wrap; font-variant-numeric:tabular-nums }
.siggy-status strong { font-size:clamp(26px, 4vw, 44px); line-height:1.1 }
.siggy-status .siggy-status-detail { color:#14202B; border-left:1px solid #C9D1DA; padding-left:16px }
.siggy-status-date { margin-left:auto; display:grid; gap:3px; text-align:right;
    white-space:nowrap; color:#3D4855; font-size:12px }
.siggy-status-date time { color:#14202B; font-size:14px; font-weight:700 }
.siggy-badge { color:var(--grade-ink); background:var(--grade-bg); padding:3px 10px;
    border-radius:999px; font-size:13px; font-weight:700 }
.siggy-bell { position:relative; width:44px; height:44px; flex:none; }
.siggy-bell img { position:absolute; inset:0; width:44px; height:44px }
.siggy-bell .bell { transform-origin:50% 19% }
.siggy-active .bell { animation:ring 2.4s ease-in-out infinite }
.siggy-active .waves { animation:wave 2.4s ease-in-out infinite }
@keyframes ring { 0%,55%,100% {transform:rotate(0)} 5% {transform:rotate(16deg)}
    12% {transform:rotate(-14deg)} 19% {transform:rotate(10deg)}
    26% {transform:rotate(-8deg)} 33% {transform:rotate(4deg)} }
@keyframes wave { 0%,55%,100% {opacity:0} 8%,35% {opacity:1} }
@media(prefers-reduced-motion:reduce) { .siggy-active .bell,.siggy-active .waves {animation:none} }
</style>
""")


@st.cache_resource(show_spinner=False)
def update_once(cutoff):
    """같은 확정일의 데이터 요청을 브라우저 세션끼리 공유한다."""
    return collector.update(token=os.environ["SIGGY_KIS_TOKEN"])


@st.cache_resource(show_spinner=False)
def snapshot_once(day, _now):
    """Streamlit 재실행이나 여러 탭에서도 날짜별 첫 장중 조회를 공유한다."""
    if _now.weekday() >= 5 or not time(15, 10) <= _now.time() < time(15, 20):
        return None
    try:
        quote = collector.fetch_kodex_snapshot(_now, token=os.environ["SIGGY_KIS_TOKEN"])
        captured = collector.now_kst()
        if captured.date() != day or captured.time() >= time(15, 20):
            return None
        start = (day - timedelta(days=10)).isoformat()
        us = collector.fetch_us(start, day.isoformat())
        if us.empty:
            return None
        return captured, quote, us
    except Exception:
        # 응답 내용과 인증 정보는 화면으로 넘기지 않는다.
        return None


@st.dialog("잠정 신호 안내")
def provisional_notice():
    st.write(PROVISIONAL_NOTICE)
    if st.button("확인", type="primary"):
        st.rerun()


@st.cache_data(show_spinner=False)
def team_targets(data):
    return register(TEAM, data)


@st.cache_data(show_spinner=False, hash_funcs={pd.DatetimeIndex: lambda index: index.asi8.tobytes()})
def checked_public_targets(data, sessions):
    approved, rejected = {}, {}
    for sid, spec in public_specs(sessions).items():
        try:
            approved[sid] = register(spec, data)
        except StrategyError as exc:
            rejected[sid] = str(exc)
    return approved, rejected


@st.cache_resource(show_spinner=False)
def grade_references():
    return reference_periods()


@st.cache_data(show_spinner=False)
def cached_builtin_grades():
    return builtin_grades(grade_references())


@st.cache_data(show_spinner=False)
def user_grade(source):
    spec = parse_strategy(source)
    return assess(lambda _: spec, grade_references())[0]


def strategy_row(sid, name, subtitle, grade, chosen, state_key):
    label = re.sub(r"([^\w\s])", r"\\\1", name)
    rating = f"{grade}등급" if grade is not None else "미평가"
    st.button(
        f"**{label}** `{rating}` {subtitle}",
        key=f"siggy-pick-{grade}-{state_key}-{sid}", type="primary" if sid == chosen else "secondary",
        width="stretch", on_click=st.session_state.update, args=({state_key: sid},),
    )


def strategy_picker(public, approved, saved, grades, state_key="registered-strategy"):
    public_groups = {sid: group for group, sids in GROUPS.items() for sid in sids if sid in approved}
    own = {f"사용자:{name}": name for name in saved}
    chosen = st.session_state.get(state_key, "팀")
    if chosen != "팀" and chosen not in public_groups and chosen not in own:
        chosen = "팀"
        st.session_state[state_key] = chosen

    with st.container(key="siggy-strategies"):
        st.html('<h2 class="siggy-nav-label">팀 전략</h2>')
        strategy_row("팀", STRATEGY, "낙폭·변동성 비중 + VIX 필터", grades.get("팀"), chosen, state_key)
        total = len(public_groups)
        st.html(f'<h2 class="siggy-nav-label siggy-nav-section">공개 전략 <small>{total}개</small></h2>')
        preview = [sid for sid in PUBLIC_PREVIEW if sid in public_groups]
        expand_key = f"{state_key}-public-expanded"
        expanded = st.session_state.get(expand_key, False)
        visible = list(public_groups) if expanded else preview
        if not expanded and chosen in public_groups and chosen not in visible:
            visible.append(chosen)
        for sid in visible:
            strategy_row(sid, public[sid].name, public_groups[sid], grades.get(sid), chosen, state_key)
        if total > len(preview):
            with st.container(key="siggy-public-toggle"):
                st.button(
                    "대표 전략만 보기" if expanded else f"{total}개 전체 보기", width="stretch",
                    key=f"{state_key}-toggle-public", on_click=st.session_state.update,
                    args=({expand_key: not expanded},),
                )

        st.html('<h2 class="siggy-nav-label siggy-nav-section">내가 등록한 전략</h2>')
        for sid, name in own.items():
            strategy_row(sid, name, "내 전략", grades.get(sid), chosen, state_key)
        if not own:
            st.html('<p class="siggy-nav-empty">아직 등록한 전략이 없습니다.<br>아래 자체 전략 만들기에서 등록하세요.</p>')
    return chosen


def registration_panel(data):
    with st.container(border=True):
        st.markdown("### 자체 전략 만들기")
        st.markdown(
            "1. **프롬프트 복사** · 팀의 개발·검증 절차와 전략 파일 형식이 들어 있습니다.\n"
            "2. **AI에게 전략 설명** · 사고파는 조건과 목표 비중을 설명하고 Python 코드를 받습니다.\n"
            "3. **파일 올리기** · 코드를 UTF-8 `strategy.py`로 저장해 올립니다.\n"
            "4. **등록 검사** · 형식과 미래 정보 사용 여부를 검사합니다. 통과하면 전략 목록에 추가됩니다."
        )
        folder = Path(__file__).parent
        with st.expander("AI 프롬프트 복사"):
            st.code((folder / "strategy_prompt.txt").read_text(encoding="utf-8"), language=None, height=240)
        template = (folder / "strategy_template.py").read_bytes()
        st.download_button("전략 양식 받기", template, file_name="strategy.py", mime="text/x-python")
        with st.form("register-strategy"):
            upload = st.file_uploader("전략 파일 올리기", type=["py"])
            submitted = st.form_submit_button("등록 검사")
        if submitted:
            try:
                if upload is None:
                    raise StrategyError("검사할 .py 파일을 먼저 올려 주세요.")
                if upload.size > MAX_SOURCE_BYTES:
                    raise StrategyError("전략 파일은 UTF-8 텍스트 64KB까지 등록할 수 있습니다.")
                name = register_user(upload.getvalue().decode("utf-8-sig"), data)
                st.session_state["registration_result"] = (True, f"{name} 등록 완료 · 형식 및 C4 검사 통과")
            except UnicodeDecodeError:
                st.session_state["registration_result"] = (False, "파일을 UTF-8로 저장해 주세요.")
            except StrategyError as exc:
                st.session_state["registration_result"] = (False, str(exc))
            except (OSError, sqlite3.Error):
                st.session_state["registration_result"] = (False, "로컬 등록부에 저장하지 못했습니다.")
            else:
                st.rerun()
        result = st.session_state.get("registration_result")
        if result:
            ok, message = result
            st.caption("최근 등록 검사 결과")
            (st.success if ok else st.error)(message)


def harness_controls(team):
    st.markdown("### 하네스 적용")
    default = ORIGINAL if team else st.session_state.get("signal-harness-value", ORIGINAL)
    selected = st.segmented_control(
        "하네스 선택", list(HARNESSES), default=default, disabled=team,
        label_visibility="collapsed", key="team-harness" if team else "strategy-harness",
    )
    st.caption("하네스 1 · 100일선 위에서만 진입하고, 100일선 이하에서 청산합니다.")
    st.caption("하네스 2 · 상승장에는 원본을 따르고, 하락장에는 낙폭 사다리를 적용합니다.")
    selected = ORIGINAL if team else selected or ORIGINAL
    if not team:
        st.session_state["signal-harness-value"] = selected
    if selected == "하네스 1":
        st.caption("진입 후에는 원본이 꺼져도 100일선 위에 있는 동안 보유합니다.")
    elif selected == "하네스 2":
        st.caption("상승장 기준은 종가 > 125일선 및 30일선 > 200일선입니다. 하락장에서는 낙폭 12%·24%·36%에서 비중 10%·30%·70%를 적용합니다.")
    return selected


def bell_image(paths, color, css_class):
    # Streamlit의 HTML 필터에서도 표시되는 SVG 이미지로 전달한다.
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 48 48" fill="none" '
           f'stroke="{color}" stroke-width="3" stroke-linecap="round" stroke-linejoin="round">{paths}</svg>')
    return f'<img class="{css_class}" alt="" src="data:image/svg+xml,{quote(svg)}">'


def alert(targets, moves, before, today_date, as_of, provisional):
    today, prior = targets.iloc[-1], before.iloc[-1]
    delta = moves.iloc[-1]
    if delta == 0:
        action, detail, color, tint = "매매 시그널 없음", f"비중 유지 {prior:.2%}", GRAY, "#F3F5F7"
        marks = '<path d="m8 8 32 32" stroke="#F3F5F7" stroke-width="7"/><path d="m8 8 32 32"/>'
    else:
        action = "매수" if delta > 0 else "매도" if today == 0 else "비중 축소"
        direction = "비중 증가" if delta > 0 else "비중 축소"
        detail = f"{direction} {prior:.2%} → {today:.2%}"
        color, tint = (BLUE, "#EDF4FA") if delta > 0 else (ORANGE, "#FFF1EA")
        marks = '<path d="M6 17q1-5 5-8m31 8q-1-5-5-8"/>'
    bell = bell_image('<path d="M12 32V22a12 12 0 0 1 24 0v10l3 4H9Zm8 9a4 4 0 0 0 8 0"/>', color, "bell")
    overlay = bell_image(marks, color, "waves" if delta else "slash")
    if provisional:
        freshness = f"{as_of:%H:%M} 장중 조회 · 잠정"
    elif as_of.date() == today_date:
        freshness = "오늘 확정 종가"
    else:
        freshness = f"{as_of:%Y-%m-%d} 확정 종가 · 저장 시세"
    st.html(f"""
        <div class="siggy-status {'siggy-active' if delta else ''}" role="status"
            style="background:{tint};color:{color}">
          <div class="siggy-bell" aria-hidden="true">{bell}{overlay}</div>
          <strong>{action}</strong><span class="siggy-status-detail">{detail}</span>
          <div class="siggy-status-date"><time datetime="{today_date:%Y-%m-%d}">오늘 {today_date:%Y-%m-%d}</time>
            <span>{freshness}</span></div>
        </div>
    """)


def candle_chart(prices, targets, averages, period, moves, show_signals):
    latest = prices.index[-1]
    first = prices.index.searchsorted(latest - pd.DateOffset(months=PERIODS[period]))
    rows = prices[["open", "high", "low", "close"]].copy()
    for days, average in averages.items():
        rows[f"MA{days}"] = average
    rows["signal"] = 0
    if show_signals:
        delta = moves.reindex(rows.index)
        rows.loc[delta.gt(0), "signal"] = 1
        rows.loc[delta.lt(0), "signal"] = -1
        rows.loc[delta.lt(0) & targets.reindex(rows.index).eq(0), "signal"] = -2
    rows.index = rows.index.strftime("%Y-%m-%d")
    config = json.dumps({"first": int(first), "averages": MA, "long": BLUE, "short": ORANGE})
    script = Path(__file__).with_name("candle_chart.js").read_text(encoding="utf-8")
    render_html(
        '<style>body{margin:0}</style><div id="siggy-candles"></div>'
        f'<script>{get_plotlyjs()}</script>'
        f'<script>const source = {rows.to_json(orient="split")}; const settings = {config};\n{script}</script>',
        height=314,
    )


def strategy_catalog(data):
    sessions = krx_sessions(data.index)
    public = public_specs(sessions)
    approved, rejected = checked_public_targets(data, sessions)
    try:
        saved = registered_sources()
    except (OSError, sqlite3.Error):
        saved = {}
        st.warning("로컬 전략 등록부를 읽을 수 없습니다.")
    try:
        grades = cached_builtin_grades()
    except (ImportError, OSError):
        grades = json.loads(Path(__file__).with_name("builtin_grades.json").read_text(encoding="utf-8"))
    for name, source in saved.items():
        try:
            grades[f"사용자:{name}"] = user_grade(source)
        except (ImportError, OSError, StrategyError):
            pass
    return public, approved, rejected, saved, grades


@st.fragment(run_every="60s")
def dashboard():
    now = collector.now_kst()
    cutoff = collector.last_complete_kr_day(now)
    authenticated = bool(os.environ.get("SIGGY_KIS_TOKEN"))
    snapshot = None
    if authenticated and time(15, 10) <= now.time() < time(15, 30):
        snapshot = snapshot_once(now.date(), now)
    updated = update_once(cutoff) if authenticated else False
    try:
        data = collector.load_D().loc[:cutoff]
        prices = collector._read(collector.KODEX).reindex(data.index)
    except (collector.CollectError, OSError, ValueError):
        st.error("저장된 일봉을 읽을 수 없습니다. siggy.py에서 자료를 수집해 주세요.")
        return
    if len(data) < 2:
        st.error("신호 계산에는 확정 일봉이 최소 2개 필요합니다.")
        return
    public, approved, rejected, saved, grades = strategy_catalog(data)

    with st.container(key="siggy-workspace"):
        left, right = st.columns([260, 1092], gap="medium")
    with left:
        choice = strategy_picker(public, approved, saved, grades)
        if rejected:
            with st.expander("등록 검사에서 제외된 공개 전략"):
                for sid, reason in rejected.items():
                    st.text(f"{sid} · {reason}")

    with right:
        signal_panel = st.container(key="siggy-card")
        with st.container(border=True):
            harness = harness_controls(team=choice == "팀")

    with signal_panel:
        name = STRATEGY if choice == "팀" else public[choice].name if choice in approved else choice.removeprefix("사용자:")
        title, controls = st.columns([3, 2], gap="small", vertical_alignment="center")
        grade = grades.get(choice)
        rating = f"{grade}등급" if grade is not None else "미평가"
        title.html(f'<div class="siggy-card-title"><h2>{escape(name)} '
                   f'<span class="siggy-badge" data-grade="{grade}" aria-label="전략 신뢰도 {rating}">{rating}</span></h2></div>')
        with controls:
            mode_col, help_col = st.columns([5, 1], gap="small", vertical_alignment="center")
            with mode_col, st.container(key="siggy-mode"):
                mode = st.segmented_control("신호 종류", [PROVISIONAL, CONFIRMED],
                                            default=st.session_state.get("signal-mode-value", CONFIRMED),
                                            label_visibility="collapsed", key="signal-mode")
            with help_col, st.popover("ⓘ", help="잠정 신호 안내"):
                st.write(PROVISIONAL_NOTICE)
        provisional = mode == PROVISIONAL
        st.session_state["signal-mode-value"] = mode or CONFIRMED
        if provisional and not st.session_state.get("provisional_notice_seen", False):
            st.session_state["provisional_notice_seen"] = True
            provisional_notice()
        if not authenticated:
            st.warning("KIS 인증이 없습니다. siggy.py에서 키 확인을 마치면 자료를 갱신합니다.")
        elif not updated:
            st.warning("자료 갱신에 실패했습니다. 아래 날짜의 저장 자료를 표시합니다.")

        try:
            if choice == "팀":
                spec, targets, signal_id = TEAM, team_targets(data), STRATEGY
            elif choice in approved:
                spec, targets, signal_id = public[choice], approved[choice], f"공개:{choice}"
            else:
                spec, signal_id = parse_strategy(saved[name]), name
                targets = evaluate(spec, data)
        except StrategyError as exc:
            st.error(f"전략을 계산할 수 없습니다. {exc}")
            registration_panel(data)
            return
        targets = apply_harness(targets, data, prices["close"], harness, spec.on_rule)
        valid = record_confirmed(targets, strategy=signal_id, harness=harness)
        signal_as_of = data.index[-1]
        show_signal = valid
        if provisional:
            show_signal = False
            if snapshot is None:
                st.info("15:10 전에는 잠정 신호가 없습니다." if now.time() < time(15, 10)
                        else "잠정 신호를 사용할 수 없습니다. 확정 신호를 기다리세요.")
            elif valid:
                captured, quote, fresh_us = snapshot
                cached_us = collector._read(collector.US)
                us, _ = collector.merge_us(cached_us, fresh_us)
                prices, temporary = provisional_inputs(prices, us, pd.Timestamp(now.date()), quote)
                try:
                    preview_data = pd.concat([data, temporary.tail(1)])
                    preview_targets = evaluate(spec, preview_data)
                    targets = apply_harness(preview_targets, preview_data, prices["close"], harness, spec.on_rule)
                except StrategyError as exc:
                    st.warning(f"잠정 신호를 계산할 수 없습니다. {exc}")
                    prices = prices.loc[data.index]
                else:
                    signal_as_of = captured
                    show_signal = True

        before, moves = targets.shift(), changes(targets)
        if spec.exec_mode == "kappa":
            before, moves = kappa_movements(prices, targets)
            st.caption("이전 신호를 따라왔다고 가정한 비중 기준 · 목표 대비 20% 초과 시 조정")
        if show_signal:
            alert(targets, moves, before, now.date(), signal_as_of, provisional)
        elif not valid:
            st.warning("이전에 기록한 비중이 이번 계산과 달라 신호를 숨겼습니다. 수집 자료를 대조해 주세요.")

        averages = {days: prices["close"].rolling(days).mean() for days in MA}
        labels = []
        for days, average in averages.items():
            value = average.iloc[-1]
            label = f"MA{days} {value:,.0f}" if pd.notna(value) else f"MA{days}"
            labels.append(f'<span style="color:{MA[days]}">{label}</span>')
        name, range_control = st.columns([3, 1], gap="small", vertical_alignment="center")
        name.html('<div class="siggy-chart-title"><strong>KODEX 200</strong><span>069500 · 일봉</span>' +
                  "".join(labels) + "</div>")
        with range_control, st.container(key="siggy-period"):
            period = st.segmented_control("차트 기간", list(PERIODS),
                                          default=st.session_state.get("chart-period-value", "3M"),
                                          label_visibility="collapsed", key="chart-period")
        st.session_state["chart-period-value"] = period or "3M"
        candle_chart(prices, targets, averages, period or "3M", moves, valid)
        chart_date = "" if show_signal else f'<time class="siggy-date">{signal_as_of:%Y-%m-%d} 확정 종가</time>'
        st.html(f'<div class="siggy-chart-title">{chart_date}'
                f'<span style="color:{BLUE}">L · 비중 확대</span>'
                f'<span style="color:{ORANGE}">S · 비중 축소·청산</span></div>')

    with right:
        registration_panel(data)


def backtest_result(result, development):
    with st.container(key="siggy-test-result"):
        st.html(f"<h2>{escape(result.strategy)} · {result.harness}</h2>")
        start, end = result.equity.index[[0, -1]]
        label = " · 개발 구간" if development else ""
        st.caption(f"{start:%Y-%m-%d} – {end:%Y-%m-%d}{label} · 마지막 확정일 {result.latest:%Y-%m-%d}")
        for note in result.notes:
            st.caption(note)
        short = len(result.equity) < 30
        annual = " · 연환산" if not short and (end - start).days < 365 else ""
        tiles = []
        for key, label in (("누적수익률", "누적수익률"), ("CAGR", f"연복리수익률{annual}"),
                           ("MDD", "최대낙폭"), ("Calmar", "Calmar")):
            numbers = []
            for metrics in (result.performance, result.baseline):
                value = metrics[key]
                if pd.isna(value) or (short and key in ("CAGR", "Calmar")):
                    numbers.append("–")
                else:
                    numbers.append(f"{value:.2f}" if key == "Calmar" else f"{value:.1%}")
            tiles.append(f"<div><span>{label}</span><strong>{numbers[0]}</strong>"
                         f"<small>계속 보유 {numbers[1]}</small>")
            if result.original is not None and key in ("누적수익률", "CAGR", "MDD") and numbers[0] != "–":
                before = result.original[key]
                difference = 100 * (result.performance[key] - before)
                tiles.append(f"<br><small>적용 전 {before:.1%} · {difference:+.2f}%p</small>")
            tiles.append("</div>")
        st.html('<div class="siggy-test-metrics">' + "".join(tiles) + "</div>")
        if short:
            st.caption("30거래일 미만이라 연복리수익률과 Calmar는 표시하지 않습니다.")
        st.markdown("#### 일별 평가액")
        fig = go.Figure()
        for column, name, color, width in (("전략", "선택 전략", BLUE, 2),
                                          ("계속 보유", "KODEX 200 계속 보유", "#748397", 1.5)):
            fig.add_scatter(x=result.equity.index, y=result.equity[column], name=name, mode="lines",
                            line=dict(color=color, width=width),
                            hovertemplate="%{y:,.0f}원")
        fig.update_layout(template="plotly_white", height=315, margin=dict(l=8, r=8, t=8, b=10),
                          hovermode="x unified", legend=dict(orientation="h", xanchor="right", x=1, y=1.04),
                          separators=".,")
        fig.update_yaxes(tickformat=",", gridcolor="#E1E5EA", zeroline=False)
        st.plotly_chart(fig, config={"displayModeBar": False, "scrollZoom": False})
        with st.expander("체결 및 계산 상세"):
            for name, metrics in (("선택 전략", result.performance), ("계속 보유", result.baseline)):
                st.text(f"{name} · 모의 체결 {metrics['체결횟수']:,}회 · 총거래비용 {metrics['총거래비용']:,.0f}원")
            st.caption("전일 확정 종가로 비중을 정하고 다음 거래일 시가에 체결하는 과거 모의 계산입니다.")


def backtest_screen():
    try:
        prices, data = load_history(collector.last_complete_kr_day())
        public, approved, _, saved, grades = strategy_catalog(data)
    except StrategyError as exc:
        st.error(str(exc))
        return
    except (OSError, ValueError, KeyError):
        st.error("저장된 일봉이나 전략을 읽을 수 없습니다. 신호 화면에서 로컬 자료를 확인해 주세요.")
        return
    st.session_state.setdefault("backtest-strategy", st.session_state.get("registered-strategy", "팀"))
    st.session_state.setdefault("backtest-harness-value", st.session_state.get("signal-harness-value", ORIGINAL))
    with st.container(key="siggy-workspace"):
        left, right = st.columns([260, 1092], gap="medium")
    with left:
        choice = strategy_picker(public, approved, saved, grades, "backtest-strategy")
    name = STRATEGY if choice == "팀" else public[choice].name if choice in approved else choice.removeprefix("사용자:")
    oldest, latest = prices.index[1].date(), prices.index[-1].date()
    with right:
        with st.container(key="siggy-test-controls"):
            st.markdown("# 전략 백테스트")
            strategy_col, harness_col, period_col, action_col = st.columns([4, 4, 4, 3], vertical_alignment="bottom")
            with strategy_col:
                st.caption("선택한 전략")
                st.text(name)
            with harness_col:
                options = [ORIGINAL] if choice == "팀" else list(HARNESSES)
                preferred = st.session_state["backtest-harness-value"]
                harness = st.selectbox("하네스", options, index=options.index(preferred) if preferred in options else 0,
                                       key=f"backtest-harness-select-{'team' if choice == '팀' else 'strategy'}")
                st.session_state["backtest-harness-value"] = harness
            with period_col:
                periods = [DEVELOPMENT, "2024–2025"] if harness == TEAMMATE else list(TEST_PERIODS)
                period = st.selectbox("평가 기간", [*periods, "직접 지정"],
                                      key="backtest-teammate-period" if harness == TEAMMATE else "backtest-period")
            with action_col:
                submitted = st.button("백테스트 실행", type="primary", width="stretch", key="backtest-run")
            if period == "직접 지정":
                bounds = st.columns(2)
                lower = max(oldest, TEAMMATE_FIRST_DAY.date()) if harness == TEAMMATE else oldest
                upper = min(latest, TEAMMATE_LAST_DAY.date()) if harness == TEAMMATE else latest
                if lower > upper:
                    st.error("저장 일봉과 팀원 하네스의 지원 기간이 겹치지 않습니다.")
                    return
                start = bounds[0].date_input("시작일", value=max(lower, date(upper.year, 1, 1)),
                                             min_value=lower, max_value=upper, key=f"backtest-start-{harness == TEAMMATE}")
                end = bounds[1].date_input("종료일", value=upper, min_value=lower,
                                           max_value=upper, key=f"backtest-end-{harness == TEAMMATE}")
            else:
                start, end = TEST_PERIODS[period]
                end = latest if end is None else end
            st.caption("초기자금 1,000만 원 · 다음 거래일 시가 체결 · 편도 수수료 0.015% · 슬리피지 5원")
            if harness == TEAMMATE:
                st.caption("팀원 v6 지원 기간 2014-01-02 – 2025-12-30")
            settings = choice, harness, period, start, end
            if submitted:
                st.session_state.pop("backtest-result", None)
                try:
                    def spec_for_index(index):
                        if choice == "팀":
                            return TEAM
                        if choice in approved:
                            return public_specs(krx_sessions(index))[choice]
                        return parse_strategy(saved[name])

                    computed = run_backtest(prices, data, spec_for_index, start, end, harness)
                    st.session_state["backtest-result"] = (settings, computed)
                except StrategyError as exc:
                    st.error(str(exc))
                except (ArithmeticError, AssertionError, ValueError, KeyError):
                    st.error("백테스트를 계산할 수 없습니다. 선택한 전략과 저장 시세를 확인해 주세요.")
            previous = st.session_state.get("backtest-result")
            if previous and settings != previous[0]:
                st.warning("설정이 바뀌었습니다. 아래는 이전 실행 결과입니다.")
        if previous:
            backtest_result(previous[1], previous[0][2] == DEVELOPMENT)
        elif not submitted:
            with st.container(key="siggy-test-result"):
                st.info("전략과 기간을 고른 뒤 백테스트 실행을 누르면 계속 보유 결과와 비교할 수 있습니다.")


brand, view_control = st.columns([1, 10], vertical_alignment="center")
brand.html("""
<header class="siggy-brand"><img width="28" height="28" alt=""
    src="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 18 18'%3E%3Cpath d='m2 13 4-5 3 3 6-7' fill='none' stroke='white' stroke-width='1.6'/%3E%3C/svg%3E">Siggy</header>
""")
with view_control, st.container(key="siggy-view"):
    view = st.radio("화면", [SIGNALS, BACKTEST], horizontal=True, key="siggy-screen",
                    label_visibility="collapsed")

# 위젯이 다른 화면에 있을 때도 그 화면의 선택값을 유지한다.
if view != BACKTEST:
    for widget in ("backtest-period", "backtest-teammate-period",
                   "backtest-start-False", "backtest-end-False", "backtest-start-True", "backtest-end-True"):
        if widget in st.session_state:
            st.session_state[widget] = st.session_state[widget]

if view == BACKTEST:
    backtest_screen()
else:
    dashboard()
