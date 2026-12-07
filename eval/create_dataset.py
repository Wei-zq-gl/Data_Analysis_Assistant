"""创建 LangSmith Dataset：把 test_cases.py 里的 100 条用例上传到 LangSmith

用法：
  set LANGCHAIN_API_KEY=你的key
  python eval/create_dataset.py

会创建一个名为 "NL2SQL-Benchmark" 的 dataset（已存在会原地更新用例）。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from langsmith import Client
from eval.test_cases import CASES

DATASET_NAME = "NL2SQL-Benchmark"
DATASET_DESC = "员工业绩数据助手的 NL2SQL 基准测试集：100 条覆盖基础取数/过程数据/两表关联/追问/口语化长对话的问题 + 手写 reference SQL"


def main():
    api_key = os.getenv("LANGSMITH_API_KEY") or os.getenv("LANGCHAIN_API_KEY")
    if not api_key:
        print("错误：未设置 LANGSMITH_API_KEY 环境变量")
        sys.exit(1)

    client = Client(api_key=api_key)

    # 已有同名 dataset 就原地更新：保留 dataset id，历史实验仍能关联
    try:
        dataset = client.read_dataset(dataset_name=DATASET_NAME)
        print(f"发现已有 dataset '{dataset.name}'，原地更新用例")
    except Exception:
        dataset = client.create_dataset(
            dataset_name=DATASET_NAME,
            description=DATASET_DESC,
        )
        print(f"创建 dataset: {dataset.name} (id={dataset.id})")

    # 按问题文本对齐已有用例，不依赖接口返回顺序
    existing = {}
    for example in client.list_examples(dataset_id=dataset.id):
        question = (example.inputs or {}).get("question", "")
        existing[question] = example

    to_create = []
    for case in CASES:
        example = existing.get(case["question"])
        if example:
            client.update_example(
                example_id=example.id,
                outputs={
                    "reference_sql": case["reference_sql"],
                    "key_columns": case["key_columns"],
                },
                metadata={"case_id": case["id"], "category": case["category"]},
            )
        else:
            to_create.append(case)

    if to_create:
        client.create_examples(
            dataset_id=dataset.id,
            examples=[
                {
                    "inputs": {"question": c["question"]},
                    "outputs": {
                        "reference_sql": c["reference_sql"],
                        "key_columns": c["key_columns"],
                    },
                    "metadata": {"case_id": c["id"], "category": c["category"]},
                }
                for c in to_create
            ],
        )

    # 问法已改写的旧用例从 dataset 移除
    valid_questions = {c["question"] for c in CASES}
    for question, example in existing.items():
        if question not in valid_questions:
            client.delete_example(example_id=example.id)

    print(f"已同步 {len(CASES)} 条用例到 '{DATASET_NAME}'")
    print(f"平台地址：https://smith.langchain.com/datasets/{dataset.id}")


if __name__ == "__main__":
    main()
