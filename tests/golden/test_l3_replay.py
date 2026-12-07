"""L3：黄金集本地回放

默认只做数据集自检与规则链路回放，不调用模型；
真实模型回放需显式开启（PowerShell）：
  $env:AGICTO_API_KEY="..."
  $env:L3_LIVE="1"
  python -m pytest tests/golden -q

阈值可用 L3_MIN_EXEC / L3_MIN_MATCH 覆盖，L3_LIMIT 可只跑前 N 条。
"""

import json
import os

import pytest

from eval import local_replay
from eval.test_cases import CASES

# 规则覆盖数底线：新增规则或黄金集用例时同步上调，下降即视为回归
EXPECTED_RULE_HITS = 13


@pytest.fixture(scope="module")
def rules_summary():
    """rules 回放每条用例都要建库执行 SQL，整个模块只跑一次"""
    return local_replay.replay(mode="rules")


def test_golden_set_is_valid():
    """100 条用例字段齐全、id 唯一、参考 SQL 可执行且关键列存在"""
    summary = local_replay.validate_cases(CASES)

    assert summary["total"] == 100
    assert summary["invalid"] == []


def test_rule_replay_executes_covered_cases(rules_summary):
    """规则能接住的用例必须生成并执行 SQL，覆盖数不得低于底线"""
    summary = rules_summary

    assert summary["total"] == len(CASES)
    assert summary["rule_hit"] >= EXPECTED_RULE_HITS
    assert summary["executed"] == summary["rule_hit"]


def test_rule_replay_matches_reference_on_covered_cases(rules_summary):
    """规则接住的问法必须结果一致且业务口径检查全过，避免快路径静默返回错误数据"""
    covered = [item for item in rules_summary["results"] if item["rule_hit"]]
    mismatched = [
        item for item in covered if not item["executed"] or item["match"] != 1.0
    ]
    bad_structure = [item for item in covered if item["structure"] < 1.0]

    assert len(covered) == rules_summary["rule_hit"]
    assert not mismatched, "\n".join(
        f"{item['id']} {item['question']} | {item['error'] or item['match_comment']}"
        for item in mismatched
    )
    assert not bad_structure, "\n".join(
        f"{item['id']} {item['question']} | {item['structure_comment']}"
        for item in bad_structure
    )


def test_replay_writes_json_summary(tmp_path):
    """回放结果可落盘为 JSON，便于本地留存与对比"""
    output = str(tmp_path / "l3_report.json")

    summary = local_replay.replay(mode="rules", limit=3, output=output)

    with open(output, encoding="utf-8") as handle:
        saved = json.load(handle)

    assert saved["total"] == 3
    assert saved["mode"] == "rules"
    assert len(saved["results"]) == 3
    assert "exec_success_rate" in saved
    assert summary["output"] == output


@pytest.mark.live
@pytest.mark.skipif(os.getenv("L3_LIVE") != "1", reason="设置 L3_LIVE=1 后运行真实模型回放")
def test_live_replay_meets_thresholds():
    """真实模型回放：默认只卡执行成功率，匹配率门槛按需通过环境变量开启"""
    if not os.getenv("AGICTO_API_KEY"):
        pytest.skip("缺少 AGICTO_API_KEY")

    limit = int(os.getenv("L3_LIMIT", "0")) or None
    summary = local_replay.replay(mode="live", limit=limit)

    min_exec = float(os.getenv("L3_MIN_EXEC", "0.85"))
    assert summary["exec_success_rate"] >= min_exec, local_replay.format_failures(summary)

    min_match = os.getenv("L3_MIN_MATCH")
    if min_match:
        assert summary["match_rate"] >= float(min_match), local_replay.format_failures(summary)
