"""导出最近两次评估中 sql_execution_match 未通过的用例，并按失败原因分类

用法：
  set LANGSMITH_API_KEY=你的key
  python eval/show_failures.py
  python eval/show_failures.py --experiments 实验名1,实验名2
"""
import os
import sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd
from langsmith import Client

from eval.evaluators import _execute_sql, _strip_code_fence

DATASET_NAME = os.getenv("DATASET_NAME", "NL2SQL-Benchmark")
EVALUATOR = "sql_execution_match"
CATEGORIES = (
    "执行失败",
    "数据集错误",
    "列数不同-参考多返回辅助列",
    "列数不同-粒度或口径分歧",
    "列数不同-共有列值不一致",
    "列数不同-无共同列",
    "行数不同",
    "别名",
    "精度",
    "值不同",
)
ROUND_DIGITS = 6


def _cells(df):
    """把 DataFrame 转成按行排序后的元组列表，忽略列名与行顺序

    数值转 float 保留原始精度；空值统一成空串。
    """
    rows = []
    for row in df.itertuples(index=False, name=None):
        cells = []
        for value in row:
            if pd.isna(value):
                cells.append(("", ""))
                continue
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                cells.append((f"{value}", f"{round(float(value), ROUND_DIGITS):.{ROUND_DIGITS}f}"))
            else:
                cells.append((str(value), str(value)))
        rows.append(tuple(cells))
    return sorted(rows, key=lambda row: tuple(cell[0] for cell in row))


def _rows_equal(df1, df2, rounded):
    """按位置比对值；列名不参与判断。rounded=True 时数值取 6 位小数"""
    if len(df1) != len(df2):
        return False
    idx = 1 if rounded else 0
    r1 = [tuple(cell[idx] for cell in row) for row in _cells(df1)]
    r2 = [tuple(cell[idx] for cell in row) for row in _cells(df2)]
    return r1 == r2


def _align(df, columns):
    """列名集合一致但顺序不同时，按列名重排后再比"""
    return df[columns]


def _classify(generated_sql, reference_sql, params=None):
    """返回 (分类, 说明)"""
    gen_sql = _strip_code_fence(generated_sql or "")
    ref_sql = _strip_code_fence(reference_sql or "")

    if not gen_sql.strip():
        return "执行失败", "模型未生成 SQL"

    df_gen = _execute_sql(gen_sql, params)
    if df_gen is None:
        return "执行失败", "模型 SQL 执行失败（语法错误或引用不存在的表/列）"

    df_ref = _execute_sql(ref_sql)
    if df_ref is None:
        return "数据集错误", "参考 SQL 本身执行失败，用例需修正"

    gen_cols = [str(c).strip() for c in df_gen.columns]
    ref_cols = [str(c).strip() for c in df_ref.columns]
    if len(gen_cols) != len(ref_cols):
        common = [c for c in gen_cols if c in set(ref_cols)]
        if not common:
            return "列数不同-无共同列", f"模型 {len(gen_cols)} 列 vs 期望 {len(ref_cols)} 列：{gen_cols} vs {ref_cols}"
        gen_common = df_gen[common]
        ref_common = df_ref[common]
        if len(gen_common) != len(ref_common):
            return (
                "列数不同-粒度或口径分歧",
                f"共有列 {common}，但行数 {len(gen_common)} vs {len(ref_common)}",
            )
        if _rows_equal(gen_common, ref_common, rounded=True):
            extra = [c for c in ref_cols if c not in set(gen_cols)]
            missing = [c for c in gen_cols if c not in set(ref_cols)]
            return (
                "列数不同-参考多返回辅助列",
                f"共有列 {common} 的值一致；参考多返回 {extra}，模型多返回 {missing}",
            )
        return (
            "列数不同-共有列值不一致",
            f"共有列 {common} 的值不同：模型 {len(gen_cols)} 列 vs 期望 {len(ref_cols)} 列",
        )

    same_names = set(gen_cols) == set(ref_cols)
    if same_names:
        gen_cmp = _align(df_gen, sorted(gen_cols))
        ref_cmp = _align(df_ref, sorted(ref_cols))
    else:
        gen_cmp, ref_cmp = df_gen, df_ref

    if len(gen_cmp) != len(ref_cmp):
        return "行数不同", f"模型 {len(gen_cmp)} 行 vs 期望 {len(ref_cmp)} 行"

    values_match = _rows_equal(gen_cmp, ref_cmp, rounded=False)
    values_round_match = _rows_equal(gen_cmp, ref_cmp, rounded=True)

    if not same_names and values_round_match:
        return "别名", f"值一致，仅列名不同：{gen_cols} vs {ref_cols}"
    if same_names and values_match:
        return "值不同", "列名与值都一致但评估器仍判 0，评估器存在缺陷"
    if values_round_match:
        return "精度", f"取 {ROUND_DIGITS} 位小数后一致，原始精度不同"
    return "值不同", "列名与行数一致，值确实不同"


