"""任务级 agent 评估：端到端跑真实模型，检查交付、路由、可核验性与有用性

用法：
  set AGICTO_API_KEY=你的key
  python eval/run_agent_eval.py --validate          # 只校验用例与参考 SQL，不调用模型
  python eval/run_agent_eval.py --limit 5           # 跑前 5 条
  python eval/run_agent_eval.py --include-slow      # 连同报告生成一起跑
  python eval/run_agent_eval.py --no-judge          # 关闭 LLM 有用性评审

默认跳过 2 条报告用例；输出汇总 JSON 到 eval/agent_report.json。
"""

import argparse
import difflib
import json
import os
import shutil
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import assistant_core as core
import nl2sql
from config import DATA_DB_PATH
from eval import agent_cases, agent_evaluators, local_replay

DEFAULT_OUTPUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "agent_report.json")
MAX_WAIT_ROUNDS = 8
USEFULNESS_PASS = 0.6
GROUNDEDNESS_PASS = 0.5


# ------------------------------------------------------------------ 模型调用计数


COUNTER_KEYS = ("calls", "prompt_tokens", "completion_tokens", "total_tokens")


def _new_counter():
    return {key: 0 for key in COUNTER_KEYS}


class _CountingCompletions:
    def __init__(self, inner, counter):
        self._inner = inner
        self._counter = counter

    def create(self, **kwargs):
        self._counter["calls"] += 1
        response = self._inner.create(**kwargs)
        usage = getattr(response, "usage", None)
        if usage is not None:
            self._counter["prompt_tokens"] += int(getattr(usage, "prompt_tokens", 0) or 0)
            self._counter["completion_tokens"] += int(
                getattr(usage, "completion_tokens", 0) or 0
            )
            self._counter["total_tokens"] += int(getattr(usage, "total_tokens", 0) or 0)
        return response


class _CountingChat:
    def __init__(self, inner, counter):
        self.completions = _CountingCompletions(inner.completions, counter)


class CountingClient:
    """代理真实客户端并统计调用次数与 token；其余属性原样透传"""

    def __init__(self, inner):
        self._inner = inner
        self.counter = _new_counter()
        self.chat = _CountingChat(inner.chat, self.counter)

    def reset(self):
        self.counter.update(_new_counter())

    def snapshot(self):
        return dict(self.counter)

    def __getattr__(self, name):
        return getattr(self._inner, name)


# ------------------------------------------------------------------ 单题执行


def _answer_wait(case, wait):
    """模拟用户回答等待点：澄清类选第一项，其他情况保持原问题"""
    kind = wait.get("kind")
    options = wait.get("options") or []

    if kind == "clarify":
        if case.get("category") == "澄清":
            return case.get("clarify_answer") or "1"
        # 非澄清用例不改变原问题语义，把原问题作为自定义回答
        return case.get("query", "")

    if kind == "goal":
        if case.get("goal"):
            return case["goal"]
        if not options:
            return case.get("expected_focus") or case.get("query", "")
        focus = case.get("expected_focus", "")
        ranked = sorted(
            options,
            key=lambda option: difflib.SequenceMatcher(None, focus, option).ratio(),
            reverse=True,
        )
        return ranked[0]

    if options:
        return options[0]
    return case.get("query", "")


def _run_agent(case, client, report_dir):
    """驱动一次完整任务，遇到等待点即时回答，直到结束"""
    state = {"query": case["query"], "history": []}
    job = core.Job(
        state,
        report_dir=report_dir,
        on_wait=lambda wait: None,
    )
    llm = lambda prompt: nl2sql.chat(prompt, client=client)

    last = {}

    def ask(question):
        spec, sql, df = nl2sql.retrieve(question, client=client, db_path=DATA_DB_PATH)
        _, params = nl2sql.build_sql(spec)
        last.update(sql=sql, params=params)
        return sql, df

    waits = []
    for _ in range(MAX_WAIT_ROUNDS):
        core.run_until_block(job, llm, ask)
        if job.wait is None:
            break
        waits.append(
            {
                "kind": job.wait.get("kind"),
                "prompt": job.wait.get("prompt"),
                "options": list(job.wait.get("options") or []),
            }
        )
        job.wait["answer"] = _answer_wait(case, job.wait)

    if job.wait is not None and not state.get("error"):
        state["error"] = "任务停留在等待点，未执行完成"
    return job.state, waits, last


