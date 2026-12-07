"""agent 任务级评估器：完成度、路由、结论可核验性与有用性

与 eval/evaluators.py 的 NL2SQL 判分互补：
- 能程序化判断的维度（完成度、路由、数值可核验性）不交给模型；
- 只有分析报告才调用 LLM 评审，且结果只用于版本间趋势对比。
"""

import json
import math
import re
from types import SimpleNamespace

import pandas as pd

from assistant_core import ANALYSIS_STEP_GROUPS
from eval.agent_cases import reference_for
from eval.evaluators import sql_execution_match

REPORT_HEADINGS = ("## 核心结论", "## 证据", "## 建议", "## 置信度")
ANALYSIS_STEPS = [name for _, group in ANALYSIS_STEP_GROUPS for name, _ in group]

# 可核验性：日期、工号先摘出来单独判断，剩下的数字再按数值比对
DATE_TEXT = re.compile(
    r"\d{4}\s*年\s*\d{1,2}\s*月(?:\s*\d{1,2}\s*日)?|\d{4}-\d{1,2}(?:-\d{1,2})?"
)
ID_TEXT = re.compile(r"[A-Za-z]\d{5,}")
PERCENT_TEXT = re.compile(r"[-+]?\d[\d,]*\.?\d*\s*%")
NUMBER_TEXT = re.compile(r"[-+]?\d[\d,]*\.?\d*")

# 报告里常见的「前 5 名」「3 条建议」不是数据事实，不做核验
IGNORED_SMALL_INTEGERS = 12
IGNORED_YEAR_RANGE = (1900, 2100)

USEFULNESS_PROMPT = """你是业务数据分析报告的评审人。请只依据给出的数据概况与报告内容，
判断这份分析对用户是否真的有用，不要猜测未提供的信息。

用户问题：{query}
本次分析目标：{goal}
期望交付：{focus}

数据概况：
{data}

待评审报告：
{report}

评分维度（0-100 的整数）：
- relevance：是否回答了用户问题和本次分析目标；
- evidence：结论是否有数据支撑，是否引用了具体对象或数字；
- insight：是否指出了差异、原因或规律，而不是简单复述数据；
- actionability：建议是否具体、可执行。

综合 score 按 relevance 0.35、evidence 0.25、insight 0.2、actionability 0.2 加权。
只输出 JSON，不要输出其他说明：
{{"relevance": 0, "evidence": 0, "insight": 0, "actionability": 0, "score": 0, "reasons": ""}}"""


# ============================================================================
# 完成度与路由
# ============================================================================


def _check(checks, name, ok, detail=""):
    checks.append({"name": name, "ok": bool(ok), "detail": detail})


def evaluate_completion(case, result):
    """按用例类别检查交付物是否齐全；返回 0-1 分数

    只看「有没有交付」，不看内容好不好；内容质量由 usefulness 负责。
    """
    checks = []
    category = case["category"]
    error = result.get("error") or ""
    _check(checks, "无执行错误", not error, error[:200])

    if category == "取数":
        _check(checks, "生成可执行 SQL", bool(result.get("sql")))
        _check(checks, "返回数据行", result.get("rows", 0) > 0)
        _check(checks, "答复包含行数", "共返回" in (result.get("answer") or ""))

    elif category == "分析":
        steps = result.get("steps") or []
        report = result.get("report") or ""
        _check(
            checks,
            "完成全部分析步骤",
            set(ANALYSIS_STEPS).issubset(set(steps)),
            f"实际步骤：{steps}",
        )
        _check(checks, "生成分析报告", bool(report.strip()))
        missing = [heading for heading in REPORT_HEADINGS if heading not in report]
        _check(checks, "报告包含四段式标题", not missing, f"缺少：{missing}")
        _check(checks, "抽取出置信度", result.get("confidence") is not None)

    elif category == "图表":
        options = result.get("chart_options") or []
        has_series = all(option.get("series") for option in options)
        _check(checks, "返回数据行", result.get("rows", 0) > 0)
        _check(checks, "生成图表配置", bool(options), f"图表数：{len(options)}")
        _check(checks, "图表包含数据序列", bool(options) and has_series)

    elif category == "报告":
        delivered = bool(result.get("deck_files")) or bool(result.get("report_message"))
        _check(checks, "生成报告文件", delivered, result.get("report_message") or "")

    elif category == "澄清":
        _check(
            checks,
            "主动发起口径澄清",
            bool(result.get("clarify_asked")),
            "未出现 clarify 等待点",
        )
        _check(checks, "生成可执行 SQL", bool(result.get("sql")))
        _check(checks, "返回数据行", result.get("rows", 0) > 0)

    elif category == "闲聊":
        _check(checks, "给出引导回复", bool((result.get("guide") or "").strip()))

    passed = sum(1 for item in checks if item["ok"])
    failed = [item["name"] for item in checks if not item["ok"]]
    return {
        "score": round(passed / len(checks), 4) if checks else 0.0,
        "comment": "全部通过" if not failed else "未通过：" + "、".join(failed),
        "checks": checks,
    }


