"""L1：黄金集评估器单测

评估器是黄金集的裁判，判错逻辑一旦失效，L3 会静默全绿。
这里用合成数据覆盖归一化、列映射、帧比对与两类打分分支。
"""

import sqlite3

import pandas as pd
import pytest

from eval import evaluators


# ---------------------------------------------------------------- 基础归一化


def test_norm_value_normalizes_empty_number_and_datetime():
    assert evaluators._norm_value(None) == ""
    assert evaluators._norm_value(pd.NA) == ""
    assert evaluators._norm_value(0.12345678) == 0.123457
    assert evaluators._norm_value("2025-01-01 00:00:00") == "2025-01-01"
    assert evaluators._norm_value(" 回收 ") == "回收"


def test_norm_column_removes_space_and_quotes():
    assert evaluators._norm_column(" 总 回收金额 ") == "总回收金额"
    assert evaluators._norm_column('"回收金额"') == "回收金额"


def test_strip_code_fence_handles_fenced_and_plain_sql():
    assert evaluators._strip_code_fence("```sql\nSELECT 1\n```") == "SELECT 1"
    assert evaluators._strip_code_fence("SELECT 1") == "SELECT 1"
    assert evaluators._strip_code_fence("") == ""


# ---------------------------------------------------------------- 列映射


def test_match_columns_prefers_same_name():
    ref = pd.DataFrame({"工号": ["A", "B"], "回收金额": [10, 20]})
    gen = pd.DataFrame({"工号": ["A", "B"], "回收金额": [10, 20]})

    assert evaluators._match_columns(gen, ref, ["工号", "回收金额"]) == {
        "工号": "工号",
        "回收金额": "回收金额",
    }


def test_match_columns_falls_back_to_value_sets():
    """模型给指标起了别名时，按整列取值找到对应列"""
    ref = pd.DataFrame({"工号": ["A", "B"], "回收金额": [10, 20]})
    gen = pd.DataFrame({"员工": ["A", "B"], "金额合计": [10, 20]})

    assert evaluators._match_columns(gen, ref, ["工号", "回收金额"]) == {
        "工号": "员工",
        "回收金额": "金额合计",
    }


def test_match_columns_does_not_reuse_one_column_for_two_keys():
    """两个关键列取值相同且只有一个候选列时，只能匹配上其中一个"""
    ref = pd.DataFrame({"工号": [1, 2], "序号": [1, 2]})
    gen = pd.DataFrame({"X": [1, 2]})

    mapping = evaluators._match_columns(gen, ref, ["工号", "序号"])

    assert len(mapping) == 1


# ---------------------------------------------------------------- 帧比对


def test_compare_frames_reports_row_count_mismatch():
    ref = pd.DataFrame({"工号": ["A"], "回收金额": [10]})
    gen = pd.DataFrame({"工号": ["A", "B"], "回收金额": [10, 20]})

    status, detail = evaluators._compare_frames(gen, ref, ["工号", "回收金额"])

    assert status == "行数不同"
    assert "1" in detail and "2" in detail


def test_compare_frames_accepts_alias_and_row_order():
    ref = pd.DataFrame({"工号": ["A", "B"], "回收金额": [10, 20]})
    gen = pd.DataFrame({"工号": ["B", "A"], "总回收金额": [20, 10]})

    status, _ = evaluators._compare_frames(gen, ref, ["工号", "回收金额"])

    assert status == "匹配"


def test_compare_frames_reports_value_diff_sample():
    ref = pd.DataFrame({"工号": ["A", "B"], "回收金额": [10, 20]})
    gen = pd.DataFrame({"工号": ["A", "B"], "回收金额": [10, 99]})

    status, detail = evaluators._compare_frames(gen, ref, ["工号", "回收金额"])

    assert status == "值不同"
    assert "99" in detail


def test_compare_frames_flags_broken_reference():
    ref = pd.DataFrame({"工号": ["A"]})
    gen = pd.DataFrame({"工号": ["A"]})

    status, _ = evaluators._compare_frames(gen, ref, ["工号", "回收金额"])

    assert status == "数据集错误"


# ---------------------------------------------------------------- 执行结果打分


@pytest.fixture
def eval_db(tmp_path, monkeypatch):
    """把评估器指向临时库，避免依赖真实 data.sqlite"""
    path = str(tmp_path / "eval.sqlite")
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE t (id INTEGER, amount INTEGER)")
    conn.executemany("INSERT INTO t VALUES (?, ?)", [(1, 10), (2, 20)])
    conn.commit()
    conn.close()
    monkeypatch.setattr(evaluators, "DATA_DB_PATH", path)
    return path


def _run(sql, params=None):
    return {"outputs": {"sql": sql, "params": params or []}}


def _example(reference_sql, key_columns):
    return {
        "outputs": {"reference_sql": reference_sql, "key_columns": key_columns}
    }


def test_sql_execution_match_scores_identical_result(eval_db):
    result = evaluators.sql_execution_match(
        _run("SELECT id, amount FROM t ORDER BY id"),
        _example("SELECT id, amount FROM t ORDER BY id", ["id", "amount"]),
    )

    assert result["score"] == 1.0


def test_sql_execution_match_zero_when_model_sql_fails(eval_db):
    result = evaluators.sql_execution_match(
        _run("SELECT nope FROM missing_table"),
        _example("SELECT id, amount FROM t", ["id", "amount"]),
    )

    assert result["score"] == 0.0
    assert "执行失败" in result["comment"]


