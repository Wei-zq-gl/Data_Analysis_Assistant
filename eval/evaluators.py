"""NL2SQL 评估器：SQL 执行结果比对 + 结构启发式检查

这是给 LangSmith evaluate 用的 evaluator 集合。
每个 evaluator 接收 (run, example)，返回一个 dict，包含 score 和 comment。
"""
import re
import sqlite3
from typing import Any, Optional

import pandas as pd

from config import DATA_DB_PATH


# ============================================================================
# 工具函数
# ============================================================================


def _get_attr(obj: Any, name: str, default=None):
    """兼容 dict 和 Pydantic 对象的属性访问"""
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _to_dict(obj: Any) -> dict:
    """把 Pydantic 对象安全转成 dict"""
    if obj is None:
        return {}
    if isinstance(obj, dict):
        return obj
    if hasattr(obj, "model_dump"):
        return obj.model_dump()
    if hasattr(obj, "dict"):
        return obj.dict()
    return {k: v for k, v in vars(obj).items() if not k.startswith("_")}


def _strip_code_fence(sql: str) -> str:
    """去掉模型偶尔包的 markdown 代码块围栏"""
    text = (sql or "").strip()
    fenced = re.match(r"^```(?:sql|sqlite)?\s*(.*?)```$", text, re.S | re.I)
    return fenced.group(1).strip() if fenced else text


def _execute_sql(sql: str, params=None) -> Optional[pd.DataFrame]:
    """在 data.sqlite 上执行 SQL，成功返回 DataFrame，失败返回 None

    生成的 SQL 里过滤值与 limit 都是 ? 占位，必须连同 params 一起执行。
    """
    sql = _strip_code_fence(sql)
    if not re.match(r"^(SELECT|WITH)\b", sql, re.I):
        return None
    try:
        conn = sqlite3.connect(DATA_DB_PATH)
        conn.row_factory = sqlite3.Row
        df = pd.read_sql_query(sql, conn, params=params or [])
        conn.close()
        return df
    except Exception:
        return None


DATE_TIME_TEXT = re.compile(r"^(\d{4}-\d{2}-\d{2})[ T]00:00:00(?:\.0+)?$")
COLUMN_SPACE = re.compile(r"\s+")


def _norm_column(name) -> str:
    """列名归一：去掉空白与首尾引号，避免「总 回收金额」这类写法对不上"""
    return COLUMN_SPACE.sub("", str(name)).strip().strip('"`[]')


def _norm_value(value):
    """比对用的规范化值：空值统一为空串，数值按 6 位小数取整，日期去掉零时刻"""
    if pd.isna(value):
        return ""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return round(float(value), 6)
    text = str(value).strip()
    matched = DATE_TIME_TEXT.match(text)
    return matched.group(1) if matched else text


def _value_list(df: pd.DataFrame, column):
    """某列取值排序后的列表，用于列名不一致时按值集合找对应列"""
    return sorted((_norm_value(v) for v in df[column]), key=str)


def _match_columns(df_gen: pd.DataFrame, df_ref: pd.DataFrame, key_columns):
    """把参考 SQL 的关键列映射到模型 SQL 的列：先按列名，再按整列取值匹配

    模型给指标起的别名（回收金额 / 总回收金额）不影响评分，
    只有关键列的取值不一致才算错。
    """
    mapping = {}
    used = set()
    for key in key_columns:
        key_name = _norm_column(key)
        for column in df_gen.columns:
            if column in used:
                continue
            if _norm_column(column) == key_name:
                mapping[key] = column
                used.add(column)
                break
        if key in mapping:
            continue
        ref_values = _value_list(df_ref, key)
        for column in df_gen.columns:
            if column in used:
                continue
            if _value_list(df_gen, column) == ref_values:
                mapping[key] = column
                used.add(column)
                break
    return mapping


