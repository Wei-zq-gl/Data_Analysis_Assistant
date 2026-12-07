"""L2：核心任务状态机的完整流程

覆盖分流、澄清、取数重试、八步分析、暂停恢复与报告落盘。
"""

import re
import tempfile
from pathlib import Path

import pytest

import assistant_core as core
from tests.conftest import (
    ANALYSIS_STEP_NAMES,
    DF,
    HISTORY,
    FakeAsk,
    FakeLLM,
    GroupedLLM,
    run_job,
    run_state,
)


class RetrievalFailure(ValueError):
    """取数失败，附带已生成的 SQL"""

    def __init__(self, message, sql=""):
        super().__init__(message)
        self.sql = sql


class FlakyAsk:
    """第一次抛错、第二次成功的取数函数"""

    def __init__(self):
        self.questions = []

    def __call__(self, question):
        self.questions.append(question)
        if len(self.questions) == 1:
            raise RetrievalFailure("no such column: 回收率", sql="SELECT SUM(回收率) FROM t")
        return "SELECT 1", DF.copy()


class BrokenAsk:
    """始终失败的取数函数"""

    def __init__(self):
        self.questions = []

    def __call__(self, question):
        self.questions.append(question)
        raise RetrievalFailure("no such column: 回收率", sql="SELECT SUM(回收率) FROM t")


class PausingLLM:
    """第一组分析结束后设置暂停，模拟页面关闭落在组边界"""

    def __init__(self, inner, job):
        self.inner = inner
        self.job = job

    def __call__(self, prompt):
        output = self.inner(prompt)
        if "- 找异常和差异：" in prompt:
            self.job.paused = True
        return output


# ---------------------------------------------------------------- 澄清与规划落位


def test_retrieve_uses_clarify_options_from_state():
    """取数口径候选随计划传入 state，取数步骤不再单独调模型澄清"""
    asked = []
    ask = FakeAsk()
    llm = FakeLLM()

    def ask_user(prompt, options):
        asked.append((prompt, options))
        return "2"

    state = run_state(
        llm,
        ask,
        {
            "query": "看看回收率",
            "history": [],
            "tasks": ["retrieve"],
            "clarify_options": ["全体员工月均回收率", "每位员工月均回收率"],
        },
        ask_user=ask_user,
    )

    assert asked == [
        ("这个取数需求不够具体，请选择要哪种口径：", ["全体员工月均回收率", "每位员工月均回收率"])
    ]
    assert ask.questions == ["每位员工月均回收率"]
    assert state["sql"].startswith("SELECT")
    assert llm.prompts == []


def test_analysis_task_skips_clarify_even_with_options():
    """分析任务后面还有目标确认，不再追问取数口径"""
    asked = []

    def ask_user(prompt, options):
        asked.append(prompt)
        return options[0]

    llm = FakeLLM({"候选目标": '{"options": ["量化差异"]}'})

    run_state(
        llm,
        FakeAsk(),
        {
            "query": "分析回收金额差异",
            "history": [],
            "tasks": ["retrieve", "analyze"],
            "clarify_options": ["全体员工月均回收率"],
        },
        ask_user=ask_user,
    )

    assert not any("这个取数需求" in prompt for prompt in asked)


def test_classify_node_stores_clarify_options():
    """未预先规划时，分流节点同时写入意图、任务与取数候选口径"""
    llm = FakeLLM({"分流器": '{"intents": ["取数"], "clarify_options": ["A", "B"]}'})

    state = run_state(llm, FakeAsk(), {"query": "看看回收率", "history": []})

    assert state["clarify_options"] == ["A", "B"]


def test_wait_returns_immediately_and_resumes_after_answer():
    """确认点不再阻塞线程：先返回等待状态，提交答案后从原步骤继续"""
    ask = FakeAsk()
    job = core.Job(
        {
            "query": "看看回收率",
            "history": [],
            "tasks": ["retrieve"],
            "clarify_options": ["全体员工月均回收率", "每位员工月均回收率"],
        },
        report_dir=tempfile.mkdtemp(),
        on_wait=lambda wait: None,
    )

    core.run_until_block(job, FakeLLM(), ask)

    assert job.wait["kind"] == "clarify"
    assert job.cursor == 0
    assert ask.questions == []

    job.wait["answer"] = "2"
    core.run_until_block(job, FakeLLM(), ask)

    assert job.wait is None
    assert job.cursor == 1
    assert ask.questions == ["每位员工月均回收率"]


