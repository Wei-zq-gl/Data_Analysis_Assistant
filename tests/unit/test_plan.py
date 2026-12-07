"""L1：任务规划与耗时提示

单一意图走固定映射，混合意图才调用模型，并且规划结果必须可执行。
"""

import pytest

import assistant_core as core
from tests.conftest import FakeLLM


@pytest.mark.parametrize(
    "intent, tasks",
    [
        ("取数", ["retrieve"]),
        ("分析", ["retrieve", "analyze"]),
        ("图表", ["retrieve", "chart"]),
        ("报告", ["report"]),
        ("闲聊", []),
    ],
)
def test_plan_tasks_single_intent_is_deterministic(intent, tasks):
    """单一意图不消耗 LLM，直接按固定规划执行"""
    llm = FakeLLM()

    assert core.plan_tasks(llm, "问题", [intent]) == tasks
    assert llm.prompts == []


def test_plan_tasks_other_without_plan_returns_empty():
    """「其他」意图且模型没给出可用规划时返回空任务，交给闲聊引导"""
    llm = FakeLLM()

    assert core.plan_tasks(llm, "帮我写首诗", ["其他"]) == []
    assert len(llm.prompts) == 1


def test_plan_tasks_mixed_intent_uses_llm_and_validates():
    """多需求重叠时由 LLM 规划，非法任务名被剔除并按执行顺序归一"""
    llm = FakeLLM({"规划": '{"tasks": ["chart", "retrieve", "unknown"]}'})

    assert core.plan_tasks(llm, "先取数再画图", ["图表", "其他"]) == ["retrieve", "chart"]


def test_plan_tasks_dedupes_and_orders_llm_output():
    """模型重复输出任务时去重，并统一按 retrieve/analyze/chart/report 排序"""
    llm = FakeLLM({"规划": '{"tasks": ["report", "retrieve", "retrieve", "chart"]}'})

    assert core.plan_tasks(llm, "先取数再画图再出报告", ["取数", "图表"]) == [
        "retrieve",
        "chart",
        "report",
    ]


def test_plan_tasks_adds_retrieve_when_llm_forgets_dependency():
    """LLM 只给出 chart/analyze 时补上它依赖的 retrieve，避免下游拿不到数据"""
    llm = FakeLLM({"规划": '{"tasks": ["chart"]}'})

    assert core.plan_tasks(llm, "画一张图", ["图表", "其他"]) == ["retrieve", "chart"]


def test_plan_tasks_keeps_retrieve_only_plan():
    """纯取数规划不受依赖补齐影响"""
    llm = FakeLLM({"规划": '{"tasks": ["retrieve"]}'})

    assert core.plan_tasks(llm, "导出明细", ["取数", "其他"]) == ["retrieve"]


def test_plan_tasks_falls_back_to_intent_coverage_without_valid_plan():
    """模型规划不可用时按意图覆盖的能力顺序兜底"""
    llm = FakeLLM()

    assert core.plan_tasks(llm, "先取数再画图", ["取数", "图表"]) == ["retrieve", "chart"]


@pytest.mark.parametrize(
    "tasks, expected",
    [
        (["retrieve", "analyze"], "数分钟"),
        (["report"], "一到两分钟"),
        (["retrieve"], None),
        ([], None),
    ],
)
def test_long_task_notice_depends_on_tasks(tasks, expected):
    """只有分析与报告需要提前告知用户可能较久"""
    notice = core.long_task_notice(tasks)

    if expected is None:
        assert notice is None
    else:
        assert expected in notice