def _key_rows(df: pd.DataFrame, columns):
    """按指定列取行并排序；列顺序与行顺序都不参与比较"""
    rows = [
        tuple(_norm_value(v) for v in row)
        for row in df[columns].itertuples(index=False, name=None)
    ]
    return sorted(rows, key=lambda row: tuple(str(x) for x in row))


def _compare_frames(df_gen: pd.DataFrame, df_ref: pd.DataFrame, key_columns):
    """只比对关键列，返回 (状态, 说明)"""
    missing_ref = [c for c in key_columns if c not in df_ref.columns]
    if missing_ref:
        return "数据集错误", f"参考 SQL 缺少关键列 {missing_ref}"

    mapping = _match_columns(df_gen, df_ref, key_columns)
    missing_gen = [c for c in key_columns if c not in mapping]
    if missing_gen:
        return "缺少关键指标列", (
            f"模型未返回 {missing_gen}；模型实际列 {list(df_gen.columns)}"
        )

    if len(df_gen) != len(df_ref):
        return "行数不同", f"模型 {len(df_gen)} 行 vs 期望 {len(df_ref)} 行"

    gen_rows = _key_rows(df_gen, [mapping[c] for c in key_columns])
    ref_rows = _key_rows(df_ref, key_columns)
    if gen_rows == ref_rows:
        extra = [c for c in df_ref.columns if c not in set(key_columns)]
        if extra:
            return "匹配", f"关键列一致；参考 SQL 的辅助列 {extra} 不参与评分"
        return "匹配", "关键列一致"

    diff_index = [
        i for i, (gen_row, ref_row) in enumerate(zip(gen_rows, ref_rows))
        if gen_row != ref_row
    ][:3]
    samples = [
        f"第{i + 1}行 模型={gen_rows[i]} 期望={ref_rows[i]}"
        for i in diff_index
    ]
    return "值不同", "关键列取值不同：" + "；".join(samples)


# ============================================================================
# Evaluator 1: SQL 执行结果比对
# ============================================================================


def sql_execution_match(run: Any, example: Any) -> dict:
    """执行模型生成的 SQL 和 reference SQL，只比对用例声明的关键指标列

    score 0.0 / 1.0；列名、列顺序、辅助列都不参与评分，
    参考 SQL 的执行失败会单独标成「数据集错误」。
    """
    run_outputs = _to_dict(_get_attr(run, "outputs"))
    example_outputs = _to_dict(_get_attr(example, "outputs"))

    generated_sql = run_outputs.get("sql")
    generated_params = run_outputs.get("params") or []
    reference_sql = example_outputs.get("reference_sql")
    key_columns = example_outputs.get("key_columns") or []

    if not generated_sql or not generated_sql.strip():
        return {"score": 0.0, "comment": "模型未生成 SQL"}

    if not key_columns:
        return {"score": 0.0, "comment": "数据集错误：用例缺少 key_columns，需重建 dataset"}

    df_gen = _execute_sql(generated_sql, generated_params)
    if df_gen is None:
        return {"score": 0.0, "comment": "模型 SQL 执行失败（语法错误或引用不存在的表/列）"}

    df_ref = _execute_sql(reference_sql)
    if df_ref is None:
        return {"score": 0.0, "comment": "数据集错误：参考 SQL 执行失败"}

    status, detail = _compare_frames(df_gen, df_ref, key_columns)
    if status == "匹配":
        return {"score": 1.0, "comment": f"执行结果一致，{len(df_gen)} 行；{detail}"}
    if status == "数据集错误":
        return {"score": 0.0, "comment": f"数据集错误：{detail}"}
    return {"score": 0.0, "comment": f"{status}：{detail}"}


# ============================================================================
# Evaluator 2: 结构启发式检查
# ============================================================================


PROCESS_HINT_WORDS = ("触碰率", "渗透率", "电话码", "过程数据", "过程指标")
AMOUNT_RECOVERY_HINT = "金额回收率"
PROCESS_JOIN_TABLE = "过程数据_员工过程"


def _query_mentions_process(question: str) -> bool:
    """问题里是否涉及过程数据"""
    return any(word in question for word in PROCESS_HINT_WORDS) or PROCESS_JOIN_TABLE in question