def evaluate_routing(case, result):
    """执行计划是否与期望一致"""
    expected = case.get("expected_tasks") or []
    actual = result.get("tasks") or []
    return {
        "score": 1.0 if actual == expected else 0.0,
        "comment": f"期望 {expected}，实际 {actual}",
    }


# ============================================================================
# 取数结果比对（复用 NL2SQL 评估器）
# ============================================================================


def evaluate_retrieval(case, result):
    """有黄金集引用的取数用例，复用执行结果比对"""
    if not case.get("source_id"):
        return {"score": None, "comment": "非取数比对用例"}
    reference = reference_for(case)
    if not reference:
        return {"score": 0.0, "comment": "缺少黄金集参考 SQL"}

    run = SimpleNamespace(
        inputs={"question": case["query"]},
        outputs={"sql": result.get("sql"), "params": result.get("params") or []},
    )
    example = SimpleNamespace(
        inputs={"question": case["query"]},
        outputs={
            "reference_sql": reference["reference_sql"],
            "key_columns": reference["key_columns"],
        },
    )
    outcome = sql_execution_match(run, example)
    return {
        "score": 1.0 if outcome["score"] >= 0.999 else 0.0,
        "comment": outcome["comment"],
    }


# ============================================================================
# 结论可核验性：报告里的数字/工号/日期能否在结果集中找到
# ============================================================================


def _round_tolerance(decimals):
    """按报告里的小数位给容差，覆盖四舍五入误差"""
    return 0.5 * (10 ** -decimals) + 1e-9


def _close(value, reference, decimals):
    return abs(value - reference) <= max(
        _round_tolerance(decimals), abs(reference) * 1e-6
    )


def _extend(candidates, values):
    """只收录有限数值，跳过 NaN / inf"""
    for value in values:
        if value is None or pd.isna(value):
            continue
        number = float(value)
        if math.isfinite(number):
            candidates.append(number)


def _numeric_candidates(df):
    """结果集里可用于核验的数值：单元格值 + 报告常用的派生统计量"""
    candidates = []
    if df is None:
        return candidates
    for column in df.columns:
        series = df[column]
        if pd.api.types.is_numeric_dtype(series):
            clean = series.dropna()
            values = [float(value) for value in clean]
            candidates.extend(values)
            if not values:
                continue
            low, high = min(values), max(values)
            mean = sum(values) / len(values)
            q1 = clean.quantile(0.25)
            q3 = clean.quantile(0.75)
            iqr = q3 - q1
            std = clean.std(ddof=0)
            _extend(
                candidates,
                [
                    low,
                    high,
                    sum(values),
                    mean,
                    high - low,
                    clean.median(),
                    q1,
                    q3,
                    iqr,
                    std,
                    clean.std(ddof=1),
                    # 箱线图上下界与 ±2σ 阈值也是报告里常见的可核验数字
                    q3 + 1.5 * iqr,
                    q1 - 1.5 * iqr,
                    mean + 2 * std,
                    mean - 2 * std,
                ],
            )
            if low:
                _extend(candidates, [high / low, mean / low])
            if mean:
                _extend(candidates, [high / mean])
            if pd.notna(std) and mean:
                candidates.append(std / mean)
        else:
            candidates.append(len(series.dropna().unique()))
    candidates.extend([len(df), len(df.columns)])
    return candidates


def _string_cells(df):
    """结果集里的文本单元格，用于核对工号"""
    if df is None:
        return set()
    cells = set()
    for column in df.columns:
        series = df[column]
        if pd.api.types.is_object_dtype(series) or pd.api.types.is_string_dtype(series):
            cells.update(str(value).strip() for value in series.dropna())
    return cells


def _plain_dates(text):
    """把 2026年9月 / 2026-09-21 统一成 2026-09 / 2026-09-21"""
    numbers = re.findall(r"\d+", text)
    if len(numbers) < 2:
        return None
    key = f"{int(numbers[0]):04d}-{int(numbers[1]):02d}"
    if len(numbers) >= 3:
        key += f"-{int(numbers[2]):02d}"
    return key


def _date_keys(df, query):
    """问题与结果集中出现过的日期键，用于判断报告里的日期是否在范围内"""
    keys = set()
    for match in DATE_TEXT.finditer(query or ""):
        key = _plain_dates(match.group(0))
        if key:
            keys.add(key)
    if df is not None:
        for column in df.columns:
            series = df[column]
            if pd.api.types.is_object_dtype(series) or pd.api.types.is_string_dtype(series):
                for value in series.dropna():
                    key = _plain_dates(str(value))
                    if key:
                        keys.add(key)
    return keys


def _number_supported(value, decimals, percent, candidates):
    """一个数字能否由结果集直接或换算得到（百分比、万元、元）"""
    for reference in candidates:
        if _close(value, reference, decimals):
            return True
        if _close(value, reference * 100, decimals):
            return True
        if not percent and _close(value, reference * 10000, decimals):
            return True
    return False


