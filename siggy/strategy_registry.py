"""전략 파일 형식, 등록 검사, 로컬 등록부."""
import ast
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from collector import DATA

ALLOWED_COLS = frozenset(("o", "h", "l", "c", "v", "vix", "vix3m"))
DB = DATA / "strategies.sqlite3"
MAX_SOURCE_BYTES = 64_000
FORMS = {"name", "source", "needs", "exec_mode", "on_rule", "params"}
SAFE_BUILTINS = {f.__name__: f for f in (abs, bool, enumerate, float, int, len, max, min, range, round, sum, zip)}
SAFE_ATTRS = set("""
Series abs all any argmax argmin astype between clip copy count cummax cummin cumprod cumsum
diff ewm expanding fillna ffill gt ge iloc index isna le loc lt mask max mean median min
ne notna pct_change quantile rank rolling shift std sum to_numpy var where
h l c o v vix vix3m
""".split())
MODULE_ATTRS = {
    "pd": {"Series", "isna", "notna"},
    "np": {"abs", "clip", "exp", "isfinite", "log", "maximum", "minimum", "nan", "sign", "sqrt", "where"},
}
SAFE_NODES = (
    ast.Assign, ast.AugAssign, ast.Expr, ast.If, ast.For, ast.Return, ast.Pass,
    ast.Break, ast.Continue, ast.Name, ast.Constant, ast.Attribute, ast.Subscript,
    ast.Slice, ast.List, ast.Tuple, ast.Dict, ast.Set, ast.Load, ast.Store,
    ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare, ast.IfExp, ast.Call, ast.keyword,
    ast.operator, ast.unaryop, ast.boolop, ast.cmpop,
)


class StrategyError(ValueError):
    pass


@dataclass(frozen=True)
class StrategySpec:
    name: str
    source: str
    fn: Callable
    needs: frozenset[str]
    exec_mode: str
    on_rule: str
    params: dict = field(default_factory=dict)


def _check_body(fn):
    for statement in fn.body:
        for node in ast.walk(statement):
            if not isinstance(node, SAFE_NODES):
                raise StrategyError(f"{node.lineno}행: 지원하지 않는 Python 구문입니다.")
            if isinstance(node, ast.Name) and node.id.startswith("_"):
                raise StrategyError(f"{node.lineno}행: 밑줄로 시작하는 이름에는 접근할 수 없습니다.")
            if isinstance(node, ast.Attribute):
                root = node.value.id if isinstance(node.value, ast.Name) else ""
                allowed = MODULE_ATTRS.get(root, SAFE_ATTRS)
                if node.attr not in allowed or isinstance(node.ctx, ast.Store):
                    raise StrategyError(f"{node.lineno}행: 허용하지 않는 속성이나 함수입니다.")
            if not isinstance(node, ast.Call):
                continue
            target = node.func
            if isinstance(target, ast.Name):
                if target.id not in SAFE_BUILTINS:
                    raise StrategyError(f"{node.lineno}행: 지원하지 않는 함수 호출입니다.")
            elif not isinstance(target, ast.Attribute):
                raise StrategyError(f"{node.lineno}행: 동적 함수 호출은 지원하지 않습니다.")
            if isinstance(target, ast.Attribute) and target.attr == "shift":
                periods = next((k.value for k in node.keywords if k.arg == "periods"),
                               node.args[0] if node.args else ast.Constant(1))
                try:
                    lag = ast.literal_eval(periods)
                except (ValueError, TypeError):
                    lag = None
                if type(lag) is not int or lag < 0:
                    raise StrategyError(f"{node.lineno}행: C4 미래 정보 검사에서 음수 또는 동적 shift를 허용하지 않습니다.")
                if lag == 1:
                    raise StrategyError(f"{node.lineno}행: 형식상 shift(1)은 사용할 수 없습니다.")


def parse_strategy(source: str):
    """허용된 선언과 계산 함수 한 개만 전략 파일에서 읽는다."""
    if len(source.encode("utf-8")) > MAX_SOURCE_BYTES:
        raise StrategyError("전략 파일은 UTF-8 텍스트 64KB까지 등록할 수 있습니다.")
    try:
        tree = ast.parse(source, filename="strategy.py")
    except (SyntaxError, ValueError) as exc:
        raise StrategyError(f"전략 파일에 Python 구문 오류가 있습니다 ({getattr(exc, 'lineno', None) or '?'}행).") from None
    metadata, fn = {}, None
    for index, node in enumerate(tree.body):
        if index == 0 and isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            continue
        if isinstance(node, ast.Import) and all((a.name, a.asname) in (("pandas", "pd"), ("numpy", "np")) for a in node.names):
            continue
        if isinstance(node, ast.FunctionDef) and node.name == "fn" and fn is None:
            fn = node
            continue
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            key = node.targets[0].id
            if key in FORMS and key not in metadata:
                try:
                    metadata[key] = ast.literal_eval(node.value)
                except (ValueError, TypeError):
                    raise StrategyError(f"{key}에는 고정 값만 넣어 주세요.") from None
                continue
        raise StrategyError(f"{node.lineno}행: 파일 맨 위에는 지정된 메타데이터와 fn 함수만 올 수 있습니다.")
    if fn is None or (FORMS - {"params", "source"}) - metadata.keys():
        raise StrategyError("name, needs, exec_mode, on_rule과 fn(D, **params)가 필요합니다.")
    args = fn.args
    if (fn.decorator_list or args.posonlyargs or [a.arg for a in args.args] != ["D"] or
            args.defaults or args.vararg or args.kwonlyargs or
            args.kwarg is None or args.kwarg.arg != "params"):
        raise StrategyError("함수 형식은 fn(D, **params)입니다.")
    if metadata.get("source", "사용자") != "사용자":
        raise StrategyError("업로드하는 전략의 source는 사용자입니다.")
    needs = metadata["needs"]
    if not isinstance(needs, (tuple, list, set)) or not all(isinstance(k, str) for k in needs):
        raise StrategyError("needs에는 사용할 열 이름을 문자열 목록으로 적어 주세요.")
    _check_body(fn)
    # 서명 표기는 실행하지 않는다. 본문과 명시한 메타데이터만 사용한다.
    fn.returns = args.args[0].annotation = args.kwarg.annotation = None
    scope = {"__builtins__": SAFE_BUILTINS, "pd": pd, "np": np}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), "strategy.py", "exec"), scope)
    return StrategySpec(metadata["name"], "사용자", scope["fn"], frozenset(needs),
                        metadata["exec_mode"], metadata["on_rule"], metadata.get("params", {}))


