"""运行 LangSmith 评估：加载 dataset → 跑模型 → evaluator 打分 → 输出汇总

用法：
  set LANGSMITH_API_KEY=你的key
  set AGICTO_API_KEY=你的agicto key
  python eval/run_eval.py

可选环境变量：
  LANGCHAIN_PROJECT=business-analysis-agent   # 评估结果上传到哪个项目
  DATASET_NAME=NL2SQL-Benchmark                # 要评估的 dataset 名
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import nl2sql
from config import DATA_DB_PATH
from eval.evaluators import sql_execution_match, sql_structure_check

DATASET_NAME = os.getenv("DATASET_NAME", "NL2SQL-Benchmark")


def _predict_factory(client):
    """把模型客户端包装成 LangSmith evaluate 需要的 predict 函数"""

    def predict(inputs: dict) -> dict:
        question = inputs.get("question", "")
        try:
            spec = nl2sql.generate_spec(question, client=client)
            sql, params = nl2sql.build_sql(nl2sql.validate_spec(spec))
        except Exception as exc:
            return {"sql": "", "params": [], "error": str(exc)[:200]}
        return {"sql": sql, "params": params}

    return predict


def _to_plain(obj):
    """把 Pydantic 对象安全转成普通 dict/list，规避 .get AttributeError"""
    if obj is None:
        return None
    if hasattr(obj, "model_dump"):
        return obj.model_dump()
    if hasattr(obj, "dict"):
        return obj.dict()
    if isinstance(obj, list):
        return [_to_plain(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _to_plain(v) for k, v in obj.items()}
    return obj


def main():
    api_key = os.getenv("LANGSMITH_API_KEY") or os.getenv("LANGCHAIN_API_KEY")
    if not api_key:
        print("错误：未设置 LANGSMITH_API_KEY 环境变量")
        sys.exit(1)

    dashes_key = os.getenv("AGICTO_API_KEY")
    if not dashes_key:
        print("错误：未设置 AGICTO_API_KEY 环境变量")
        sys.exit(1)

    # 初始化静态提示词取数：建索引并包装 OpenAI 客户端
    print("初始化 SQL 生成器...")
    nl2sql.ensure_indexes(DATA_DB_PATH)

    # 包装 OpenAI 客户端：让底层 LLM 调用自动上报 trace 和 token 用量
    # 需要环境变量 LANGCHAIN_TRACING_V2=true，否则 wrap_openai 不产生任何上报
    from langsmith.wrappers import wrap_openai

    client = wrap_openai(nl2sql.create_client())
    print("SQL 生成器初始化完成")

    from langsmith import evaluate

    predict = _predict_factory(client)

    print(f"\n开始评估 dataset '{DATASET_NAME}'...")
    print(f"评估器：sql_execution_match (执行结果比对) + sql_structure_check (业务口径检查)\n")

    results = evaluate(
        predict,
        DATASET_NAME,
        evaluators=[sql_execution_match, sql_structure_check],
    )

    # 打印汇总：先把 Pydantic 对象全部 model_dump 成普通 Python 类型
    # 0.14.x 结构：每行是 {example, run, evaluation_results: {results: [EvaluationResult...]}}
    # 每个 EvaluationResult 里才有 key（评估器名）、score、comment
    print("\n" + "=" * 60)
    print("评估结果汇总")
    print("=" * 60)

    summary: dict[str, list[float]] = {}
    failures: dict[str, list[str]] = {}
    for r in results:
        plain = _to_plain(r)
        if not isinstance(plain, dict):
            continue
        eval_results = plain.get("evaluation_results") or {}
        if not isinstance(eval_results, dict):
            eval_results = _to_plain(eval_results) or {}
        items = eval_results.get("results") or []
        # 取问题文本，用于失败定位
        example = plain.get("example") or {}
        if not isinstance(example, dict):
            example = _to_plain(example) or {}
        example_inputs = example.get("inputs") or {}
        question = example_inputs.get("question", "") if isinstance(example_inputs, dict) else ""
        for item in items:
            if not isinstance(item, dict):
                continue
            evaluator_name = item.get("key") or "unknown"
            score = item.get("score")
            if score is None:
                continue
            score = float(score)
            summary.setdefault(evaluator_name, []).append(score)
            if score < 0.999:
                comment = str(item.get("comment") or "")[:150]
                failures.setdefault(evaluator_name, []).append(f"{question} | {comment}")

    for evaluator_name, scores in summary.items():
        if scores:
            avg = sum(scores) / len(scores)
            passed = sum(1 for s in scores if s >= 0.999)
            print(f"  {evaluator_name}: {passed}/{len(scores)} 通过, 平均分 {avg:.2f}")

    if failures:
        print("-" * 60)
        print("未通过的用例：")
        for evaluator_name, lines in failures.items():
            print(f"\n[{evaluator_name}]")
            for line in lines:
                print(f"  - {line}")

    print("=" * 60)
    print(f"详情请查看 LangSmith 平台对应项目")


if __name__ == "__main__":
    main()