def _strip_confidence_section(text):
    """置信度是模型自评，不是数据事实，不参与可核验性统计"""
    for marker in ("## 置信度", "**置信度**", "置信度："):
        index = text.find(marker)
        if index != -1:
            return text[:index]
    return text


def evaluate_groundedness(case, result, df):
    """报告里的数字、工号、日期有多少能在本次结果集中找到

    score 是可核验占比；没有任何可核验声明时返回 None，不参与平均。
    """
    report = result.get("report") or ""
    if not report.strip():
        return {"score": None, "comment": "没有报告文本"}

    body = _strip_confidence_section(report)
    query = case.get("query") or ""
    masked = DATE_TEXT.sub(" ", body)
    masked = ID_TEXT.sub(" ", masked)

    claims = []

    for match in DATE_TEXT.finditer(body):
        key = _plain_dates(match.group(0))
        if key:
            claims.append(("date", key, match.group(0)))

    for value in ID_TEXT.findall(body):
        claims.append(("id", value.strip().upper(), value))

    for match in PERCENT_TEXT.finditer(masked):
        token = match.group(0).replace("%", "").replace(",", "").strip()
        try:
            value = float(token)
        except ValueError:
            continue
        decimals = len(token.split(".")[1]) if "." in token else 0
        claims.append(("num", (round(value, 6), True, decimals), match.group(0)))

    masked = PERCENT_TEXT.sub(" ", masked)
    for match in NUMBER_TEXT.finditer(masked):
        token = match.group(0).replace(",", "").strip()
        try:
            value = float(token)
        except ValueError:
            continue
        decimals = len(token.split(".")[1]) if "." in token else 0
        if decimals == 0:
            integer = int(value)
            if 0 <= integer <= IGNORED_SMALL_INTEGERS:
                continue
            if IGNORED_YEAR_RANGE[0] <= integer <= IGNORED_YEAR_RANGE[1]:
                continue
        claims.append(("num", (round(value, 6), False, decimals), match.group(0)))

    # 同一事实重复出现只算一次
    unique = {}
    for kind, key, text in claims:
        unique.setdefault((kind, key), text)
    if not unique:
        return {"score": None, "comment": "报告中没有可核验的数字、工号或日期"}

    candidates = _numeric_candidates(df)
    cells = _string_cells(df)
    dates = _date_keys(df, query)

    unsupported = []
    for (kind, key), text in unique.items():
        if kind == "num":
            value, percent, decimals = key
            supported = _number_supported(value, decimals, percent, candidates)
        elif kind == "id":
            supported = key in {cell.upper() for cell in cells}
        else:
            supported = any(
                date == key or date.startswith(key + "-") for date in dates
            )
        if not supported:
            unsupported.append(text)

    total = len(unique)
    supported = total - len(unsupported)
    comment = f"{supported}/{total} 项可在结果集中核验"
    if unsupported:
        comment += "；未找到：" + "、".join(unsupported[:5])
    return {"score": round(supported / total, 4), "comment": comment}


# ============================================================================
# 有用性：LLM 评审
# ============================================================================


def _extract_json(text):
    match = re.search(r"\{.*\}", text or "", re.S)
    if not match:
        return {}
    try:
        return json.loads(match.group(0))
    except json.JSONDecodeError:
        return {}


def _clamp_score(value):
    try:
        return max(0.0, min(100.0, float(value)))
    except (TypeError, ValueError):
        return None


def judge_usefulness(case, result, df, client, data_summary, chat=None):
    """用固定 rubric 评审分析报告，返回 0-1 分数

    评审失败时返回 None，不把评审故障算成模型质量问题。
    """
    report = result.get("report") or ""
    if not report.strip():
        return {"score": None, "comment": "没有报告文本，跳过评审"}
    if client is None and chat is None:
        return {"score": None, "comment": "未提供评审模型"}

    prompt = USEFULNESS_PROMPT.format(
        query=case.get("query", ""),
        goal=result.get("goal") or case.get("query", ""),
        focus=case.get("expected_focus", ""),
        data=data_summary or "（无数据概况）",
        report=report,
    )
    try:
        if chat is not None:
            content = chat(prompt)
        else:
            import nl2sql

            content = nl2sql.chat(prompt, client=client, temperature=0)
    except Exception as exc:
        return {"score": None, "comment": f"评审调用失败：{exc}"}

    data = _extract_json(content)
    score = _clamp_score(data.get("score"))
    if score is None:
        parts = [
            _clamp_score(data.get(name))
            for name in ("relevance", "evidence", "insight", "actionability")
        ]
        if all(part is not None for part in parts):
            relevance, evidence, insight, actionability = parts
            score = (
                relevance * 0.35
                + evidence * 0.25
                + insight * 0.2
                + actionability * 0.2
            )
    if score is None:
        return {"score": None, "comment": f"评审结果无法解析：{content[:150]}"}

    return {
        "score": round(score / 100, 4),
        "comment": str(data.get("reasons") or "")[:300],
    }
