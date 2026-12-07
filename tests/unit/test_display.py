"""L1：展示层格式化与数据概况

金额换万元、比率转百分号、步骤上下文压缩都在这里验证。
"""

import pandas as pd
import pytest

import assistant_core as core


@pytest.mark.parametrize(
    "seconds, expected",
    [(0, "用时 0.0 秒"), (12.34, "用时 12.3 秒"), (60, "用时 60.0 秒")],
)
def test_format_elapsed(seconds, expected):
    """每轮结束显示用时，统一保留一位小数"""
    assert core.format_elapsed(seconds) == expected


def test_convert_amounts_to_wan_rounds_half_up():
    """金额列按万元换算并四舍五入保留两位，非金额列不动，原表不被修改"""
    df = pd.DataFrame({"出催金额": [1536895, 1536850], "回收率": [0.8, 0.9]})

    converted = core.convert_amounts_to_wan(df)

    assert converted["出催金额"].tolist() == [153.69, 153.69]
    assert converted["回收率"].tolist() == [0.8, 0.9]
    assert df["出催金额"].tolist() == [1536895, 1536850]


def test_convert_amounts_skips_rate_columns():
    """名称同时含「金额」和「率」的是比率，不能按万元换算"""
    df = pd.DataFrame({"回收金额": [1536895], "金额回收率": [0.45]})

    converted = core.convert_amounts_to_wan(df)

    assert converted["回收金额"].tolist() == [153.69]
    assert converted["金额回收率"].tolist() == [0.45]


def test_convert_amounts_keeps_non_numeric_columns():
    """文本列原样保留，不参与换算"""
    df = pd.DataFrame({"工号": ["N020101"], "回收金额": [10000]})

    converted = core.convert_amounts_to_wan(df)

    assert converted["工号"].tolist() == ["N020101"]
    assert converted["回收金额"].tolist() == [1.0]


def test_convert_amounts_keeps_missing_values():
    """缺失值保持缺失，不变成 0"""
    df = pd.DataFrame({"回收金额": [float("nan")]})

    assert pd.isna(core.convert_amounts_to_wan(df)["回收金额"].iloc[0])


def test_format_rate_display_uses_percent_with_two_decimals():
    """数据输出中的比率一律用百分号、四舍五入保留两位小数"""
    df = pd.DataFrame({"工号": ["a"], "金额回收率": [0.261703], "期初金额": [153.69]})

    shown = core.format_rate_display(df)

    assert shown["金额回收率"].iloc[0] == "26.17%"
    assert shown["期初金额"].iloc[0] == 153.69
    assert df["金额回收率"].iloc[0] == 0.261703


def test_format_rate_display_rounds_phone_code():
    """电话码四舍五入取整"""
    shown = core.format_rate_display(pd.DataFrame({"电话码": [148.5, 148.4]}))

    assert shown["电话码"].tolist() == [149, 148]


def test_format_rate_display_keeps_missing_rate_blank():
    """比率缺失时展示为空串，而不是 nan 文本"""
    shown = core.format_rate_display(pd.DataFrame({"金额回收率": [float("nan")]}))

    assert shown["金额回收率"].tolist() == [""]


def test_describe_frame_mentions_amount_unit():
    """给模型的数据概况要注明金额单位是万元"""
    summary = core.describe_frame(core.convert_amounts_to_wan(pd.DataFrame(
        {"工号": ["N020101"], "回收金额": [1536895]}
    )))

    assert "数据规模：1 行 × 2 列" in summary
    assert "万元" in summary


def test_describe_frame_shows_rates_as_percent():
    """分析用的数据概况也要按百分号口径"""
    df = pd.DataFrame({"工号": ["a"], "金额回收率": [0.261703]})

    assert "26.17%" in core.describe_frame(df)


def test_progress_text_keeps_recent_steps_full():
    """上下文只给最近几步全文，更早的退化为首行摘要"""
    steps = [{"step": f"步骤{index}", "output": f"首行{index}\n细节{index}"} for index in range(5)]

    text = core.progress_text(steps, recent=2)

    assert "首行0" in text
    assert "细节2" not in text
    assert "细节3" in text
    assert "细节4" in text


def test_progress_text_truncates_early_first_line():
    """更早步骤只保留首行前 40 字"""
    output = "首" * 60 + "\n细节"

    text = core.progress_text([{"step": "看数据", "output": output}], recent=0)

    assert "首" * 40 in text
    assert "首" * 41 not in text
    assert "细节" not in text