def evaluate(spec, data):
    missing = spec.needs - set(data.columns)
    if missing:
        raise StrategyError(f"필요한 시세 열이 없습니다: {', '.join(sorted(missing))}")
    try:
        result = spec.fn(data.loc[:, sorted(spec.needs)].copy(), **spec.params)
    except KeyError as exc:
        key = exc.args[0] if exc.args else None
        if isinstance(key, str) and key in ALLOWED_COLS - spec.needs:
            raise StrategyError(f"needs에 선언하지 않은 열을 썼습니다: {key}") from None
        raise StrategyError("전략 실행 중 선언한 입력 열 또는 파라미터를 확인해 주세요.") from None
    except (AttributeError, TypeError, ValueError, IndexError, ZeroDivisionError):
        raise StrategyError("전략 실행 중 오류가 발생했습니다. 입력 열과 함수 계산을 확인해 주세요.") from None
    if not isinstance(result, pd.Series) or not result.index.equals(data.index):
        raise StrategyError("출력은 입력과 날짜가 같은 pandas.Series여야 합니다.")
    if not (pd.api.types.is_float_dtype(result) or pd.api.types.is_integer_dtype(result)
            or pd.api.types.is_bool_dtype(result)):
        raise StrategyError("출력 비중은 숫자여야 합니다.")
    if result.isna().any():
        raise StrategyError("출력 비중에 결측값(NaN)이 있습니다.")
    result = result.astype(float)
    if not result.between(0, 1).all():
        raise StrategyError("출력 비중은 모두 0–1 범위여야 합니다.")
    return result


def register(spec, data):
    if (not isinstance(spec.name, str) or not spec.name.strip() or len(spec.name) > 60 or
            any(not c.isprintable() for c in spec.name)):
        raise StrategyError("전략 이름은 비어 있지 않은 한 줄, 60자 이하여야 합니다.")
    if spec.source not in ("자체", "공개", "사용자"):
        raise StrategyError("알 수 없는 전략 출처입니다.")
    if spec.exec_mode not in ("change", "kappa", "monthly") or spec.on_rule not in ("positive", "half", "cont"):
        raise StrategyError("exec_mode 또는 on_rule이 정해진 값과 다릅니다.")
    if not isinstance(spec.params, dict) or not all(isinstance(k, str) for k in spec.params):
        raise StrategyError("params는 이름을 키로 하는 dict여야 합니다.")
    if spec.needs - ALLOWED_COLS:
        raise StrategyError(f"지원하지 않는 입력 열: {', '.join(sorted(spec.needs - ALLOWED_COLS))}")
    dates = data.index
    if not isinstance(dates, pd.DatetimeIndex) or dates.hasnans or not dates.is_unique or not dates.is_monotonic_increasing or len(dates) < 2:
        raise StrategyError("표에는 중복 없이 시간순으로 정렬된 일봉이 최소 2개 필요합니다.")

    full = evaluate(spec, data)
    # 팀 C4의 접두 구간 비교를 전 구간과 최신 거래일에서 수행한다.
    cuts = set(np.linspace(0, len(dates) - 2, min(20, len(dates) - 1), dtype=int))
    cuts.update(range(max(0, len(dates) - 6), len(dates) - 1))
    for end in sorted(cuts):
        try:
            partial = evaluate(spec, data.iloc[:end + 1])
        except StrategyError as exc:
            raise StrategyError(f"C4 검사 실패 ({dates[end]:%Y-%m-%d}): {exc}") from None
        if not np.allclose(full.iloc[:end + 1], partial, rtol=0, atol=1e-12):
            raise StrategyError(f"C4 미래 정보 사용 의심: {dates[end]:%Y-%m-%d}까지 자르면 과거 비중이 달라집니다.")
    return full


def registered_sources(path=DB):
    if not path.exists():
        return {}
    with closing(sqlite3.connect(path)) as db:
        return dict(db.execute("SELECT name, body FROM strategies ORDER BY name"))


def register_user(source, data, path=DB):
    spec = parse_strategy(source)
    register(spec, data)
    if spec.name == "drp+VIX":
        raise StrategyError("팀 전략과 다른 이름을 사용해 주세요.")
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS strategies (
            name TEXT PRIMARY KEY, body TEXT NOT NULL,
            registered_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
        try:
            db.execute("INSERT INTO strategies (name, body) VALUES (?, ?)", (spec.name, source))
        except sqlite3.IntegrityError:
            raise StrategyError("이미 등록한 전략 이름입니다. 이름을 바꿔 주세요.") from None
    return spec.name
