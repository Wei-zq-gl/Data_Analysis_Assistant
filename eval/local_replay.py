"""L3 黄金集本地回放：不依赖 LangSmith，直接在本机跑 100 题并输出指标

用法：
  python eval/local_replay.py --limit 20
  python eval/local_replay.py --mode rules
  python eval/local_replay.py --output eval/l3_report.json

live 模式需要 AGICTO_API_KEY；rules 模式不调用模型，只验证固定规则链路。
"""

import argparse
import json
import os
import sys
import time
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import nl2sql
from config import DATA_DB_PATH
from eval import evaluators
from eval.test_cases import CASES

DEFAULT_OUTPUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "l3_report.json")


def validate_cases(cases=None):
    """校验数据集本身：字段齐全、id 唯一、参考 SQL 可执行且关键列存在"""
    cases = list(cases or CASES)
    problems = []
    seen = set()
    for case in cases:
        case_id = case.get("id") or "<缺少 id>"
        for field in ("id", "category", "question", "key_columns", "reference_sql"):
            if not case.get(field):
                problems.append(f"{case_id}：缺少 {field}")
        if case_id in seen:
            problems.append(f"{case_id}：id 重复")
        seen.add(case_id)
        if not case.get("reference_sql"):
            continue
        frame = evaluators._execute_sql(case["reference_sql"])
        if frame is None:
            problems.append(f"{case_id}：参考 SQL 执行失败")
            continue
        columns = {evaluators._norm_column(name) for name in frame.columns}
        missing = [
            key
            for key in case.get("key_columns") or []
            if evaluators._norm_column(key) not in columns
        ]
        if missing:
            problems.append(f"{case_id}：参考结果缺少关键列 {'、'.join(missing)}")
    return {"total": len(cases), "invalid": problems}


def _build_sql(question, client, mode):
    """按模式拿到可执行 SQL 与参数：live 走完整链路，rules 只走规则"""
    if mode == "rules":
        ruled = nl2sql.rule_spec(question)
        if ruled is None:
            raise LookupError("规则未覆盖该问法")
        return nl2sql.build_sql(nl2sql.validate_spec(ruled))

    spec, sql, _ = nl2sql.retrieve(question, client=client, db_path=DATA_DB_PATH)
    # retrieve 内部已用同一套参数执行过，这里复算一遍只为拿到绑定值交给评估器
    _, params = nl2sql.build_sql(spec)
    return sql, params


def _run_case(case, client=None, mode="live"):
    """跑单题并给出执行、结果匹配与业务口径三项结果"""
    question = case["question"]
    rule_hit = nl2sql.rule_spec(question) is not None
    started = time.perf_counter()
    sql = ""
    params = []
    error = ""
    try:
        sql, params = _build_sql(question, client, mode)
        nl2sql.run_sql(sql, params=params, db_path=DATA_DB_PATH)
    except Exception as exc:
        error = f"{type(exc).__name__}: {str(exc)[:200]}"
    elapsed_ms = round((time.perf_counter() - started) * 1000, 1)

    outputs = {"sql": sql, "params": params}
    if error:
        outputs["error"] = error
    run = SimpleNamespace(inputs={"question": question}, outputs=outputs)
    example = SimpleNamespace(
        inputs={"question": question},
        outputs={
            "reference_sql": case["reference_sql"],
            "key_columns": case["key_columns"],
        },
    )
    match = evaluators.sql_execution_match(run, example)
    structure = evaluators.sql_structure_check(run, example)

    return {
        "id": case["id"],
        "category": case["category"],
        "question": question,
        "rule_hit": rule_hit,
        "executed": not error,
        "elapsed_ms": elapsed_ms,
        "match": 1.0 if match["score"] >= 0.999 else 0.0,
        "match_comment": match["comment"],
        "structure": structure["score"],
        "structure_comment": structure["comment"],
        "error": error,
        "sql": sql,
    }


def _aggregate(mode, results):
    total = len(results)
    executed = sum(1 for item in results if item["executed"])
    matched = sum(1 for item in results if item["match"] == 1.0)
    structure_scores = [item["structure"] for item in results if item["structure"] is not None]
    failures = [
        {
            "id": item["id"],
            "category": item["category"],
            "question": item["question"],
            "error": item["error"],
            "comment": item["match_comment"] if item["executed"] else item["error"],
        }
        for item in results
        if not item["executed"] or item["match"] < 1.0
    ]
    return {
        "mode": mode,
        "total": total,
        "rule_hit": sum(1 for item in results if item["rule_hit"]),
        "executed": executed,
        "exec_success_rate": round(executed / total, 4) if total else 0.0,
        "matched": matched,
        "match_rate": round(matched / total, 4) if total else 0.0,
        "structure_avg": round(sum(structure_scores) / len(structure_scores), 4)
        if structure_scores
        else 0.0,
        "avg_elapsed_ms": round(sum(item["elapsed_ms"] for item in results) / total, 1)
        if total
        else 0.0,
        "failures": failures,
        "results": results,
    }


def replay(mode="live", limit=None, client=None, cases=None, output=None, verbose=False):
    """回放黄金集并返回汇总指标；output 给定时落盘为 JSON"""
    if mode not in ("live", "rules"):
        raise ValueError(f"未知回放模式：{mode}")
    selected = list(cases or CASES)
    if limit:
        selected = selected[:limit]
    if mode == "live" and client is None:
        client = nl2sql.create_client()

    results = []
    for index, case in enumerate(selected, 1):
        result = _run_case(case, client=client, mode=mode)
        results.append(result)
        if verbose:
            status = "OK" if result["executed"] and result["match"] == 1.0 else "FAIL"
            print(f"[{index}/{len(selected)}] {status} {result['id']} {result['elapsed_ms']}ms")

    summary = _aggregate(mode, results)
    if output:
        with open(output, "w", encoding="utf-8") as handle:
            json.dump(summary, handle, ensure_ascii=False, indent=2)
        summary["output"] = output
    return summary


def format_summary(summary):
    """控制台可读的指标摘要"""
    lines = [
        f"模式：{summary['mode']}",
        f"用例：{summary['total']} 条，规则命中 {summary['rule_hit']} 条",
        f"执行成功：{summary['executed']}/{summary['total']}（{summary['exec_success_rate']:.1%}）",
        f"结果匹配：{summary['matched']}/{summary['total']}（{summary['match_rate']:.1%}）",
        f"业务口径：平均 {summary['structure_avg']:.2f}",
        f"平均耗时：{summary['avg_elapsed_ms']} ms/题",
    ]
    return "\n".join(lines)


def format_failures(summary, limit=10):
    """失败用例摘要，供断言消息与排查使用"""
    lines = []
    for item in summary["failures"][:limit]:
        reason = item.get("error") or item.get("comment") or ""
        lines.append(f"- {item['id']} [{item['category']}] {item['question']} | {reason}")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="L3 黄金集本地回放")
    parser.add_argument("--mode", choices=("live", "rules"), default="live")
    parser.add_argument("--limit", type=int, default=0, help="只跑前 N 条，0 表示全部")
    parser.add_argument("--output", default=DEFAULT_OUTPUT, help="汇总 JSON 输出路径")
    args = parser.parse_args(argv)

    summary = replay(
        mode=args.mode,
        limit=args.limit or None,
        output=args.output,
        verbose=True,
    )
    print("\n" + format_summary(summary))
    if summary["failures"]:
        print("\n未通过用例（前 10 条）：")
        print(format_failures(summary))
        print(f"\n完整结果见 {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