def test_sql_execution_match_marks_dataset_error_when_reference_fails(eval_db):
    result = evaluators.sql_execution_match(
        _run("SELECT id, amount FROM t"),
        _example("SELECT * FROM missing_table", ["id"]),
    )

    assert result["score"] == 0.0
    assert "数据集错误" in result["comment"]


def test_sql_execution_match_zero_on_empty_sql(eval_db):
    result = evaluators.sql_execution_match(
        _run(""), _example("SELECT id FROM t", ["id"])
    )

    assert result["score"] == 0.0


def test_sql_execution_match_requires_key_columns(eval_db):
    result = evaluators.sql_execution_match(
        _run("SELECT id FROM t"), _example("SELECT id FROM t", [])
    )

    assert result["score"] == 0.0
    assert "key_columns" in result["comment"]


# ---------------------------------------------------------------- 业务口径打分


def _structure(question, sql):
    return evaluators.sql_structure_check(
        {"inputs": {"question": question}, "outputs": {"sql": sql}},
        {"inputs": {"question": question}, "outputs": {}},
    )


def test_structure_check_flags_missing_process_null_filter():
    result = _structure(
        "各员工触碰率",
        "SELECT 工号, 触碰率 FROM 过程数据_员工过程",
    )

    assert result["score"] == 0.0
    assert "空行过滤" in result["comment"]


def test_structure_check_passes_with_process_null_filter():
    result = _structure(
        "各员工触碰率",
        "SELECT 工号, 触碰率 FROM 过程数据_员工过程 "
        "WHERE 触碰率 IS NOT NULL OR 渗透率 IS NOT NULL",
    )

    assert result["score"] == 1.0


def test_structure_check_skips_when_no_checkpoint():
    result = _structure(
        "多少案件",
        "SELECT COUNT(*) FROM 结果指标汇总_员工业绩",
    )

    assert result["score"] == 1.0
    assert "不涉及" in result["comment"]


def test_recovery_rate_flags_where_filter_on_denominator():
    """分母 SUM(期初金额) 被 是否回收='是' 过滤时判为口径错误"""
    sql = (
        "SELECT 工号, SUM(期初金额) AS 期初金额, "
        "SUM(出催金额) * 1.0 / NULLIF(SUM(期初金额), 0) AS 金额回收率 "
        "FROM 结果指标汇总_员工业绩 WHERE 是否回收 = '是' GROUP BY 工号"
    )

    assert evaluators._sql_amount_recovery_has_no_where_filter(sql) is False


def test_recovery_rate_passes_without_where_filter():
    sql = (
        "SELECT SUM(期初金额) AS 期初金额, "
        "SUM(出催金额) * 1.0 / NULLIF(SUM(期初金额), 0) AS 金额回收率 "
        "FROM 结果指标汇总_员工业绩"
    )

    assert evaluators._sql_amount_recovery_has_no_where_filter(sql) is True


def test_recovery_rate_returns_none_when_not_involved():
    sql = "SELECT 工号, SUM(出催金额) AS 回收金额 FROM 结果指标汇总_员工业绩"

    assert evaluators._sql_amount_recovery_has_no_where_filter(sql) is None


def test_recovery_rate_flags_tail_where_without_following_clause():
    """WHERE 在语句末尾、后面没有 GROUP BY 等子句时同样要识别"""
    sql = (
        "SELECT SUM(期初金额) AS 期初金额, "
        "SUM(出催金额) * 1.0 / NULLIF(SUM(期初金额), 0) AS 金额回收率 "
        "FROM 结果指标汇总_员工业绩 WHERE 是否回收 = '是'"
    )

    assert evaluators._sql_amount_recovery_has_no_where_filter(sql) is False


def test_recovery_rate_flags_where_before_semicolon():
    sql = (
        "SELECT SUM(期初金额) AS 期初金额, "
        "SUM(出催金额) * 1.0 / NULLIF(SUM(期初金额), 0) AS 金额回收率 "
        "FROM 结果指标汇总_员工业绩 WHERE 是否回收 = '是';"
    )

    assert evaluators._sql_amount_recovery_has_no_where_filter(sql) is False


def test_recovery_rate_flags_cte_where_filter():
    """CTE 里过滤 是否回收 同样会缩小外层分母的统计范围"""
    sql = (
        "WITH base AS (SELECT * FROM 结果指标汇总_员工业绩 WHERE 是否回收 = '是') "
        "SELECT 工号, SUM(期初金额) AS 期初金额, "
        "SUM(出催金额) * 1.0 / NULLIF(SUM(期初金额), 0) AS 金额回收率 "
        "FROM base GROUP BY 工号"
    )

    assert evaluators._sql_amount_recovery_has_no_where_filter(sql) is False


def test_recovery_rate_ignores_case_when_in_select():
    """分子的 CASE WHEN 是否回收='是' 属于正确写法，不能被误判"""
    sql = (
        "SELECT SUM(出催金额) AS 回收金额, "
        "SUM(出催金额) * 1.0 / NULLIF(SUM(期初金额), 0) AS 金额回收率, "
        "COUNT(CASE WHEN 是否回收 = '是' THEN 1 END) * 1.0 / NULLIF(COUNT(*), 0) AS 案件回收率 "
        "FROM 结果指标汇总_员工业绩 "
        "WHERE 日期 >= '2025-01-01' AND 日期 < '2026-01-01'"
    )

    assert evaluators._sql_amount_recovery_has_no_where_filter(sql) is True
