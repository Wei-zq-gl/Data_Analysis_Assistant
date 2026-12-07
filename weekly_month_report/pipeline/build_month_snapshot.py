# -*- coding: utf-8 -*-
"""月报取数：从 data.sqlite 读取月度周期及上月同长度周期的原始明细，落盘为不可变快照。

- 指标口径直接复用 nl2sql.py 的 METRICS、DIMENSIONS 与 TABLE_FILTERS；
- 明细查询、只读连接、字段门禁、校验和算法复用周报 fetch_snapshot.py，不在本文件重写；
- 环比沿用「上月同期」：起止日与本期同长度；本期长度超过上月自然日时，上月取整月；
- 快照同时保存 SQL 聚合参考值，归一化阶段逐项对账，避免 Python 重算与 SQL 口径漂移。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from calendar import monthrange
from datetime import date, datetime, timedelta
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
PIPELINE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PIPELINE_DIR))

from config import DATA_DB_PATH
from fetch_snapshot import (
    PROCESS_AGG_SQL,
    SourceError,
    build_period_sql,
    business_detail_sql,
    check_columns,
    checksum,
    fetch_rows,
    open_readonly,
    process_detail_sql,
)
from nl2sql import BUSINESS_TABLE, DIMENSIONS, PROCESS_TABLE, TABLE_FILTERS

SNAPSHOT_ROOT = PIPELINE_DIR / "snapshots"

# 员工过程指标：与 METRICS 的周均值口径一致，按工号分组
EMPLOYEE_PROCESS_SQL = (
    f"SELECT 工号 AS employee_id, "
    f"SUM(触碰率) * 1.0 / NULLIF(COUNT(CASE WHEN 触碰率 > 0 THEN 1 END), 0) AS touch_rate, "
    f"SUM(渗透率) * 1.0 / NULLIF(COUNT(CASE WHEN 渗透率 > 0 THEN 1 END), 0) AS penetration_rate, "
    f"SUM(电话码) * 1.0 / NULLIF(COUNT(CASE WHEN 电话码 > 0 THEN 1 END), 0) AS phone_code "
    f"FROM {PROCESS_TABLE} WHERE 日期 >= ? AND 日期 < ? AND {TABLE_FILTERS[PROCESS_TABLE]} "
    f"GROUP BY 工号 ORDER BY 工号"
)

# 金额分箱直接使用 nl2sql 已注册的维度表达式，避免在报表侧另写阈值
BIN_SQL = (
    f"SELECT {DIMENSIONS['金额分箱']['expr']} AS bin_name, "
    f"COUNT(*) AS case_count, "
    f"SUM(CASE WHEN 是否回收 = '是' THEN 1 ELSE 0 END) AS recovered_cases, "
    f"SUM(期初金额) AS opening_amount, "
    f"SUM(出催金额) AS recovery_amount "
    f"FROM {BUSINESS_TABLE} WHERE 日期 >= ? AND 日期 < ? "
    f"GROUP BY bin_name ORDER BY bin_name"
)

DAILY_SQL = (
    f"SELECT substr(日期, 1, 10) AS day, "
    f"COUNT(*) AS case_count, "
    f"SUM(CASE WHEN 是否回收 = '是' THEN 1 ELSE 0 END) AS recovered_cases, "
    f"SUM(期初金额) AS opening_amount, "
    f"SUM(出催金额) AS recovery_amount "
    f"FROM {BUSINESS_TABLE} WHERE 日期 >= ? AND 日期 < ? "
    f"GROUP BY day ORDER BY day"
)


def parse_month_period(start_text: str, end_text: str) -> tuple[date, date, date, date]:
    """校验月报周期，并计算上月同期（同长度）起止日。"""
    try:
        start = date.fromisoformat(start_text)
        end = date.fromisoformat(end_text)
    except ValueError as error:
        raise SourceError(f"周期格式应为 YYYY-MM-DD：{error}") from error
    if start.day != 1:
        raise SourceError("月报周期必须从当月 1 日开始")
    if end < start:
        raise SourceError("结束日期早于开始日期")
    if (start.year, start.month) != (end.year, end.month):
        raise SourceError("月报周期必须在同一个月内")

    days = (end - start).days + 1
    prev_start = date(start.year - 1, 12, 1) if start.month == 1 else date(start.year, start.month - 1, 1)
    prev_end = prev_start + timedelta(days=days - 1)
    # 本期为整月时，上月按自然月末截断，避免 31 天月份无法对比
    if prev_end.month != prev_start.month:
        prev_end = prev_start.replace(day=monthrange(prev_start.year, prev_start.month)[1])
    return start, end, prev_start, prev_end


def build_snapshot(db_path: Path, start: date, end: date, prev_start: date, prev_end: date) -> dict:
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
                "employee_process": fetch_rows(conn, EMPLOYEE_PROCESS_SQL, params),
                "bins": fetch_rows(conn, BIN_SQL, params),
                "daily": fetch_rows(conn, DAILY_SQL, params),
            },
            "previous": {
                "period": fetch_rows(conn, build_period_sql(False), prev_params)[0],
                "employees": fetch_rows(conn, build_period_sql(True), prev_params),
                "process": fetch_rows(conn, PROCESS_AGG_SQL, prev_params)[0],
                "employee_process": fetch_rows(conn, EMPLOYEE_PROCESS_SQL, prev_params),
                "bins": fetch_rows(conn, BIN_SQL, prev_params),
                "daily": fetch_rows(conn, DAILY_SQL, prev_params),
            },
        }
    finally:
        conn.close()

    for label, rows in (("本期", business_rows), ("上月同期", prev_business_rows)):
        if not rows:
            raise SourceError(f"{label}在业绩表没有数据，请检查日期范围")
    if not process_rows:
        raise SourceError("本期在过程表没有数据，请检查日期范围")

    snapshot = {
        "schema_version": "1.0",
        "kind": "month_source_snapshot",
        "source": {
            "type": "sqlite",
            "database": str(db_path.resolve()),
            "tables": {"business": BUSINESS_TABLE, "process": PROCESS_TABLE},
            "filter": {"business": None, "process": TABLE_FILTERS[PROCESS_TABLE]},
        },
        "period": {
            "granularity": "month",
            "start": start.isoformat(),
            "end": end.isoformat(),
            "prev_start": prev_start.isoformat(),
            "prev_end": prev_end.isoformat(),
            "days": (end - start).days + 1,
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
            {"name": "employee_process", "sql": EMPLOYEE_PROCESS_SQL, "params": params, "row_count": len(reference["current"]["employee_process"])},
            {"name": "bin_aggregate", "sql": BIN_SQL, "params": params, "row_count": len(reference["current"]["bins"])},
            {"name": "daily_aggregate", "sql": DAILY_SQL, "params": params, "row_count": len(reference["current"]["daily"])},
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
    parser = argparse.ArgumentParser(description="月报取数：生成月度原始快照")
    parser.add_argument("--start", required=True, help="周期开始日期，必须为当月 1 日")
    parser.add_argument("--end", required=True, help="周期结束日期，含当天")
    parser.add_argument("--db", type=Path, default=Path(DATA_DB_PATH))
    parser.add_argument("--out-dir", type=Path, default=SNAPSHOT_ROOT)
    args = parser.parse_args(argv)

    try:
        start, end, prev_start, prev_end = parse_month_period(args.start, args.end)
        if not args.db.exists():
            raise SourceError(f"数据库不存在：{args.db}")
        snapshot = build_snapshot(args.db, start, end, prev_start, prev_end)
    except (SourceError, sqlite3.Error) as error:
        print(f"失败：{error}", file=sys.stderr)
        return 1

    folder = args.out_dir / f"month_{start.isoformat()}_{end.isoformat()}"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "raw.json"
    path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")

    current = snapshot["sql_reference"]["current"]["period"]
    previous = snapshot["sql_reference"]["previous"]["period"]
    print(f"快照：{path}")
    print(
        f"本期：案件 {current['case_count']}，期初 {current['opening_amount']}，"
        f"回收 {current['recovery_amount']}，回收率 {current['recovery_rate']:.4%}"
    )
    print(
        f"上月同期：回收率 {previous['recovery_rate']:.4%}；"
        f"明细：本期业绩 {len(snapshot['business_rows'])} 行、过程 {len(snapshot['process_rows'])} 行"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