def _sql_has_process_null_filter(sql: str) -> bool:
    """SQL 里是否包含过程数据的空行过滤（三列同时为空的排除）"""
    sql_lower = sql.lower()
    # 匹配 IS NOT NULL 的 OR 组合，或 AND (触碰率 IS NOT NULL OR ...) 这种
    has_touch = "触碰率" in sql and "IS NOT NULL" in sql
    has_seep = "渗透率" in sql and "IS NOT NULL" in sql
    has_phone = "电话码" in sql and "IS NOT NULL" in sql
    # 至少两个指标有 NOT NULL 过滤才算合格（三列同时为空行的场景）
    return sum([has_touch, has_seep, has_phone]) >= 2


# WHERE 子句截止于下一个子句关键字、右括号或语句结尾；覆盖 CTE 与尾置 WHERE
_WHERE_CLAUSE = re.compile(
    r"\bWHERE\b(.*?)(?=\bGROUP\s+BY\b|\bORDER\s+BY\b|\bHAVING\b|\bLIMIT\b|\bUNION\b|\)|;|$)",
    re.I | re.S,
)
# 对回收标志列的任何 WHERE 过滤都会缩小分母的统计范围
_RECOVERY_FLAG_FILTER = re.compile(
    r"是否回收\s*(?:<>|!=|NOT\s+IN\b|IN\b|LIKE\b|=)", re.I
)


def _sql_amount_recovery_has_no_where_filter(sql: str) -> Optional[bool]:
    """金额回收率的分母（SUM(期初金额)）是否被 是否回收 的 WHERE 过滤

    回收率口径：分母是全部案件的 SUM(期初金额)，所以任何一层 WHERE（含 CTE）
    对 是否回收 做过滤都会让分母失真；SELECT 里的 CASE WHEN 属于分子口径，不算。
    返回 True 表示正确，False 表示可疑，None 表示不涉及回收率。
    """
    compact = re.sub(r"\s+", "", sql)
    if "期初金额" not in compact or "回收率" not in compact:
        return None
    for clause in _WHERE_CLAUSE.findall(sql):
        if _RECOVERY_FLAG_FILTER.search(clause):
            return False
    return True


def sql_structure_check(run: Any, example: Any) -> dict:
    """业务口径启发式检查：过程数据过滤、回收率分母正确性

    每个检查项是 0.0 或 1.0，取平均作为 score。
    """
    run_outputs = _to_dict(_get_attr(run, "outputs"))
    run_inputs = _to_dict(_get_attr(run, "inputs"))
    example_inputs = _to_dict(_get_attr(example, "inputs"))

    generated_sql = run_outputs.get("sql")
    question = run_inputs.get("question") or example_inputs.get("question")

    if not generated_sql or not question:
        return {"score": 0.0, "comment": "缺少 SQL 或问题文本"}

    sql = _strip_code_fence(generated_sql)
    checks = []
    comments = []

    # 检查 1：过程数据查询是否过滤空行
    if _query_mentions_process(question):
        if _sql_has_process_null_filter(sql):
            checks.append(1.0)
            comments.append("过程数据空行过滤：OK")
        else:
            checks.append(0.0)
            comments.append("过程数据空行过滤：缺失，可能导致严重低估")

    # 检查 2：金额回收率分母口径
    recovery_check = _sql_amount_recovery_has_no_where_filter(sql)
    if recovery_check is False:
        checks.append(0.0)
        comments.append("金额回收率分母可能被  是否回收='是' 过滤了（口径错误）")
    elif recovery_check is True:
        checks.append(1.0)
        comments.append("金额回收率分母口径：OK")

    if not checks:
        # 不涉及任何启发式检查点，给满分（这些是"取数"类问题，只要 SQL 语法对就行）
        return {"score": 1.0, "comment": "不涉及启发式检查点"}

    score = sum(checks) / len(checks)
    return {"score": score, "comment": "; ".join(comments)}