# ---------------------------------------------------------------- 取数流程


def test_graph_uses_injected_question_builder():
    """取数问题怎么构造由入口决定：核心层只负责调用注入的构造函数"""
    captured = []

    def question_fn(query, history):
        captured.append((query, history))
        return f"改写后的{query}"

    state = run_state(
        FakeLLM({"分流器": '{"intents": ["图表"]}'}),
        FakeAsk(),
        {"query": "画柱状图", "history": HISTORY},
        question_fn=question_fn,
    )

    assert captured == [("画柱状图", HISTORY)]
    assert state["sql"].startswith("SELECT")


def test_graph_retrieve_only_calls_ask_once():
    """纯取数需求只调用一次取数，不做分析与图表"""
    ask = FakeAsk()
    llm = FakeLLM({"分流器": '{"intents": ["取数"]}'})

    state = run_state(llm, ask, {"query": "各员工回收金额"})

    assert ask.questions == ["各员工回收金额"]
    assert state["tasks"] == ["retrieve"]
    assert state["sql"].startswith("SELECT")
    assert state["df"]["回收金额"].tolist() == [153.69, 80.0]
    assert "chart_option" not in state
    assert "report" not in state


def test_graph_uses_precomputed_plan_without_reclassifying():
    """主循环已经算过计划时，图不再重复调用模型分流"""
    ask = FakeAsk()
    llm = FakeLLM()

    state = run_state(
        llm,
        ask,
        {"query": "各员工回收金额", "intents": ["取数"], "tasks": ["retrieve"]},
    )

    assert llm.prompts == []
    assert len(ask.questions) == 1
    assert state["intents"] == ["取数"]


def test_retrieval_retries_with_failure_feedback():
    """第一次取数失败时，把错误信息带回 NL2SQL 再问一次"""
    ask = FlakyAsk()

    state = run_state(FakeLLM({"分流器": '{"intents": ["取数"]}'}), ask, {"query": "各员工回收金额", "history": []})

    assert len(ask.questions) == 2
    assert ask.questions[0] == "各员工回收金额"
    assert "no such column: 回收率" in ask.questions[1]
    assert "SELECT SUM(回收率) FROM t" in ask.questions[1]
    assert "各员工回收金额" in ask.questions[1]
    assert state["sql"].startswith("SELECT")
    assert "error" not in state


def test_retrieval_gives_up_after_two_failures():
    """连续两次失败才终止，并把失败原因交给汇总节点"""
    ask = BrokenAsk()

    state = run_state(FakeLLM({"分流器": '{"intents": ["取数"]}'}), ask, {"query": "各员工回收金额", "history": []})

    assert len(ask.questions) == 2
    assert state["tasks"] == []
    assert "no such column: 回收率" in state["answer"]


def test_graph_handles_non_sql_retrieval_error():
    """取数失败时要给出可读提示，而不是让整轮对话抛异常"""
    llm = FakeLLM({"分流器": '{"intents": ["取数", "图表"]}'})

    def failing_ask(question):
        raise ValueError("模型没有返回可执行的 SQL：需要基期数据")

    state = run_state(llm, failing_ask, {"query": "画对比图"})

    assert "需要基期数据" in state["error"]
    assert "取数失败" in state["answer"]
    assert "chart_png" not in state


def test_analyze_task_asks_for_descriptive_sql():
    """分析任务的取数只要数据：不让模型去回答「为什么」，否则模型会拒绝出 SQL"""
    ask = FakeAsk()

    run_state(
        FakeLLM({"分流器": '{"intents": ["分析"]}'}),
        ask,
        {"query": "分析各员工2026年9月回收金额差异的原因", "history": []},
    )

    assert len(ask.questions) == 1
    assert "分析各员工2026年9月回收金额差异的原因" in ask.questions[0]
    assert "不要解释原因" in ask.questions[0]


def test_retrieve_task_does_not_add_analysis_hint():
    """纯取数任务不改写问题，保持用户原话"""
    ask = FakeAsk()

    run_state(FakeLLM({"分流器": '{"intents": ["取数"]}'}), ask, {"query": "各员工回收金额", "history": []})

    assert ask.questions == ["各员工回收金额"]


