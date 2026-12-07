# -*- coding: utf-8 -*-
"""阶段 1 取数：从 data.sqlite 读取指定周期的原始明细，落盘为不可变快照。

- 指标口径复用 nl2sql.py 的 METRICS 与 TABLE_FILTERS，不在本文件另写公式；
- 快照同时保存 SQL 聚合参考值，归一化阶段用它对账，避免 Python 重算与 SQL 口径漂移；
- 只读打开数据库，不修改业务库。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))

from config import DATA_DB_PATH
from nl2sql import BUSINESS_TABLE, METRICS, PROCESS_TABLE, TABLE_FILTERS

SNAPSHOT_ROOT = Path(__file__).resolve().parent / "snapshots"

REQUIRED_COLUMNS = {
    BUSINESS_TABLE: ("日期", "案件号", "期初金额", "工号", "是否回收", "出催日期", "出催金额", "出催户数"),
    PROCESS_TABLE: ("日期", "工号", "触碰率", "渗透率", "电话码"),
}


class SourceError(RuntimeError):
    """数据源不满足契约：表或字段缺失、周期非法。"""


def open_readonly(db_path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)


def check_columns(conn: sqlite3.Connection) -> None:
    for table, required in REQUIRED_COLUMNS.items():
        actual = {row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')}
        missing = [name for name in required if name not in actual]
        if missing:
            raise SourceError(f"表 {table} 缺少字段：{'、'.join(missing)}")


def parse_period(start_text: str, end_text: str) -> tuple[date, date]:
    try:
        start = date.fromisoformat(start_text)
        end = date.fromisoformat(end_text)
    except ValueError as error:
        raise SourceError(f"周期格式应为 YYYY-MM-DD：{error}") from error
    if end < start:
        raise SourceError("结束日期早于开始日期")
    if (end - start).days != 6:
        raise SourceError("阶段 1 只支持 7 天自然周（含首尾）")
    if start.weekday() != 0:
        raise SourceError("周报周期必须从周一开始")
    return start, end


def fetch_rows(conn: sqlite3.Connection, sql: str, params: list) -> list[dict]:
    conn.row_factory = sqlite3.Row
    try:
        return [dict(row) for row in conn.execute(sql, params).fetchall()]
    finally:
        conn.row_factory = None


def build_period_sql(group_by_employee: bool) -> str:
    columns = [
        f"{METRICS['opening_amount']['expr']} AS opening_amount",
        f"{METRICS['recovery_amount']['expr']} AS recovery_amount",
        f"{METRICS['case_count']['expr']} AS case_count",
        "SUM(CASE WHEN 是否回收 = '是' THEN 1 ELSE 0 END) AS recovered_cases",
        f"{METRICS['recovery_rate']['expr']} AS recovery_rate",
    ]
    if group_by_employee:
        columns.insert(0, "工号 AS employee_id")
        return (
            f"SELECT {', '.join(columns)} FROM {BUSINESS_TABLE} "
            "WHERE 日期 >= ? AND 日期 < ? GROUP BY 工号 ORDER BY 工号"
        )
    return f"SELECT {', '.join(columns)} FROM {BUSINESS_TABLE} WHERE 日期 >= ? AND 日期 < ?"


PROCESS_AGG_SQL = (
    f"SELECT {METRICS['touch_rate']['expr']} AS touch_rate, "
    f"{METRICS['penetration_rate']['expr']} AS penetration_rate, "
    f"{METRICS['phone_code']['expr']} AS phone_code "
    f"FROM {PROCESS_TABLE} WHERE 日期 >= ? AND 日期 < ? "
    f"AND {TABLE_FILTERS[PROCESS_TABLE]}"
)


def business_detail_sql() -> str:
    columns = ", ".join(REQUIRED_COLUMNS[BUSINESS_TABLE])
    return f"SELECT {columns} FROM {BUSINESS_TABLE} WHERE 日期 >= ? AND 日期 < ? ORDER BY 日期, 案件号"


def process_detail_sql() -> str:
    columns = ", ".join(REQUIRED_COLUMNS[PROCESS_TABLE])
    return f"SELECT {columns} FROM {PROCESS_TABLE} WHERE 日期 >= ? AND 日期 < ? ORDER BY 工号, 日期"


def checksum(
    business_rows: list[dict],
    previous_business_rows: list[dict],
    process_rows: list[dict],
    previous_process_rows: list[dict],
) -> str:
    payload = json.dumps(
        {
            "business_rows": business_rows,
            "previous_business_rows": previous_business_rows,
            "process_rows": process_rows,
            "previous_process_rows": previous_process_rows,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def build_snapshot(db_path: Path, start: date, end: date) -> dict:
    prev_start = start - timedelta(days=7)
    prev_end = start - timedelta(days=1)
    params = [start.isoformat(), (end + timedelta(days=1)).isoformat()]
    prev_params = [prev_start.isoformat(), (prev_end + timedelta(days=1)).isoformat()]

    conn = open_readonly(db_path)
    try:
        check_columns(conn)
        business_rows = fetch_rows(conn, business_detail_sql(), params)
        process_rows = fetch_rows(conn, process_detail_sql(), params)
        prev_business_rows = fetch_rows(conn, business_detail_sql(), prev_params)
        prev_process_rows = fetch_rows(conn, process_detail_sql(), prev_params)

        reference = {
            "current": {
                "period": fetch_rows(conn, build_period_sql(False), params)[0],
                "employees": fetch_rows(conn, build_period_sql(True), params),
                "process": fetch_rows(conn, PROCESS_AGG_SQL, params)[0],
            },
            "previous": {
                "period": fetch_rows(conn, build_period_sql(False), prev_params)[0],
                "employees": fetch_rows(conn, build_period_sql(True), prev_params),
                "process": fetch_rows(conn, PROCESS_AGG_SQL, prev_params)[0],
            },
        }
    finally:
        conn.close()

    for label, rows in (("本周", business_rows), ("上周", prev_business_rows)):
        if not rows:
            raise SourceError(f"{label}周期在业绩表没有数据，请检查日期范围")
    if not process_rows:
        raise SourceError("本周周期在过程表没有数据，请检查日期范围")

    snapshot = {
        "schema_version": "1.0",
        "kind": "weekly_source_snapshot",
        "source": {
            "type": "sqlite",
            "database": str(db_path.resolve()),
            "tables": {"business": BUSINESS_TABLE, "process": PROCESS_TABLE},
            "filter": {"business": None, "process": TABLE_FILTERS[PROCESS_TABLE]},
        },
        "period": {
            "granularity": "week",
            "start": start.isoformat(),
            "end": end.isoformat(),
            "prev_start": prev_start.isoformat(),
            "prev_end": prev_end.isoformat(),
            "days": 7,
        },
        "fetched_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "queries": [
            {"name": "business_detail", "sql": business_detail_sql(), "params": params, "row_count": len(business_rows)},
            {"name": "process_detail", "sql": process_detail_sql(), "params": params, "row_count": len(process_rows)},
            {"name": "business_detail_prev", "sql": business_detail_sql(), "params": prev_params, "row_count": len(prev_business_rows)},
            {"name": "process_detail_prev", "sql": process_detail_sql(), "params": prev_params, "row_count": len(prev_process_rows)},
            {"name": "period_aggregate", "sql": build_period_sql(False), "params": params, "row_count": 1},
            {"name": "employee_aggregate", "sql": build_period_sql(True), "params": params, "row_count": len(reference["current"]["employees"])},
            {"name": "process_aggregate", "sql": PROCESS_AGG_SQL, "params": params, "row_count": 1},
        ],
        "business_rows": business_rows,
        "previous_business_rows": prev_business_rows,
        "process_rows": process_rows,
        "previous_process_rows": prev_process_rows,
        "sql_reference": reference,
    }
    snapshot["checksum"] = checksum(
        business_rows, prev_business_rows, process_rows, prev_process_rows
    )
    return snapshot


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="阶段 1 取数：生成周报原始快照")
    parser.add_argument("--start", required=True, help="周期开始日期，格式 YYYY-MM-DD")
    parser.add_argument("--end", required=True, help="周期结束日期，含当天，格式 YYYY-MM-DD")
    parser.add_argument("--db", type=Path, default=Path(DATA_DB_PATH))
    parser.add_argument("--out-dir", type=Path, default=SNAPSHOT_ROOT)
    args = parser.parse_args(argv)

    try:
        start, end = parse_period(args.start, args.end)
        if not args.db.exists():
            raise SourceError(f"数据库不存在：{args.db}")
        snapshot = build_snapshot(args.db, start, end)
    except (SourceError, sqlite3.Error) as error:
        print(f"失败：{error}", file=sys.stderr)
        return 1

    folder = args.out_dir / f"week_{start.isoformat()}_{end.isoformat()}"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "raw.json"
    path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")

    current = snapshot["sql_reference"]["current"]["period"]
    print(f"快照：{path}")
    print(
        f"本周：案件 {current['case_count']}，期初金额 {current['opening_amount']}，"
        f"回收金额 {current['recovery_amount']}，回收率 {current['recovery_rate']:.4%}"
    )
    print(
        f"明细：本周业绩 {len(snapshot['business_rows'])} 行、过程 {len(snapshot['process_rows'])} 行；"
        f"上周业绩 {len(snapshot['previous_business_rows'])} 行、过程 {len(snapshot['previous_process_rows'])} 行"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
