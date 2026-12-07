"""L1：图表标题、列选择与 echarts 配置

图表相关逻辑全部是纯函数，输入 DataFrame 与用户原话即可断言。
"""

import pandas as pd
import pytest

import assistant_core as core
from tests.conftest import DF


def test_chart_title_cleans_user_query():
    """单图标题直接取清洗后的用户原话，不再调用模型"""
    assert core.chart_title("画2026年月度回收趋势折线图", ["回收率"], "月份") == "2026年月度回收趋势"


def test_chart_title_keeps_ranking_words():
    """只去可视化措辞，排名、前5这类信息要保留"""
    assert core.chart_title("各员工回收金额排名前5的柱状图", ["回收金额"], "工号") == "各员工回收金额排名前5"


def test_chart_title_strips_trailing_particle():
    """去掉噪音词后残留的「和」等连接词要一并清掉"""
    assert (
        core.chart_title("2026年9月的员工业绩数据和对比图", ["期初金额"], "工号")
        == "2026年9月的员工业绩数据"
    )


def test_chart_title_multi_prefixes_time_and_axis():
    """多图时用「时间前缀 + 横轴 + 指标」保证每张图可区分"""
    assert (
        core.chart_title("分别画2026年回收金额和回收率", ["回收金额"], "工号", multi=True)
        == "2026年工号的回收金额"
    )
    assert (
        core.chart_title("分别画2026年回收金额和回收率", ["回收率"], "工号", multi=True)
        == "2026年工号的回收率"
    )


def test_chart_title_multi_without_time():
    """多图问题里没有时间词时省掉时间前缀"""
    assert (
        core.chart_title("分别画回收金额和回收率的图", ["回收金额"], "工号", multi=True)
        == "工号的回收金额"
    )


def test_chart_title_multi_strips_metric_prefix():
    """多图标题里的指标名去掉「平均」等聚合前缀"""
    assert (
        core.chart_title("分别画触碰率和电话码", ["平均触碰率"], "月份", multi=True)
        == "月份的触碰率"
    )


def test_chart_title_falls_back_to_column_template_when_cleaned_empty():
    """清洗后为空才退回列名模板"""
    assert core.chart_title("画个图", ["回收率"], "月份") == "月份的回收率"


def test_chart_title_truncates_to_24_chars():
    """过长的标题统一截断到 24 字"""
    title = core.chart_title("画" + "回收金额" * 20 + "折线图", ["回收金额"], "工号")

    assert len(title) == 24


def test_select_chart_columns_defaults_to_initial_amount_and_rate():
    """用户没点名指标时，业绩图默认只画期初金额和回收率"""
    df = pd.DataFrame(
        {
            "工号": ["a"],
            "期初金额": [1100.0],
            "回收金额": [500.0],
            "金额回收率": [0.45],
            "案件数": [3],
        }
    )

    assert core.select_chart_columns(df, "2026年9月的员工业绩数据和对比图。") == [
        "期初金额",
        "金额回收率",
    ]


def test_select_chart_columns_respects_explicit_metrics():
    """用户明确点名指标时按用户要求，且「回收率」能匹配到「金额回收率」"""
    df = pd.DataFrame(
        {
            "工号": ["a"],
            "期初金额": [1100.0],
            "回收金额": [500.0],
            "金额回收率": [0.45],
            "案件数": [3],
        }
    )

    assert core.select_chart_columns(df, "画回收金额和案件数的对比图") == ["回收金额", "案件数"]
    assert core.select_chart_columns(df, "画期初金额和回收率的图") == ["期初金额", "金额回收率"]


def test_select_chart_columns_matches_aliased_metric_names():
    """SQL 别名带「平均」前缀时，仍要按用户点名的指标选列"""
    df = pd.DataFrame(
        {
            "月份": ["2026-01"],
            "平均触碰率": [0.75],
            "平均渗透率": [2.4],
            "平均电话码": [150.0],
        }
    )

    assert core.select_chart_columns(df, "画触碰率、渗透率和电话码的月度趋势图") == [
        "平均触碰率",
        "平均渗透率",
        "平均电话码",
    ]


def test_select_chart_columns_without_numeric_columns_returns_empty():
    """没有数值列时返回空列表，交给图表配置阶段报错"""
    assert core.select_chart_columns(pd.DataFrame({"工号": ["a"]}), "画图") == []


def test_plan_chart_columns_keeps_combined_request_in_one_chart():
    """没有分别画的要求时，多个指标仍放在同一张图"""
    df = pd.DataFrame(
        {"工号": ["a"], "期初金额": [1100.0], "回收金额": [500.0], "金额回收率": [0.45]}
    )

    assert core.plan_chart_columns(df, "画期初金额和回收率的对比图") == [["期初金额", "金额回收率"]]


def test_plan_chart_columns_splits_when_user_wants_separate_charts():
    """分别画图时每个指标独立成一张"""
    df = pd.DataFrame(
        {"工号": ["a"], "期初金额": [1100.0], "回收金额": [500.0], "金额回收率": [0.45]}
    )

    assert core.plan_chart_columns(df, "分别画期初金额和回收率的图") == [
        ["期初金额"],
        ["金额回收率"],
    ]
    assert core.plan_chart_columns(df, "画期初金额图、回收金额图和回收率图") == [
        ["期初金额"],
        ["回收金额"],
        ["金额回收率"],
    ]


def test_plan_chart_columns_splits_on_single_metric_wording():
    """「单独」「每张」等措辞同样触发拆图"""
    df = pd.DataFrame({"工号": ["a"], "期初金额": [1100.0], "金额回收率": [0.45]})

    assert core.plan_chart_columns(df, "单独画期初金额和回收率") == [["期初金额"], ["金额回收率"]]