def test_chart_flow_sends_original_question_to_nl2sql():
    """图表需求取数时也直接用用户原话，不做图表措辞改写或默认口径补充"""
    asked = []

    def fake_ask(question):
        asked.append(question)
        return "SELECT ...", DF.copy()

    job = core.Job(
        {
            "query": "2026年9月的员工业绩数据和对比图。",
            "history": [],
            "tasks": ["retrieve", "chart"],
        },
        report_dir=tempfile.mkdtemp(),
    )
    core.run_until_block(job, FakeLLM(), fake_ask)

    assert asked == ["2026年9月的员工业绩数据和对比图。"]


# ---------------------------------------------------------------- 分析八步


def test_analysis_steps_are_grouped_into_four_calls():
    """八步分析压成四组，定目标取自目标确认，不占模型调用"""
    names = [name for _, group in core.ANALYSIS_STEP_GROUPS for name, _ in group]

    assert len(core.ANALYSIS_STEP_GROUPS) == 4
    assert names == ANALYSIS_STEP_NAMES


def test_analysis_runs_four_group_calls():
    """除候选目标外，分析发起四次模型调用，报告单独占一次调用"""
    llm = GroupedLLM()

    run_state(llm, FakeAsk(), {"query": "分析回收金额差异", "history": [], "tasks": ["analyze"], "df": DF})

    group_prompts = [prompt for prompt in llm.prompts if "候选目标" not in prompt]

    assert len(group_prompts) == 4
    assert "- 看数据：" in group_prompts[0]
    assert "- 找异常和差异：" in group_prompts[0]
    assert "- 解释结论：" in group_prompts[2]
    assert "- 写建议报告：" in group_prompts[3]
    assert "- 解释结论：" not in group_prompts[3]
    assert "- 看数据：" not in group_prompts[3]


def test_analysis_pipeline_splits_group_output_into_steps():
    """组回复按【步骤名】拆回 steps，报告仍取最后一步的输出"""
    state = run_state(
        GroupedLLM(),
        FakeAsk(),
        {"query": "分析回收金额差异", "history": [], "tasks": ["analyze"], "df": DF},
    )

    outputs = {step["step"]: step["output"] for step in state["steps"]}

    assert [step["step"] for step in state["steps"]] == ["定目标"] + ANALYSIS_STEP_NAMES
    assert outputs["看数据"].startswith("看数据完整结论")
    assert "找异常和差异细节" in outputs["找异常和差异"]
    assert state["report"] == outputs["写建议报告"]


def test_analysis_prompt_keeps_recent_groups_full():
    """最后一组能看到最近三组的全文结论"""
    llm = GroupedLLM()

    run_state(llm, FakeAsk(), {"query": "分析回收金额差异", "history": [], "tasks": ["analyze"], "df": DF})

    last_prompt = llm.prompts[-1]

    assert "看数据细节" in last_prompt
    assert "选模型验证细节" in last_prompt


def test_report_group_requires_fixed_headings_and_length_limit():
    """报告步骤必须要求四个固定小标题，并给出字数上限"""
    instructions = {
        name: instruction for _, group in core.ANALYSIS_STEP_GROUPS for name, instruction in group
    }
    instruction = instructions["写建议报告"]

    assert re.search(r"不超过\s*\d+\s*字", instruction)
    for heading in ("## 核心结论", "## 证据", "## 建议", "## 置信度"):
        assert heading in instruction


def test_report_step_requires_core_conclusion_and_confidence():
    """写报告这一步必须突出核心结论，并给出 0-100 的置信度"""
    instructions = {
        name: instruction for _, group in core.ANALYSIS_STEP_GROUPS for name, instruction in group
    }
    instruction = instructions["写建议报告"]

    assert "核心结论" in instruction
    assert "置信度" in instruction


def test_analysis_pipeline_reports_progress():
    """分析每一步开始前都要提示当前进度"""
    llm = FakeLLM(
        {
            "候选目标": '{"options": ["量化差异", "定位原因", "评估趋势"]}',
            "写建议报告": "【写建议报告】差异主要来自期初金额规模不同。",
        }
    )
    messages = []

    run_job(
        llm,
        FakeAsk(),
        {"query": "分析回收金额差异", "history": [], "tasks": ["analyze"], "df": DF},
        ask_user=lambda prompt, options: "1",
        notify=messages.append,
    )

    assert messages == ["正在定目标..."] + [
        f"正在{group_name}..." for group_name, _ in core.ANALYSIS_STEP_GROUPS
    ]


