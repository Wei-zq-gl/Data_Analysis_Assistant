"""L1：取数结果的中文摘要

摘要不调用模型，所有数字必须来自结果表本身。
"""

import pandas as pd

import nl2sql


def test_summarize_single_row():
    """单行汇总：带范围前缀，比率与金额按中文习惯格式化"""
    df = pd.DataFrame({"回收率": [0.276], "回收金额": [1234000], "期初金额": [4470000]})
    spec = {
        "metrics": ["recovery_rate", "recovery_amount", "opening_amount"],
        "dimensions": [],
        "filters": [{"field": "月份", "op": "=", "value": "2026-09"}],
    }

    summary = nl2sql.summarize_result(spec, df)

    assert "2026 年 9 月" in summary
    assert "27.6%" in summary
    assert "123.4 万" in summary


def test_summarize_grouped_rows():
    """分组结果：组数、最高/最低与中位数都来自数据"""
    df = pd.DataFrame(
        {"工号": ["N020101", "N020102", "N020103"], "回收金额": [100000, 500000, 300000]}
    )
    spec = {"metrics": ["recovery_amount"], "dimensions": ["工号"]}

    summary = nl2sql.summarize_result(spec, df)

    assert "共 3 组" in summary
    assert "N020102" in summary
    assert "中位数 30.0 万" in summary


def test_summarize_trend_rows():
    """趋势结果：覆盖期数、首尾变化与峰谷位置"""
    df = pd.DataFrame(
        {"月份": ["2026-01", "2026-02", "2026-03"], "回收金额": [1000000, 1600000, 1200000]}
    )
    spec = {"metrics": ["recovery_amount"], "dimensions": ["月份"]}

    summary = nl2sql.summarize_result(spec, df)

    assert "覆盖 3 期" in summary
    assert "2026-01" in summary
    assert "峰值在 2026-02" in summary
    assert "谷值在 2026-01" in summary


def test_summarize_trend_reports_flat():
    """首尾相同时用「持平于」而不是上升到/下降"""
    df = pd.DataFrame({"月份": ["2026-01", "2026-02"], "回收金额": [100, 100]})
    spec = {"metrics": ["recovery_amount"], "dimensions": ["月份"]}

    assert "持平于" in nl2sql.summarize_result(spec, df)


def test_summarize_year_dimension():
    """年份维度同样按时间序列描述覆盖期数"""
    df = pd.DataFrame({"年份": [2025, 2026], "回收金额": [100, 200]})
    spec = {"metrics": ["recovery_amount"], "dimensions": ["年份"]}

    summary = nl2sql.summarize_result(spec, df)

    assert "覆盖 2 期" in summary
    assert "2025" in summary


def test_summarize_detail_rows():
    """明细结果：行数、涉及列与数值范围"""
    df = pd.DataFrame({"日期": ["2026-09-01", "2026-09-02"], "触碰率": [0.5, 0.7]})
    spec = {"metrics": ["touch_rate"], "dimensions": ["日期"]}

    summary = nl2sql.summarize_result(spec, df)

    assert "共 2 行" in summary
    assert "范围 50.0%~70.0%" in summary
    assert "均值 60.0%" in summary


def test_summarize_amount_in_wan_flag():
    """上层已换算成万元时按万元展示，不再重复除以一万"""
    df = pd.DataFrame({"回收金额": [123.4]})
    spec = {"metrics": ["recovery_amount"], "dimensions": []}

    assert "123.4 万" in nl2sql.summarize_result(spec, df, amount_in_wan=True)


def test_summarize_single_row_without_numeric():
    """单行且既无维度也无数值列时不拼空数字"""
    df = pd.DataFrame({"备注": ["a"]})
    spec = {"metrics": ["case_count"], "dimensions": []}

    assert nl2sql.summarize_result(spec, df) == "当前范围查询返回 1 行结果。"


def test_summarize_single_row_infers_dimension_from_columns():
    """spec 没给维度时按结果列名推断，单行分组结果只报行数"""
    df = pd.DataFrame({"工号": ["a"]})
    spec = {"metrics": ["case_count"], "dimensions": []}

    assert nl2sql.summarize_result(spec, df) == "共 1 行结果。"


def test_summarize_rows_without_metric():
    """有多行但没有可描述的数值列时只报行数"""
    df = pd.DataFrame({"工号": ["a", "b"]})
    spec = {"metrics": ["case_count"], "dimensions": ["工号"]}

    assert nl2sql.summarize_result(spec, df) == "共 2 行结果。"


def test_summarize_empty_result():
    """空结果给出明确说明，不拼出无意义的数字"""
    assert nl2sql.summarize_result(None, pd.DataFrame()) == "查询未返回数据。"
