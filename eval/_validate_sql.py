"""批量验证 test_cases.py 里的 reference_sql 都能在 data.sqlite 上执行成功"""
import sqlite3
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import DATA_DB_PATH
from eval.test_cases import CASES

errors = []
ok = 0
for case in CASES:
    sql = case["reference_sql"].strip()
    conn = sqlite3.connect(DATA_DB_PATH)
    try:
        df = conn.execute(sql).fetchall()
        col_count = len(conn.execute(sql).description) if conn.execute(sql).description else 0
        ok += 1
        print(f"  OK  {case['id']} [{case['category']}]  cols={col_count} rows={len(df)}")
    except Exception as exc:
        errors.append((case["id"], case["question"], str(exc), sql))
        print(f"  FAIL {case['id']}: {exc}")
    finally:
        conn.close()

print(f"\n{'='*50}")
print(f"通过: {ok}/{len(CASES)}")
if errors:
    print(f"\n失败详情:")
    for cid, q, err, sql in errors:
        print(f"\n--- {cid} ---")
        print(f"问题: {q}")
        print(f"错误: {err}")
        print(f"SQL:\n{sql}")
    sys.exit(1)
else:
    print("全部通过!")