def test_plan_chart_columns_uses_default_metrics_when_unspecified():
    """没点名指标时仍按默认口径，且只有一张图"""
    df = pd.DataFrame({"工号": ["a"], "期初金额": [1100.0], "金额回收率": [0.45], "案件数": [3]})

    assert core.plan_chart_columns(df, "2026年9月的员工业绩数据和对比图。") == [
        ["期初金额", "金额回收率"]
    ]


def test_build_chart_option_uses_line_for_month_column():
    """横轴是月份这类时间字段时用折线图"""
    df = pd.DataFrame({"月份": ["2026-01", "2026-02"], "平均触碰率": [0.7, 0.8]})

    option = core.build_chart_option(df, "月度趋势")

    assert option["series"][0]["type"] == "line"
    assert option["title"]["text"] == "月度趋势"


def test_build_chart_option_uses_bar_for_category_axis():
    """横轴是工号等分类字段时用柱状图"""
    option = core.build_chart_option(DF, "回收金额")

    assert option["series"][0]["type"] == "bar"
    assert option["xAxis"]["name"] == "工号"


def test_build_chart_option_without_numeric_column_raises():
    """没有数值列时直接报错，而不是画一张空图"""
    with pytest.raises(ValueError, match="数值列"):
        core.build_chart_option(pd.DataFrame({"工号": ["a"]}), "标题")


def test_build_chart_option_line_has_no_wan_axis():
    """非金额字段的图表不能标成万元"""
    df = pd.DataFrame({"月份": ["2026-01", "2026-02"], "平均触碰率": [0.7, 0.8]})

    assert core.build_chart_option(df, "月度趋势")["yAxis"][0].get("name") != "万元"


def test_build_chart_option_uses_second_axis_for_rates():
    """金额与比率量级相差太大，比率走右侧轴用折线展示"""
    df = pd.DataFrame(
        {"工号": ["a", "b"], "回收金额": [153.69, 80.0], "金额回收率": [0.45, 0.38]}
    )

    option = core.build_chart_option(df, "对比")

    assert len(option["yAxis"]) == 2
    assert option["yAxis"][1]["name"] == "回收率(%)"
    assert option["yAxis"][1]["axisLabel"]["formatter"] == "{value}%"
    rate_series = next(s for s in option["series"] if s["name"] == "金额回收率")
    assert rate_series["type"] == "line"
    assert rate_series["yAxisIndex"] == 1
    assert rate_series["data"] == [45.0, 38.0]
    assert rate_series["label"]["formatter"] == "{c}%"
    assert rate_series["label"]["position"] == "bottom"


def test_build_chart_option_moves_overlapping_labels():
    """标签重叠时自动错位，避免数据和文字叠在一起"""
    option = core.build_chart_option(DF, "回收金额")

    assert all(series["labelLayout"]["moveOverlap"] == "shiftY" for series in option["series"])


def test_build_chart_option_rounds_rate_to_one_decimal():
    """比率展示要四舍五入保留一位小数"""
    df = pd.DataFrame({"月份": ["2026-01"], "回收率": [0.261703]})

    assert core.build_chart_option(df, "趋势")["series"][0]["data"] == [26.2]


def test_build_chart_option_single_axis_when_only_rates():
    """只有比率列时不需要第二根轴"""
    df = pd.DataFrame({"月份": ["2026-01", "2026-02"], "平均触碰率": [0.7, 0.8]})

    option = core.build_chart_option(df, "月度趋势")

    assert len(option["yAxis"]) == 1
    assert option["yAxis"][0]["name"] == "率(%)"
    assert option["series"][0]["yAxisIndex"] == 0
    assert option["series"][0]["data"] == [70.0, 80.0]


def test_build_chart_option_shows_data_labels():
    """图表上每个系列都要显示数据值，柱形的值放在柱子上面"""
    option = core.build_chart_option(DF, "回收金额")

    assert all(series["label"]["show"] is True for series in option["series"])
    assert option["series"][0]["label"]["position"] == "top"


def test_build_chart_option_puts_process_metrics_on_primary_axis():
    """过程数据图：触碰率、渗透率走主坐标轴，电话码走次坐标轴"""
    df = pd.DataFrame(
        {
            "月份": ["2026-01", "2026-02"],
            "触碰率": [0.7, 0.8],
            "渗透率": [2.3, 2.5],
            "电话码": [150, 160],
        }
    )

    option = core.build_chart_option(df, "过程趋势")

    assert len(option["yAxis"]) == 2
    assert option["yAxis"][0]["name"] == "率(%)"
    assert option["yAxis"][1]["name"] == "电话码"
    series = {item["name"]: item for item in option["series"]}
    assert series["触碰率"]["yAxisIndex"] == 0
    assert series["渗透率"]["yAxisIndex"] == 0
    assert series["电话码"]["yAxisIndex"] == 1
    assert series["触碰率"]["data"] == [70.0, 80.0]
    assert series["电话码"]["data"] == [150, 160]


def test_build_chart_option_rounds_value_columns_to_two_decimals():
    """非比率数值列也要收窄到两位小数，避免长小数糊在图上"""
    df = pd.DataFrame({"月份": ["2026-01"], "电话码": [148.5893470790378]})

    assert core.build_chart_option(df, "趋势")["series"][0]["data"] == [148.59]


def test_build_chart_option_honors_selected_columns():
    """传入列白名单时，只画选中的数值列"""
    df = pd.DataFrame({"工号": ["a"], "回收金额": [100.0], "案件数": [3]})

    option = core.build_chart_option(df, "对比", columns=["回收金额"])

    assert [series["name"] for series in option["series"]] == ["回收金额"]
    assert option["legend"]["data"] == ["回收金额"]