def _pick_experiments(client, dataset_id, names):
    """指定实验名就直接读，否则取该数据集下最近两次实验"""
    if names:
        return [client.read_project(project_name=name) for name in names]
    sessions = list(client.list_projects(reference_dataset_id=dataset_id, limit=100))
    sessions.sort(key=lambda s: str(getattr(s, "start_time", "") or ""), reverse=True)
    return sessions[:2]


def main():
    api_key = os.getenv("LANGSMITH_API_KEY") or os.getenv("LANGCHAIN_API_KEY")
    if not api_key:
        print("错误：未设置 LANGSMITH_API_KEY 环境变量")
        sys.exit(1)
    if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
        sys.stdout.reconfigure(encoding="utf-8")

    client = Client(api_key=api_key)
    dataset = client.read_dataset(dataset_name=DATASET_NAME)

    names = []
    show_all = False
    for arg in sys.argv[1:]:
        if arg.startswith("--experiments="):
            names = [n.strip() for n in arg.split("=", 1)[1].split(",") if n.strip()]
        elif arg == "--all":
            show_all = True

    experiments = _pick_experiments(client, dataset.id, names)
    if not experiments:
        print("没有找到对应数据集的实验，可用 --experiments=实验名 手动指定")
        return

    for exp in experiments:
        runs = list(client.list_runs(project_id=exp.id, is_root=True, limit=100))
        feedbacks = list(client.list_feedback(run_ids=[r.id for r in runs], key=EVALUATOR))
        scores = [float(f.score) for f in feedbacks if f.score is not None]
        avg = sum(scores) / len(scores) if scores else 0.0
        failing = {str(f.run_id): f for f in feedbacks if f.score is not None and float(f.score) < 1}

        print("=" * 78)
        print(f"实验：{exp.name}")
        print(f"用例 {len(runs)} 条，平均分 {avg:.2f}，未通过 {len(failing)} 条")
        print("=" * 78)

        buckets = defaultdict(list)
        for run in runs:
            fb = failing.get(str(run.id))
            if not fb:
                continue
            outputs = run.outputs or {}
            inputs = run.inputs or {}
            reference_sql = ""
            try:
                example = client.read_example(example_id=run.reference_example_id)
                reference_sql = (example.outputs or {}).get("reference_sql", "")
            except Exception as exc:
                reference_sql = ""
                print(f"读取参考 SQL 失败：{exc}")

            category, detail = _classify(
                outputs.get("sql"), reference_sql, outputs.get("params")
            )
            buckets[category].append(
                {
                    "question": inputs.get("question", ""),
                    "sql": (outputs.get("sql") or "").strip(),
                    "reference_sql": str(reference_sql).strip(),
                    "detail": detail,
                    "comment": fb.comment,
                }
            )

        print("失败分类统计：")
        for name in CATEGORIES:
            if buckets.get(name):
                print(f"  {name}: {len(buckets[name])}")
        others = [k for k in buckets if k not in CATEGORIES]
        for name in others:
            print(f"  {name}: {len(buckets[name])}")

        for name in CATEGORIES + tuple(others):
            items = buckets.get(name)
            if not items:
                continue
            print("-" * 78)
            print(f"【{name}】{len(items)} 条")
            shown = items if show_all else items[:3]
            for item in shown:
                print(f"  问题：{item['question']}")
                print(f"  分类依据：{item['detail']}")
                if show_all:
                    print(f"  模型SQL：{item['sql'][:400].replace(chr(10), ' ')}")
                    print(f"  参考SQL：{item['reference_sql'][:400].replace(chr(10), ' ')}")
            if not show_all and len(items) > 3:
                print(f"  ... 其余 {len(items) - 3} 条省略（--all 查看全部）")
        print()

    print("分类口径：执行失败=SQL跑不通；数据集错误=参考SQL本身跑不通；")
    print("列数不同-参考多返回辅助列=共有列值一致，参考SQL多算了问题没问的列；")
    print("列数不同-粒度或口径分歧=共有列行数不一致；列数不同-共有列值不一致=确实算错；")
    print("行数不同=列数同但结果行数不一致；别名=值一致仅列名不同；精度=六位小数后一致。")


if __name__ == "__main__":
    main()