def test_analysis_pipeline_passes_options_to_ask_user():
    """核心层的 ask_user 拿得到候选目标列表，命令行与页面各自渲染"""
    received = []

    def ask_user(prompt, options):
        received.append((prompt, options))
        return "2"

    llm = FakeLLM(
        {
            "候选目标": '{"options": ["量化差异", "定位原因", "评估趋势"]}',
            "写建议报告": "【写建议报告】差异主要来自期初金额规模不同。",
        }
    )

    job = run_job(
        llm,
        FakeAsk(),
        {"query": "分析回收金额差异", "history": [], "tasks": ["analyze"], "df": DF},
        ask_user=ask_user,
    )

    assert len(received) == 1
    assert received[0][1] == ["量化差异", "定位原因", "评估趋势"]
    assert job.state["goal"] == "定位原因"


def test_analysis_without_ask_user_uses_query_as_goal():
    """无交互场景直接以原问题为目标，不再调用候选目标接口"""
    llm = GroupedLLM()

    state = run_state(llm, FakeAsk(), {"query": "分析回收金额差异", "history": [], "tasks": ["analyze"], "df": DF})

    assert state["goal"] == "分析回收金额差异"
    assert not any("候选目标" in prompt for prompt in llm.prompts)


def test_graph_analysis_runs_steps_in_order_without_cleaning():
    """分析按八步执行（已去掉清数据），目标是用户选定的"""
    asked = []

    def ask_user(prompt, options):
        asked.append((prompt, options))
        return "定位回收金额差异的原因"

    llm = FakeLLM(
        {
            "分流器": '{"intents": ["分析"]}',
            "候选目标": '{"options": ["量化员工回收金额差异", "定位差异原因", "评估趋势"]}',
        }
    )

    state = run_state(
        llm,
        FakeAsk(),
        {"query": "分析回收金额差异", "history": HISTORY},
        ask_user=ask_user,
    )

    names = [step["step"] for step in state["steps"]]
    grouped = [name for _, group in core.ANALYSIS_STEP_GROUPS for name, _ in group]
    assert names == ["定目标"] + grouped
    assert "清数据" not in names
    assert len(names) == 8
    assert asked[0][1] == ["量化员工回收金额差异", "定位差异原因", "评估趋势"]
    assert state["goal"] == "定位回收金额差异的原因"
    assert all(isinstance(step["elapsed"], float) for step in state["steps"])
    assert state["report"] == state["steps"][-1]["output"]


def test_graph_analysis_defaults_to_first_goal_option():
    """用户直接回车时用第一个参考选项作为目标"""
    llm = FakeLLM(
        {
            "分流器": '{"intents": ["分析"]}',
            "候选目标": '{"options": ["量化员工回收金额差异", "定位差异原因", "评估趋势"]}',
        }
    )

    state = run_state(
        llm,
        FakeAsk(),
        {"query": "分析回收金额差异"},
        ask_user=lambda prompt, options: "",
    )

    assert state["goal"] == "量化员工回收金额差异"


def test_graph_analysis_extracts_confidence_from_report():
    """分析结果要带上置信度字段，方便程序化和界面展示"""
    llm = FakeLLM(
        {
            "分流器": '{"intents": ["分析"]}',
            "候选目标": '{"options": ["量化差异", "定位原因", "评估趋势"]}',
            "写建议报告": (
                "【解释结论】差异主要来自头部员工。\n"
                "【写建议报告】\n"
                "## 核心结论\n各员工回收金额差异主要来自头部员工。\n"
                "## 证据\n头部员工贡献了主要差额。\n"
                "## 建议\n复核大额案件的催收节点。\n"
                "## 置信度\n置信度：87 分"
            ),
        }
    )

    state = run_state(
        llm,
        FakeAsk(),
        {"query": "分析回收金额差异"},
        ask_user=lambda prompt, options: "1",
    )

    assert state["confidence"] == 87
    assert "核心结论" in state["report"]
    assert Path(state["report_path"]).exists()


