"""L1：对话上下文、追问改写与取数问题构造

重点验证字符预算、轮数上限与答案截断这些硬约束。
"""

import assistant_core as core
from tests.conftest import FakeLLM


def test_format_history_empty_returns_blank():
    """没有历史时返回空串，不拼「最近对话」标题"""
    assert core.format_history(None) == ""
    assert core.format_history([]) == ""


def test_format_history_keeps_recent_turns_and_truncates_answer():
    """上下文最多带最近十轮，单轮回答截断到 200 字"""
    history = [{"query": f"问题{i:02d}", "answer": "很长的回答" * 60} for i in range(12)]

    text = core.format_history(history)

    assert "问题11" in text and "问题02" in text
    assert "问题01" not in text
    assert len(text) < 3000


def test_format_history_truncates_to_answer_limit():
    """单轮回答超过 200 字时按字节截断"""
    text = core.format_history([{"query": "问题", "answer": "答" * 500}])

    assert "答" * 200 in text
    assert "答" * 201 not in text


def test_format_history_keeps_chronological_order():
    """多轮历史按时间正序拼接，最近的放在最后"""
    history = [{"query": f"问题{i}", "answer": f"回答{i}"} for i in range(3)]

    text = core.format_history(history)

    assert text.index("问题0") < text.index("问题1") < text.index("问题2")


def test_format_history_report_mode_extracts_core_conclusion():
    """报告模式只取「## 核心结论」段，避免把整篇报告塞进下一轮"""
    report = (
        "## 核心结论\n回收率提升主要来自重点客户。\n"
        "## 证据\n重点客户回收率高于平均。\n"
        "## 建议\n继续跟进重点客户。\n"
        "## 置信度\n置信度：80 分"
    )
    history = [{"query": "分析回收率", "answer": report}]

    text = core.format_history(history, report=True)

    assert "回收率提升主要来自重点客户" in text
    assert "## 证据" not in text
    assert "继续跟进" not in text


def test_format_history_report_mode_falls_back_to_truncation():
    """报告没有核心结论段时退回普通答案截断，不丢整轮上下文"""
    history = [{"query": "分析回收率", "answer": "答" * 500}]

    text = core.format_history(history, report=True)

    assert "答" * 200 in text
    assert "答" * 201 not in text


def test_format_history_stops_at_char_budget():
    """字符预算从最近一轮往前累加，超预算即停止"""
    history = [{"query": f"问题{i}", "answer": "答" * 60} for i in range(3)]

    text = core.format_history(history, max_chars=100)

    assert "问题2" in text
    assert "问题1" not in text


def test_follow_up_question_keeps_original_text():
    """普通问题原样交给 NL2SQL，改写会让 SQL 与直接问 NL2SQL 的结果不一致"""
    assert (
        core.follow_up_question("2026年9月的员工业绩数据和对比图。", None)
        == "2026年9月的员工业绩数据和对比图。"
    )
    assert (
        core.follow_up_question("画各员工回收金额前 10 的柱状图", [])
        == "画各员工回收金额前 10 的柱状图"
    )
    assert core.follow_up_question("画月度回收趋势折线图", []) == "画月度回收趋势折线图"


def test_follow_up_question_prefixes_history_for_follow_up():
    """追问仍要带上上一轮问题，NL2SQL 才知道上下文"""
    history = [{"query": "各员工回收金额排名", "answer": "SQL：SELECT ..."}]

    question = core.follow_up_question("再按金额排一次", history)

    assert "各员工回收金额排名" in question
    assert "再按金额排一次" in question


def test_follow_up_question_carries_previous_columns_and_period():
    """追问带上上一轮的问题、取数列与时间范围，不拼完整 SQL"""
    history = [
        {
            "query": "查询2026年9月各员工回收金额",
            "answer": "共返回 2 行数据",
            "sql": "SELECT 工号, SUM(出催金额) FROM t GROUP BY 工号",
            "columns": ["工号", "回收金额"],
        }
    ]

    question = core.follow_up_question("再按金额排一次", history)

    assert "上一轮问题：查询2026年9月各员工回收金额" in question
    assert "上一轮取数列：工号、回收金额" in question
    assert "上一轮时间范围：2026年9月" in question
    assert "当前问题：再按金额排一次" in question
    assert "SELECT" not in question


def test_follow_up_question_without_columns_or_period():
    """上一轮没有取数列与时间时只拼接问题本身"""
    question = core.follow_up_question("再看一下", [{"query": "各员工回收金额"}])

    assert question == "上一轮问题：各员工回收金额\n当前问题：再看一下"


def test_analysis_retrieval_question_appends_data_only_hint():
    """分析任务的取数只要聚合数据，不让模型去解释原因"""
    question = core.analysis_retrieval_question("分析各员工回收金额差异的原因")

    assert question.startswith("分析各员工回收金额差异的原因")
    assert "不要解释原因" in question


def test_chart_retrieval_question_adds_process_hint():
    """涉及过程指标时为图表取数补齐三个过程列"""
    question = core.chart_retrieval_question("画触碰率和渗透率趋势")

    assert "电话码" in question
    assert "三列" in question


def test_chart_retrieval_question_leaves_plain_question():
    """普通图表需求不改写取数问题"""
    assert core.chart_retrieval_question("画各员工回收金额柱状图") == "画各员工回收金额柱状图"


def test_chart_retrieval_question_checks_history_query_too():
    """上一轮问题里提到过程数据时也要补齐三个过程列"""
    question = core.chart_retrieval_question("看看月度趋势", query="过程数据")

    assert "电话码" in question


def test_retry_question_carries_error_and_previous_sql():
    """取数失败时把错误信息与上一次 SQL 带回给 NL2SQL"""
    error = ValueError("no such column: 回收率")
    error.sql = "SELECT SUM(回收率) FROM t"

    question = core.retry_question("各员工回收金额", error)

    assert "各员工回收金额" in question
    assert "no such column: 回收率" in question
    assert "SELECT SUM(回收率) FROM t" in question
    assert "重新生成" in question


def test_retry_question_truncates_long_error():
    """错误信息只带前 300 字，避免提示词被长堆栈撑爆"""
    question = core.retry_question("问题", ValueError("错" * 400))

    assert "错" * 300 in question
    assert "错" * 301 not in question
