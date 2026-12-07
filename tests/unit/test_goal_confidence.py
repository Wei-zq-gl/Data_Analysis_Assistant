"""L1：分析目标候选、用户选择与置信度抽取"""

import assistant_core as core
from tests.conftest import HISTORY, FakeLLM


def test_suggest_goals_returns_three_options():
    """询问用户前先让模型给出三个候选目标"""
    llm = FakeLLM({"候选目标": '```json\n{"options": ["A", "B", "C"]}\n```'})

    assert core.suggest_goals(llm, "分析差异") == ["A", "B", "C"]


def test_suggest_goals_dedupes_and_caps():
    """候选目标去重、剔除空白并最多保留三条"""
    llm = FakeLLM({"候选目标": '{"options": ["A", "A", "B", "C", "D", " "]}'})

    assert core.suggest_goals(llm, "分析差异") == ["A", "B", "C"]


def test_suggest_goals_invalid_response_returns_empty():
    """模型没有给出可解析的候选时返回空列表，由调用方决定是否追问"""
    assert core.suggest_goals(FakeLLM(), "分析差异") == []


def test_resolve_goal_supports_number_custom_and_default():
    """用户可输入序号、自定义目标，或直接回车选第一个"""
    options = ["量化差异", "定位原因", "评估趋势"]

    assert core.resolve_goal("2", options) == "定位原因"
    assert core.resolve_goal("自定义目标", options) == "自定义目标"
    assert core.resolve_goal("", options) == "量化差异"


def test_resolve_goal_out_of_range_number_is_custom():
    """序号越界时按用户自定义目标处理，不报错也不回退"""
    assert core.resolve_goal("9", ["A", "B"]) == "9"


def test_resolve_goal_without_options_returns_blank():
    """没有候选且用户未输入时返回空串"""
    assert core.resolve_goal("", []) == ""
    assert core.resolve_goal(None, []) == ""


def test_extract_confidence_parses_and_clamps():
    """从报告文本里抽取置信度，越界时收敛到 0-100"""
    assert core.extract_confidence("核心结论：N020131 偏高\n置信度：86 分") == 86
    assert core.extract_confidence("置信度：150 分") == 100
    assert core.extract_confidence("这份报告没有给置信度") is None


def test_extract_confidence_reads_structured_report():
    """结构化报告里的置信度仍能被抽出来"""
    report = (
        "## 核心结论\n回收金额差异主要来自大额案件\n"
        "## 证据\n回收金额集中在 2 名员工\n"
        "## 建议\n复核大额案件的催收节点\n"
        "## 置信度\n置信度：82 分，依据是样本仅 28 人。"
    )

    assert core.extract_confidence(report) == 82


def test_extract_confidence_reads_bare_score_in_section():
    """置信度段落里直接写「85分」也要能抽出来，不必强制「置信度：」前缀"""
    report = (
        "## 核心结论\n回收金额差异主要来自大额案件\n"
        "## 证据\n差距达 80 分位\n"
        "## 建议\n复核大额案件的催收节点\n"
        "## 置信度\n85分。基于截面极差与控变量分析确证效能主导。"
    )

    assert core.extract_confidence(report) == 85


def test_extract_confidence_ignores_scores_outside_section():
    """其他段落里的「分」不作为置信度来源"""
    report = (
        "## 核心结论\n回收金额差异主要来自大额案件\n"
        "## 证据\n80 分位员工贡献了主要差额\n"
        "## 建议\n复核大额案件的催收节点\n"
        "## 置信度\n置信度：92 分，依据是样本仅 28 人。"
    )

    assert core.extract_confidence(report) == 92


def test_extract_confidence_none_input():
    """空文本返回 None 而不是抛异常"""
    assert core.extract_confidence(None) is None
    assert core.extract_confidence("") is None


def test_chat_guide_strips_whitespace_and_carries_history():
    """闲聊引导返回纯文本，并让模型看到历史上下文"""
    llm = FakeLLM({"寒暄或闲聊": "  我可以帮你取数、画图。  "})

    text = core.chat_guide(llm, "你好", HISTORY)

    assert text == "我可以帮你取数、画图。"
    assert "各员工回收金额排名" in llm.prompts[0]