def test_pause_between_groups_resumes_without_rerun():
    """分析组之间暂停，恢复后不重跑已完成的组"""
    inner = GroupedLLM()
    job = core.Job(
        {"query": "分析回收金额差异", "history": [], "tasks": ["retrieve", "analyze"]},
        report_dir=tempfile.mkdtemp(),
        on_wait=lambda wait: None,
    )
    llm = PausingLLM(inner, job)
    ask = FakeAsk()

    core.run_until_block(job, llm, ask)
    assert job.wait is not None
    job.wait["answer"] = "1"
    core.run_until_block(job, llm, ask)

    assert job.paused is True
    assert job.cursor == 1
    assert job.state["analysis_group"] == 1
    assert len([prompt for prompt in inner.prompts if "- 看数据：" in prompt]) == 1

    job.paused = False
    core.run_until_block(job, llm, ask)

    group_prompts = [
        prompt
        for prompt in inner.prompts
        if "- 看数据：" in prompt or "- 提假设：" in prompt or "- 解释结论：" in prompt
    ]
    assert len(group_prompts) == 3
    assert len([prompt for prompt in inner.prompts if "- 看数据：" in prompt]) == 1
    assert [step["step"] for step in job.state["steps"]] == ["定目标"] + ANALYSIS_STEP_NAMES
    assert job.state["report"] == job.state["steps"][-1]["output"]


def test_report_group_streams_tokens_and_matches_full_report():
    """报告组走流式时，chunk 拼接结果与整段回复一致，最终报告仍取解析后的内容"""
    report_output = (
        "【解释结论】差异主要来自头部员工。\n"
        "【写建议报告】## 核心结论\n差异来自头部员工。\n"
        "## 证据\n头部员工贡献主要差额。\n"
        "## 建议\n复核大额案件。\n"
        "## 置信度\n置信度：88 分"
    )
    tokens = []

    def stream(prompt):
        for index in range(0, len(report_output), 8):
            yield report_output[index:index + 8]

    llm = FakeLLM({"候选目标": '{"options": ["量化差异"]}'})
    job = core.Job(
        {"query": "分析回收金额差异", "history": [], "tasks": ["retrieve", "analyze"]},
        report_dir=tempfile.mkdtemp(),
        on_wait=lambda wait: None,
        on_token=tokens.append,
        llm_stream=stream,
    )

    core.run_until_block(job, llm, FakeAsk())
    job.wait["answer"] = "1"
    core.run_until_block(job, llm, FakeAsk())

    assert "".join(tokens) == report_output
    assert job.state["confidence"] == 88
    assert job.state["report"] == job.state["steps"][-1]["output"]
    assert job.state["report"].startswith("## 核心结论")


# ---------------------------------------------------------------- 图表与收尾


def test_graph_reports_chart_count():
    """图表任务只产出配置，结论说明生成了几张图"""
    state = run_state(
        FakeLLM({"分流器": '{"intents": ["图表"]}'}),
        FakeAsk(),
        {"query": "画各员工回收金额柱状图", "history": []},
    )

    assert state["chart_options"][0]["title"]["text"] == "各员工回收金额"
    assert state["answer"] == "已生成 1 张图表"


def test_graph_out_of_scope_answers_with_guide():
    """超出能力边界时，由模型给出友好引导，把用户带回具体需求"""
    llm = FakeLLM(
        {
            "分流器": '{"intents": ["其他"]}',
            "规划": '{"tasks": []}',
            "寒暄或闲聊": "你好呀，我可以帮你生成报告、做分析、画图表或查询数据，想先做哪一件？",
        }
    )

    state = run_state(llm, FakeAsk(), {"query": "帮我写首诗"})

    assert state["tasks"] == []
    assert "想先做哪一件" in state["answer"]


def test_graph_stops_when_cancelled():
    """入口传入取消检查时，节点在开始前就应终止"""
    job = core.Job(
        {"query": "各员工回收金额", "history": []},
        should_stop=lambda: True,
        report_dir=tempfile.mkdtemp(),
    )

    with pytest.raises(core.TaskCancelled):
        core.run_until_block(job, FakeLLM({"分流器": '{"intents": ["取数"]}'}), FakeAsk())


def test_save_report_writes_markdown_file(tmp_path):
    """分析报告要落盘到独立目录并保留文件"""
    path = core.save_report(
        "分析回收金额差异",
        "量化差异",
        "核心结论：差异主要来自头部员工。\n置信度：80 分",
        80,
        out_dir=str(tmp_path),
    )

    content = Path(path).read_text(encoding="utf-8")

    assert path.endswith(".md")
    assert Path(path).parent == tmp_path
    assert "分析回收金额差异" in content
    assert "量化差异" in content
    assert "核心结论" in content
    assert "置信度：80 分" in content