def _run_case(case, client, judge_client, data_summary_fn, use_judge):
    """跑单题并计算各维度指标"""
    started = time.perf_counter()
    client.reset()
    if judge_client is not None:
        judge_client.reset()
    report_dir = tempfile.mkdtemp(prefix="agent_eval_")
    try:
        try:
            state, waits, last = _run_agent(case, client, report_dir)
        except Exception as exc:
            state = {
                "query": case["query"],
                "error": f"{type(exc).__name__}: {str(exc)[:300]}",
            }
            waits, last = [], {}
        elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
        agent_stats = client.snapshot()

        df = state.get("df")
        steps = [step.get("step") for step in state.get("steps") or []]
        report = state.get("report") or ""
        result = {
            "id": case["id"],
            "category": case["category"],
            "query": case["query"],
            "expected_tasks": case.get("expected_tasks") or [],
            "tasks": state.get("tasks") or [],
            "intents": state.get("intents") or [],
            "goal": state.get("goal") or "",
            "goal_options": state.get("goal_options") or [],
            "waits": waits,
            "clarify_asked": any(item.get("kind") == "clarify" for item in waits),
            "error": state.get("error") or "",
            "sql": state.get("sql") or last.get("sql") or "",
            "params": last.get("params") or [],
            "rows": len(df) if df is not None else 0,
            "columns": [str(column) for column in df.columns] if df is not None else [],
            "steps": steps,
            "step_outputs": {
                step.get("step"): (step.get("output") or "")[:1000]
                for step in state.get("steps") or []
            },
            "report": report,
            "confidence": state.get("confidence"),
            "chart_options": state.get("chart_options") or [],
            "guide": state.get("guide") or "",
            "deck_files": state.get("deck_files") or [],
            "report_message": state.get("report_message") or "",
            "answer": state.get("answer") or "",
            "llm_calls": agent_stats["calls"],
            "prompt_tokens": agent_stats["prompt_tokens"],
            "completion_tokens": agent_stats["completion_tokens"],
            "total_tokens": agent_stats["total_tokens"],
            "judge_calls": 0,
            "judge_prompt_tokens": 0,
            "judge_completion_tokens": 0,
            "judge_total_tokens": 0,
            "judge_elapsed_ms": 0.0,
            "elapsed_ms": elapsed_ms,
        }

        result["completion"] = agent_evaluators.evaluate_completion(case, result)
        result["routing"] = agent_evaluators.evaluate_routing(case, result)
        result["retrieval"] = agent_evaluators.evaluate_retrieval(case, result)
        result["groundedness"] = agent_evaluators.evaluate_groundedness(case, result, df)

        if use_judge and case.get("judge"):
            data_summary = data_summary_fn(df) if df is not None else ""
            judge_started = time.perf_counter()
            result["usefulness"] = agent_evaluators.judge_usefulness(
                case,
                result,
                df,
                judge_client,
                data_summary,
                chat=lambda prompt: nl2sql.chat(
                    prompt, client=judge_client, temperature=0
                ),
            )
            result["judge_elapsed_ms"] = round(
                (time.perf_counter() - judge_started) * 1000, 1
            )
            judge_stats = judge_client.snapshot()
            result.update(
                {
                    "judge_calls": judge_stats["calls"],
                    "judge_prompt_tokens": judge_stats["prompt_tokens"],
                    "judge_completion_tokens": judge_stats["completion_tokens"],
                    "judge_total_tokens": judge_stats["total_tokens"],
                }
            )
        else:
            result["usefulness"] = {"score": None, "comment": "未启用评审"}

        allowed = case.get("max_llm_calls", 2)
        result["efficiency"] = {
            "score": 1.0 if result["llm_calls"] <= allowed else 0.0,
            "comment": f"{result['llm_calls']}/{allowed} 次模型调用",
        }
        return result
    finally:
        shutil.rmtree(report_dir, ignore_errors=True)


# ------------------------------------------------------------------ 汇总


def _average(results, key):
    values = [
        item[key]["score"]
        for item in results
        if item.get(key) and item[key].get("score") is not None
    ]
    if not values:
        return None, 0
    return round(sum(values) / len(values), 4), len(values)


