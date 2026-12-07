"""L1/L2：报告周期解析与报告步骤

周期解析是纯函数，用表驱动覆盖自然周、整月、区间与非法输入；
报告步骤用假流水线脚本验证产物复制与失败落位，不触发真实取数。
"""

from datetime import date
from pathlib import Path

import pytest

import assistant_core as core


@pytest.mark.parametrize(
    "query, expected",
    [
        (
            "生成 2026-09-21 的周报",
            {"kind": "week", "start": date(2026, 9, 21), "end": date(2026, 9, 27)},
        ),
        (
            "生成 2026-09-23 的周报",
            {"kind": "week", "start": date(2026, 9, 21), "end": date(2026, 9, 27)},
        ),
        (
            "生成 2026年9月的月报",
            {"kind": "month", "start": date(2026, 9, 1), "end": date(2026, 9, 30)},
        ),
        (
            "生成 2026-09-01 至 2026-09-30 的月报",
            {"kind": "month", "start": date(2026, 9, 1), "end": date(2026, 9, 30)},
        ),
        (
            "生成 2024-02-29 的月报",
            {"kind": "month", "start": date(2024, 2, 1), "end": date(2024, 2, 29)},
        ),
    ],
)
def test_parse_report_period_returns_window(query, expected):
    """周报取所在自然周，月报取整月，日期区间按给定起止"""
    period, error = core.parse_report_period(query)

    assert error is None
    assert period == expected


@pytest.mark.parametrize(
    "query, message",
    [
        ("帮我生成报告", "请说明要生成周报还是月报"),
        ("生成周报", "请给出具体日期"),
        ("生成 2026-13-01 的周报", "日期无效"),
        ("生成 2026年13月的月报", "月份无效"),
        ("生成 2026-09-15 至 2026-09-01 的周报", "结束日期早于开始日期"),
        ("生成 2026-09-05 至 2026-09-30 的月报", "月报区间必须从当月 1 日开始"),
    ],
)
def test_parse_report_period_rejects_invalid(query, message):
    """周期不明确或日期非法时给出可读错误，不进入流水线"""
    period, error = core.parse_report_period(query)

    assert period is None
    assert message in error


def test_parse_report_period_handles_none():
    """空问题按缺少周报/月报类型处理"""
    period, error = core.parse_report_period(None)

    assert period is None
    assert "周报还是月报" in error


def _fake_pipeline(out_dir_kind):
    """构造假流水线：在 --out-dir 下生成指定类型的 deck 文件"""

    def run(step, script, *args):
        out_dir = args[args.index("--out-dir") + 1]
        pptx = Path(out_dir, f"{out_dir_kind}_pptx_compact", "deck.pptx")
        pdf = Path(out_dir, f"{out_dir_kind}_compact", "deck.pdf")
        pptx.parent.mkdir(parents=True, exist_ok=True)
        pdf.parent.mkdir(parents=True, exist_ok=True)
        pptx.write_bytes(b"pptx")
        pdf.write_bytes(b"pdf")

    return run


def test_report_step_copies_deck_files(tmp_path, monkeypatch):
    """报告步骤把 PPTX/PDF 复制到报告目录，并写入可下载文件清单"""
    calls = []

    def fake_run(step, script, *args):
        calls.append(step)
        _fake_pipeline("week")(step, script, *args)

    monkeypatch.setattr(core, "_run_report_script", fake_run)
    job = core.Job(
        {"query": "生成 2026-09-21 的周报", "tasks": ["report"]},
        report_dir=str(tmp_path),
    )

    assert core._report_step(job, None, None) is True
    assert calls == ["取数", "生成报告"]
    assert job.state["report_period"]["kind"] == "week"

    names = [item["name"] for item in job.state["deck_files"]]
    assert names == [
        "week_2026-09-21_2026-09-27_deck.pptx",
        "week_2026-09-21_2026-09-27_deck.pdf",
    ]
    assert all((tmp_path / name).exists() for name in names)
    assert "已生成周报" in job.state["report_message"]
    assert core._build_answer(job.state) == job.state["report_message"]


def test_report_step_reports_pipeline_failure(tmp_path, monkeypatch):
    """流水线失败时记录报告阶段错误，并把任务清空交给汇总节点"""
    def fake_run(step, script, *args):
        if step == "生成报告":
            raise RuntimeError("脚本退出码 1")

    monkeypatch.setattr(core, "_run_report_script", fake_run)
    job = core.Job(
        {"query": "生成 2026年9月的月报", "tasks": ["report"]},
        report_dir=str(tmp_path),
    )

    assert core._report_step(job, None, None) is True
    assert job.state["error_stage"] == "report"
    assert job.state["tasks"] == []
    assert core._build_answer(job.state) == "生成报告失败：脚本退出码 1"


def test_report_step_stops_on_unclear_period(tmp_path):
    """周期无法解析时不是抛异常，而是给出可直接展示的错误"""
    job = core.Job(
        {"query": "帮我出个报告", "tasks": ["report"]},
        report_dir=str(tmp_path),
    )

    assert core._report_step(job, None, None) is True
    assert job.state["error_stage"] == "report"
    assert "周报还是月报" in core._build_answer(job.state)
