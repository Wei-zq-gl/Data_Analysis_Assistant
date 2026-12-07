"""L1：需求分类与取数口径澄清

只走公开入口，模型用 FakeLLM 注入，不触网。
"""

import pytest

import assistant_core as core
from tests.conftest import HISTORY, FakeLLM


@pytest.mark.parametrize(
    "query, intents",
    [
        ("生成上周周报", ["报告"]),
        ("分析一下各员工回收金额差异", ["分析"]),
        ("为什么 N020101 的回收率偏低", ["分析"]),
        ("画各员工回收金额柱状图", ["图表"]),
        ("看看月度回收金额趋势", ["取数"]),
        ("看看各员工回收金额", None),
        ("你好", None),
        ("", None),
        (None, None),
    ],
)
def test_classify_by_rules(query, intents):
    """规则命中返回单意图，未命中返回 None 交给模型"""
    assert core.classify_by_rules(query) == intents


def test_classify_by_rules_prefers_analysis_over_chart():
    """分析与图表同时命中时优先分析"""
    assert core.classify_by_rules("分析差异并画柱状图") == ["分析"]


def test_classify_by_rules_keeps_plain_trend_as_data_request():
    """只提趋势不提画图时按取数处理"""
    assert core.classify_by_rules("各员工回收金额走势") == ["取数"]


def test_classify_intents_rule_hit_skips_llm():
    """规则命中时不再调用模型，也没有取数口径候选"""
    llm = FakeLLM()

    data = core.classify_intents(llm, "画各员工回收金额柱状图")

    assert data == {"intents": ["图表"], "clarify_options": []}
    assert llm.prompts == []


def test_classify_intents_corrects_chart_without_draw_words():
    """模型把纯数据问题判成图表时改回取数，避免只给一张图"""
    llm = FakeLLM({"分流器": '{"intents": ["图表"]}'})

    assert core.classify_intents(llm, "各员工回收金额明细")["intents"] == ["取数"]


def test_classify_intents_merges_corrected_duplicates():
    """纠偏后重复的意图只保留一份"""
    llm = FakeLLM({"分流器": '{"intents": ["取数", "图表"]}'})

    assert core.classify_intents(llm, "导出本月各员工回收金额")["intents"] == ["取数"]


def test_classify_and_clarify_parses_json_with_code_fence():
    """分流结果被包在 markdown 代码块里也要能解析"""
    llm = FakeLLM({"分流器": '```json\n{"intents": ["取数", "图表"]}\n```'})

    assert core.classify_and_clarify(llm, "导出本月各员工回收金额")["intents"] == [
        "取数",
        "图表",
    ]


def test_classify_and_clarify_unknown_response_falls_back_to_other():
    """无法解析时归入「其他」，交给规划节点处理"""
    llm = FakeLLM({"分流器": "我无法判断这个问题的类型"})

    assert core.classify_and_clarify(llm, "帮我看看团队状态")["intents"] == ["其他"]


def test_classify_and_clarify_filters_unknown_kinds():
    """模型返回了未定义的类型时应剔除"""
    llm = FakeLLM({"分流器": '{"intents": ["报表", "分析"]}'})

    assert core.classify_and_clarify(llm, "分析一下原因")["intents"] == ["分析"]


def test_classify_and_clarify_dedupes_intents():
    """重复意图只保留一份"""
    llm = FakeLLM({"分流器": '{"intents": ["取数", "取数", "图表"]}'})

    assert core.classify_and_clarify(llm, "取数并画图")["intents"] == ["取数", "图表"]


def test_classify_and_clarify_returns_intents_and_options():
    """分流与取数澄清共用一次调用，候选口径最多保留三条"""
    llm = FakeLLM(
        {
            "分流器": (
                '{"intents": ["取数"], "clarify_options": '
                '["全体员工月均回收率", "每位员工月均回收率", "每位员工每日回收率", "多余候选"]}'
            )
        }
    )

    data = core.classify_and_clarify(llm, "看看回收率")

    assert data["intents"] == ["取数"]
    assert data["clarify_options"] == [
        "全体员工月均回收率",
        "每位员工月均回收率",
        "每位员工每日回收率",
    ]


def test_classify_and_clarify_dedupes_and_drops_blank_options():
    """候选口径去重并剔除空白项"""
    llm = FakeLLM(
        {
            "分流器": (
                '{"intents": ["取数"], "clarify_options": '
                '["全体员工月均回收率", "全体员工月均回收率", " ", "每位员工月均回收率"]}'
            )
        }
    )

    assert core.classify_and_clarify(llm, "看看回收率")["clarify_options"] == [
        "全体员工月均回收率",
        "每位员工月均回收率",
    ]


def test_classify_and_clarify_prompt_carries_history():
    """多轮对话时分流要看得到上一轮问题，才能理解「再画一个」这类追问"""
    llm = FakeLLM({"分流器": '{"intents": ["图表"]}'})

    core.classify_and_clarify(llm, "再画一个柱状图", HISTORY)

    assert "各员工回收金额排名" in llm.prompts[0]


def test_prepare_plan_is_the_shared_seam():
    """分流与规划在核心层完成，两个入口都直接复用"""
    llm = FakeLLM({"分流器": '{"intents": ["分析"]}'})

    plan = core.prepare_plan(llm, "分析回收金额差异", HISTORY)

    assert plan == {
        "intents": ["分析"],
        "tasks": ["retrieve", "analyze"],
        "clarify_options": [],
    }


def test_prepare_plan_skips_model_when_rule_hits():
    """规则命中时不再调用分流模型，取数澄清候选为空"""
    llm = FakeLLM({"分流器": '{"intents": ["取数"], "clarify_options": ["A"]}'})

    plan = core.prepare_plan(llm, "分析各员工回收金额差异", HISTORY)

    assert plan == {
        "intents": ["分析"],
        "tasks": ["retrieve", "analyze"],
        "clarify_options": [],
    }
    assert llm.prompts == []


def test_prepare_plan_falls_back_to_model_when_rule_misses():
    """规则不覆盖的问法仍交给模型分流，并保留取数澄清候选"""
    llm = FakeLLM({"分流器": '{"intents": ["取数"], "clarify_options": ["A"]}'})

    plan = core.prepare_plan(llm, "各员工回收金额排名", HISTORY)

    assert plan["intents"] == ["取数"]
    assert plan["clarify_options"] == ["A"]
    assert len(llm.prompts) == 1