def _aggregate(mode, results, skipped):
    completion_avg, _ = _average(results, "completion")
    routing_avg, _ = _average(results, "routing")
    retrieval_avg, retrieval_count = _average(results, "retrieval")
    grounded_avg, grounded_count = _average(results, "groundedness")
    useful_avg, useful_count = _average(results, "usefulness")
    efficiency_avg, _ = _average(results, "efficiency")

    failures = []
    for item in results:
        reasons = []
        if item["completion"]["score"] < 0.999:
            reasons.append("完成度：" + item["completion"]["comment"])
        if item["routing"]["score"] < 0.999:
            reasons.append("路由：" + item["routing"]["comment"])
        if item["retrieval"]["score"] == 0.0:
            reasons.append("取数：" + item["retrieval"]["comment"])
        grounded = item["groundedness"]["score"]
        if grounded is not None and grounded < GROUNDEDNESS_PASS:
            reasons.append(f"可核验性 {grounded:.2f}：" + item["groundedness"]["comment"])
        useful = item["usefulness"]["score"]
        if useful is not None and useful < USEFULNESS_PASS:
            reasons.append(f"有用性 {useful:.2f}：" + item["usefulness"]["comment"])
        if item["efficiency"]["score"] < 1.0:
            reasons.append("调用预算：" + item["efficiency"]["comment"])
        if reasons:
            failures.append(
                {
                    "id": item["id"],
                    "category": item["category"],
                    "query": item["query"],
                    "reasons": reasons,
                }
            )

    executed = len(results)
    total_prompt_tokens = sum(item["prompt_tokens"] for item in results)
    total_completion_tokens = sum(item["completion_tokens"] for item in results)
    total_tokens = sum(item["total_tokens"] for item in results)
    judge_total_tokens = sum(item["judge_total_tokens"] for item in results)
    total_elapsed_ms = round(sum(item["elapsed_ms"] for item in results), 1)
    judge_total_elapsed_ms = round(
        sum(item["judge_elapsed_ms"] for item in results), 1
    )
    return {
        "mode": mode,
        "total": executed + len(skipped),
        "executed": executed,
        "skipped": skipped,
        "completion_avg": completion_avg,
        "completion_pass": sum(
            1 for item in results if item["completion"]["score"] >= 0.999
        ),
        "routing_avg": routing_avg,
        "routing_pass": sum(1 for item in results if item["routing"]["score"] >= 0.999),
        "retrieval_avg": retrieval_avg,
        "retrieval_pass": sum(
            1 for item in results if item["retrieval"]["score"] == 1.0
        ),
        "retrieval_count": retrieval_count,
        "groundedness_avg": grounded_avg,
        "groundedness_count": grounded_count,
        "usefulness_avg": useful_avg,
        "usefulness_count": useful_count,
        "efficiency_pass": sum(
            1 for item in results if item["efficiency"]["score"] >= 0.999
        ),
        "avg_llm_calls": round(
            sum(item["llm_calls"] for item in results) / executed, 2
        )
        if executed
        else 0.0,
        "avg_elapsed_ms": round(total_elapsed_ms / executed, 1) if executed else 0.0,
        "total_elapsed_ms": total_elapsed_ms,
        "judge_total_elapsed_ms": judge_total_elapsed_ms,
        "total_prompt_tokens": total_prompt_tokens,
        "total_completion_tokens": total_completion_tokens,
        "total_tokens": total_tokens,
        "judge_total_tokens": judge_total_tokens,
        "all_total_tokens": total_tokens + judge_total_tokens,
        "avg_tokens": round(total_tokens / executed, 1) if executed else 0.0,
        "avg_judge_tokens": round(judge_total_tokens / executed, 1)
        if executed
        else 0.0,
        "failures": failures,
        "results": [_slim_result(item) for item in results],
    }


def _slim_result(result):
    """落盘前截断长文本，避免报告把 JSON 撑大"""
    slim = dict(result)
    slim["sql"] = (slim.get("sql") or "")[:2000]
    slim["report"] = (slim.get("report") or "")[:4000]
    slim["answer"] = (slim.get("answer") or "")[:1000]
    return slim


def _rate(passed, total):
    return f"{passed}/{total}（{passed / total:.1%}）" if total else "—"


def _avg_text(value, count):
    return f"{value:.2f}（{count} 条）" if count else "—（0 条）"


def format_summary(summary):
    """控制台可读的指标摘要"""
    lines = [
        f"模式：{summary['mode']}",
        f"用例：{summary['executed']} 条"
        + (f"，跳过 {len(summary['skipped'])} 条 slow" if summary["skipped"] else ""),
        f"任务完成：{_rate(summary['completion_pass'], summary['executed'])}，"
        f"平均 {summary['completion_avg'] or 0:.2f}",
        f"路由正确：{_rate(summary['routing_pass'], summary['executed'])}",
        f"取数匹配：{_rate(summary['retrieval_pass'], summary['retrieval_count'])}",
        "结论可核验：平均 "
        + _avg_text(summary["groundedness_avg"] or 0, summary["groundedness_count"]),
        "有用性评审：平均 "
        + _avg_text(summary["usefulness_avg"] or 0, summary["usefulness_count"]),
        f"调用预算：{_rate(summary['efficiency_pass'], summary['executed'])}，"
        f"平均 {summary['avg_llm_calls']} 次",
        f"Token：输入 {summary['total_prompt_tokens']:,} / 输出 "
        f"{summary['total_completion_tokens']:,} / 合计 {summary['total_tokens']:,}，"
        f"平均 {summary['avg_tokens']:.1f} token/题",
        f"评审 Token：{summary['judge_total_tokens']:,}"
        f"（平均 {summary['avg_judge_tokens']:.1f} token/题）",
        f"耗时：平均 {summary['avg_elapsed_ms']} ms/题，"
        f"总计 {summary['total_elapsed_ms']:,} ms；"
        f"评审额外 {summary['judge_total_elapsed_ms']:,} ms",
    ]
    return "\n".join(lines)


# ------------------------------------------------------------------ 入口


def _select_cases(args):
    cases = list(agent_cases.CASES)
    if args.id:
        cases = [case for case in cases if case["id"] in set(args.id)]
    if args.category:
        cases = [case for case in cases if case["category"] in set(args.category)]

    skipped = []
    if not args.include_slow and not args.id:
        skipped = [case["id"] for case in cases if case.get("slow")]
        cases = [case for case in cases if not case.get("slow")]

    if args.limit:
        cases = cases[: args.limit]
    return cases, skipped


def _validate():
    """只做用例自检：字段结构 + 黄金集参考 SQL"""
    structural = agent_cases.validate_cases()
    problems = list(structural["invalid"])

    referenced = [
        agent_cases.GOLDEN_BY_ID[case["source_id"]]
        for case in agent_cases.CASES
        if case.get("source_id")
    ]
    if referenced:
        golden = local_replay.validate_cases(referenced)
        problems.extend(f"黄金集 {item}" for item in golden["invalid"])

    counts = {}
    for case in agent_cases.CASES:
        counts[case["category"]] = counts.get(case["category"], 0) + 1

    print(f"用例总数：{structural['total']} 条")
    print("类别分布：" + "、".join(f"{name} {count}" for name, count in counts.items()))
    print(f"引用黄金集：{len(referenced)} 条")
    if problems:
        print(f"\n发现 {len(problems)} 个问题：")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    print("校验通过")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="任务级 agent 评估")
    parser.add_argument("--validate", action="store_true", help="只校验用例，不调用模型")
    parser.add_argument("--limit", type=int, default=0, help="只跑前 N 条")
    parser.add_argument("--include-slow", action="store_true", help="包含报告生成用例")
    parser.add_argument("--no-judge", action="store_true", help="关闭 LLM 有用性评审")
    parser.add_argument("--id", action="append", default=[], help="只跑指定用例 id，可重复")
    parser.add_argument("--category", action="append", default=[], help="只跑指定类别，可重复")
    parser.add_argument("--output", default=DEFAULT_OUTPUT, help="汇总 JSON 输出路径")
    args = parser.parse_args(argv)

    if args.validate:
        return _validate()

    if not os.getenv("AGICTO_API_KEY"):
        print("错误：未设置 AGICTO_API_KEY 环境变量")
        return 1

    cases, skipped = _select_cases(args)
    if not cases:
        print("没有可执行的用例")
        return 1

    print("初始化取数索引...")
    nl2sql.ensure_indexes(DATA_DB_PATH)

    client = CountingClient(nl2sql.create_client())
    judge_client = None if args.no_judge else CountingClient(nl2sql.create_client())

    results = []
    for index, case in enumerate(cases, 1):
        result = _run_case(
            case,
            client,
            judge_client,
            core.describe_frame,
            use_judge=not args.no_judge,
        )
        results.append(result)
        ok = (
            result["completion"]["score"] >= 0.999
            and result["routing"]["score"] >= 0.999
        )
        print(
            f"[{index}/{len(cases)}] {'OK' if ok else 'FAIL'} {result['id']} "
            f"{result['elapsed_ms']}ms {result['llm_calls']} calls"
        )

    summary = _aggregate("live", results, skipped)
    with open(args.output, "w", encoding="utf-8") as handle:
        json.dump(summary, handle, ensure_ascii=False, indent=2)

    print("\n" + "=" * 60)
    print(format_summary(summary))
    if summary["failures"]:
        print("-" * 60)
        print("未通过用例：")
        for item in summary["failures"]:
            print(f"- {item['id']} [{item['category']}] {item['query']}")
            for reason in item["reasons"]:
                print(f"  {reason}")
    print("=" * 60)
    print(f"完整结果见 {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
