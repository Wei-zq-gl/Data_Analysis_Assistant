# -*- coding: utf-8 -*-
"""阶段 1 归一化：原始快照 -> 周报数据 JSON。

约束：
- 只读快照文件，不访问数据库；
- 所有必需字段缺失、为空或类型非法都直接报错，不补造数字；
- 用快照内的 SQL 聚合参考值对账，归一化结果与 SQL 口径不一致时失败；
- 输出只含数据层内容（KPI、员工表、质量信息），不含分析文案与计划。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

OUT_ROOT = Path(__file__).resolve().parent / "out"
RATE_SCALE = Decimal("0.000001")
PROCESS_KEYS = ("触碰率", "渗透率", "电话码")
PROCESS_REFERENCE_KEYS = {
    "触碰率": "touch_rate",
    "渗透率": "penetration_rate",
    "电话码": "phone_code",
}
RATE_TOLERANCE = 1e-6


class DataError(RuntimeError):
    """快照或归一化数据不满足契约。"""


def need(mapping: object, key: str, where: str):
    if not isinstance(mapping, dict):
        raise DataError(f"{where} 应为对象")
    if key not in mapping:
        raise DataError(f"{where} 缺少字段 {key}")
    value = mapping[key]
    if value is None:
        raise DataError(f"{where}.{key} 为空")
    if isinstance(value, str) and not value.strip():
        raise DataError(f"{where}.{key} 为空字符串")
    return value


def parse_day(value: object, where: str) -> date:
    if not isinstance(value, str) or len(value) < 10:
        raise DataError(f"{where}.日期 格式非法：{value!r}")
    try:
        return date.fromisoformat(value[:10])
    except ValueError as error:
        raise DataError(f"{where}.日期 格式非法：{value!r}") from error


def parse_money(value: object, where: str) -> Decimal:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError) as error:
        raise DataError(f"{where} 金额非法：{value!r}") from error
    if not number.is_finite() or number < 0:
        raise DataError(f"{where} 金额非法：{value!r}")
    return number


def parse_number(value: object, where: str) -> Decimal:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError) as error:
        raise DataError(f"{where} 数值非法：{value!r}") from error
    if not number.is_finite():
        raise DataError(f"{where} 数值非法：{value!r}")
    return number


def collect_business(rows: list[dict], start: date, end: date, label: str) -> tuple[dict, dict, int]:
    """校验业绩明细并聚合，返回期间合计、员工分桶、出催金额与期初金额不一致数。"""
    employees: dict[str, dict] = {}
    totals = {
        "opening_amount": Decimal(0),
        "recovery_amount": Decimal(0),
        "case_count": 0,
        "recovered_cases": 0,
    }
    mismatch = 0
    for index, row in enumerate(rows):
        where = f"{label}[{index}]"
        day = parse_day(need(row, "日期", where), where)
        if not start <= day <= end:
            raise DataError(f"{where}.日期 超出周期：{day}")
        employee_id = need(row, "工号", where)
        if not isinstance(employee_id, str):
            raise DataError(f"{where}.工号 应为字符串")
        opening = parse_money(need(row, "期初金额", where), where)
        if opening <= 0:
            raise DataError(f"{where}.期初金额 必须大于 0")
        status = need(row, "是否回收", where)
        if status not in ("是", "否"):
            raise DataError(f"{where}.是否回收 取值非法：{status!r}")

        if status == "是":
            recovery = parse_money(need(row, "出催金额", where), where)
            if recovery != opening:
                mismatch += 1
        else:
            recovery = parse_money(row.get("出催金额") or 0, where)

        bucket = employees.setdefault(
            employee_id,
            {
                "employee_id": employee_id,
                "opening_amount": Decimal(0),
                "recovery_amount": Decimal(0),
                "case_count": 0,
                "recovered_cases": 0,
            },
        )
        bucket["opening_amount"] += opening
        bucket["recovery_amount"] += recovery
        bucket["case_count"] += 1
        totals["opening_amount"] += opening
        totals["recovery_amount"] += recovery
        totals["case_count"] += 1
        if status == "是":
            bucket["recovered_cases"] += 1
            totals["recovered_cases"] += 1

    if not employees:
        raise DataError(f"{label} 没有有效业绩明细")
    return totals, employees, mismatch


def collect_process(rows: list[dict], start: date, end: date, label: str) -> tuple[dict, int]:
    """按文档口径计算过程指标周均值：分子累加，分母为该指标大于 0 的行数。"""
    sums = {key: Decimal(0) for key in PROCESS_KEYS}
    counts = {key: 0 for key in PROCESS_KEYS}
    blank_rows = 0
    for index, row in enumerate(rows):
        where = f"{label}[{index}]"
        day = parse_day(need(row, "日期", where), where)
        if not start <= day <= end:
            raise DataError(f"{where}.日期 超出周期：{day}")
        need(row, "工号", where)
        values = {key: row.get(key) for key in PROCESS_KEYS}
        if all(value is None for value in values.values()):
            blank_rows += 1
            continue
        for key, value in values.items():
            if value is None:
                continue
            number = parse_number(value, where)
            sums[key] += number
            if number > 0:
                counts[key] += 1

    result = {}
    for key in PROCESS_KEYS:
        if counts[key] == 0:
            raise DataError(f"{label} 的 {key} 没有有效非空行，无法计算周均值")
        result[key] = sums[key] / counts[key]
    return result, blank_rows


def recovery_rate(recovery: Decimal, opening: Decimal, where: str) -> Decimal:
    if opening == 0:
        raise DataError(f"{where} 期初金额为 0，无法计算回收率")
    return recovery / opening


def change_ratio(current: Decimal, previous: Decimal) -> Decimal | None:
    if previous == 0:
        return None
    return (current - previous) / previous


def to_number(value: Decimal) -> int | float:
    if value == value.to_integral_value():
        return int(value)
    return float(value)


def rate_out(value: Decimal) -> float:
    return float(value.quantize(RATE_SCALE, rounding=ROUND_HALF_UP))


def check_amount(actual: Decimal, expected: object, where: str) -> None:
    if expected is None:
        raise DataError(f"{where} SQL 参考值为空")
    if actual != Decimal(str(expected)):
        raise DataError(f"{where} 对账失败：归一化 {actual}，SQL {expected}")


def check_rate(actual: Decimal, expected: object, where: str) -> None:
    if expected is None:
        raise DataError(f"{where} SQL 参考值为空")
    if abs(float(actual) - float(expected)) > RATE_TOLERANCE:
        raise DataError(f"{where} 对账失败：归一化 {float(actual)}，SQL {expected}")


def check_count(actual: int, expected: object, where: str) -> None:
    if expected is None or int(actual) != int(expected):
        raise DataError(f"{where} 对账失败：归一化 {actual}，SQL {expected}")


def reconcile(computed: dict, reference: dict, label: str) -> None:
    period = reference["period"]
    check_amount(computed["totals"]["opening_amount"], period["opening_amount"], f"{label} 期初金额")
    check_amount(computed["totals"]["recovery_amount"], period["recovery_amount"], f"{label} 回收金额")
    check_count(computed["totals"]["case_count"], period["case_count"], f"{label} 案件数")
    check_count(computed["totals"]["recovered_cases"], period["recovered_cases"], f"{label} 回收案件数")
    check_rate(
        recovery_rate(
            computed["totals"]["recovery_amount"],
            computed["totals"]["opening_amount"],
            f"{label} 回收率",
        ),
        period["recovery_rate"],
        f"{label} 回收率",
    )

    expected_employees = {row["employee_id"]: row for row in reference["employees"]}
    if set(expected_employees) != set(computed["employees"]):
        raise DataError(
            f"{label} 员工集合对账失败：归一化 {sorted(computed['employees'])}，"
            f"SQL {sorted(expected_employees)}"
        )
    for employee_id, row in computed["employees"].items():
        reference_row = expected_employees[employee_id]
        where = f"{label} 员工 {employee_id}"
        check_amount(row["opening_amount"], reference_row["opening_amount"], f"{where} 期初金额")
        check_amount(row["recovery_amount"], reference_row["recovery_amount"], f"{where} 回收金额")
        check_count(row["case_count"], reference_row["case_count"], f"{where} 案件数")
        check_rate(
            recovery_rate(row["recovery_amount"], row["opening_amount"], where),
            reference_row["recovery_rate"],
            f"{where} 回收率",
        )

    process = reference["process"]
    for key, reference_key in PROCESS_REFERENCE_KEYS.items():
        check_rate(computed["process"][key], process[reference_key], f"{label} {key}")


def verify_checksum(snapshot: dict) -> None:
    expected = need(snapshot, "checksum", "snapshot")
    payload = json.dumps(
        {
            "business_rows": snapshot.get("business_rows"),
            "previous_business_rows": snapshot.get("previous_business_rows"),
            "process_rows": snapshot.get("process_rows"),
            "previous_process_rows": snapshot.get("previous_process_rows"),
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    actual = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    if actual != expected:
        raise DataError("快照校验和与明细不一致，快照可能被改动")


def build_report(snapshot: dict, snapshot_path: Path) -> dict:
    if need(snapshot, "schema_version", "snapshot") != "1.0":
        raise DataError("快照版本不受支持")
    if need(snapshot, "kind", "snapshot") != "weekly_source_snapshot":
        raise DataError("快照类型不正确")
    verify_checksum(snapshot)

    period = need(snapshot, "period", "snapshot")
    start = date.fromisoformat(need(period, "start", "snapshot.period"))
    end = date.fromisoformat(need(period, "end", "snapshot.period"))
    prev_start = date.fromisoformat(need(period, "prev_start", "snapshot.period"))
    prev_end = date.fromisoformat(need(period, "prev_end", "snapshot.period"))

    current_totals, current_employees, mismatch = collect_business(
        need(snapshot, "business_rows", "snapshot"), start, end, "business_rows"
    )
    prev_totals, prev_employees, _ = collect_business(
        need(snapshot, "previous_business_rows", "snapshot"),
        prev_start,
        prev_end,
        "previous_business_rows",
    )
    current_process, blank_rows = collect_process(
        need(snapshot, "process_rows", "snapshot"), start, end, "process_rows"
    )
    previous_process, _ = collect_process(
        need(snapshot, "previous_process_rows", "snapshot"),
        prev_start,
        prev_end,
        "previous_process_rows",
    )

    computed_current = {
        "totals": current_totals,
        "employees": current_employees,
        "process": current_process,
    }
    computed_previous = {
        "totals": prev_totals,
        "employees": prev_employees,
        "process": previous_process,
    }
    reference = need(snapshot, "sql_reference", "snapshot")
    reconcile(computed_current, need(reference, "current", "snapshot.sql_reference"), "本周")
    reconcile(computed_previous, need(reference, "previous", "snapshot.sql_reference"), "上周")

    current_rate = recovery_rate(
        current_totals["recovery_amount"], current_totals["opening_amount"], "本周回收率"
    )
    previous_rate = recovery_rate(
        prev_totals["recovery_amount"], prev_totals["opening_amount"], "上周回收率"
    )

    kpis = [
        {
            "key": "recovery_amount",
            "label": "回收金额",
            "unit": "元",
            "value": to_number(current_totals["recovery_amount"]),
            "previous": to_number(prev_totals["recovery_amount"]),
            "change": _float_or_none(
                change_ratio(current_totals["recovery_amount"], prev_totals["recovery_amount"])
            ),
            "change_type": "ratio",
        },
        {
            "key": "recovery_rate",
            "label": "回收率",
            "unit": "ratio",
            "value": rate_out(current_rate),
            "previous": rate_out(previous_rate),
            "change": _float_or_none((current_rate - previous_rate) * 100),
            "change_type": "pp",
        },
        {
            "key": "case_count",
            "label": "案件数",
            "unit": "件",
            "value": current_totals["case_count"],
            "previous": prev_totals["case_count"],
            "change": _float_or_none(
                change_ratio(
                    Decimal(current_totals["case_count"]), Decimal(prev_totals["case_count"])
                )
            ),
            "change_type": "ratio",
        },
        {
            "key": "touch_rate",
            "label": "平均触碰率",
            "unit": "ratio",
            "value": rate_out(current_process["触碰率"]),
            "previous": rate_out(previous_process["触碰率"]),
            "change": _float_or_none((current_process["触碰率"] - previous_process["触碰率"]) * 100),
            "change_type": "pp",
        },
    ]

    missing_previous = sorted(set(current_employees) - set(prev_employees))
    table_rows = []
    for employee_id, row in current_employees.items():
        previous_row = prev_employees.get(employee_id)
        wow = None
        if previous_row is not None:
            wow = _float_or_none(
                change_ratio(row["recovery_amount"], previous_row["recovery_amount"])
            )
        table_rows.append(
            {
                "employee_id": employee_id,
                "opening_amount": to_number(row["opening_amount"]),
                "case_count": row["case_count"],
                "recovery_amount": to_number(row["recovery_amount"]),
                "recovery_rate": rate_out(
                    recovery_rate(row["recovery_amount"], row["opening_amount"], employee_id)
                ),
                "wow": wow,
            }
        )
    table_rows.sort(key=lambda item: (-item["recovery_amount"], item["employee_id"]))

    total_row = {
        "employee_id": "合计",
        "opening_amount": to_number(current_totals["opening_amount"]),
        "case_count": current_totals["case_count"],
        "recovery_amount": to_number(current_totals["recovery_amount"]),
        "recovery_rate": rate_out(current_rate),
        "wow": _float_or_none(
            change_ratio(current_totals["recovery_amount"], prev_totals["recovery_amount"])
        ),
        "total": True,
    }

    iso = start.isocalendar()
    return {
        "schema_version": "1.0",
        "kind": "weekly_report_data",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "source": {
            "snapshot": str(snapshot_path.resolve()),
            "snapshot_checksum": snapshot["checksum"],
            "database": need(need(snapshot, "source", "snapshot"), "database", "snapshot.source"),
        },
        "period": {
            "granularity": "week",
            "start": start.isoformat(),
            "end": end.isoformat(),
            "prev_start": prev_start.isoformat(),
            "prev_end": prev_end.isoformat(),
            "days": (end - start).days + 1,
            "iso_week": f"{iso.year}-W{iso.week:02d}",
        },
        "meta": {
            "title": "催收周报",
            "subtitle": "回收表现与过程指标",
            "week": f"第 {iso.week} 周",
            "period": f"{start:%Y.%m.%d} - {end:%m.%d}",
            "kicker": "WEEKLY REPORT",
            "year_week": f"{iso.year} / W{iso.week:02d}",
        },
        "units": {"amount": "元", "rate": "ratio", "count": "件"},
        "kpis": kpis,
        "table": {
            "title": "员工业绩：回收金额与回收率",
            "columns": [
                {"label": "工号", "key": "employee_id", "align": "left", "type": "text"},
                {"label": "期初金额", "key": "opening_amount", "align": "right", "type": "amount"},
                {"label": "案件数", "key": "case_count", "align": "right", "type": "count"},
                {"label": "回收金额", "key": "recovery_amount", "align": "right", "type": "amount"},
                {"label": "回收率", "key": "recovery_rate", "align": "right", "type": "rate"},
                {"label": "环比", "key": "wow", "align": "right", "type": "change"},
            ],
            "rows": table_rows,
            "total": total_row,
            "note": "口径：回收率 = 回收金额 / 期初金额；环比为回收金额较上周变化；出催金额仅在已回收案件计价。",
        },
        "quality": {
            "business_rows": len(snapshot["business_rows"]),
            "process_rows": len(snapshot["process_rows"]),
            "process_blank_rows": blank_rows,
            "employees": len(current_employees),
            "employees_missing_previous": missing_previous,
            "recovered_amount_mismatch": mismatch,
        },
        "verification": {
            "snapshot_checksum": "pass",
            "sql_reference_period": "pass",
            "sql_reference_employees": "pass",
            "sql_reference_process": "pass",
        },
    }


def _float_or_none(value: Decimal | None) -> float | None:
    if value is None:
        return None
    return float(value.quantize(RATE_SCALE, rounding=ROUND_HALF_UP))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="阶段 1 归一化：快照生成周报数据 JSON")
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

    try:
        if not args.snapshot.exists():
            raise DataError(f"快照不存在：{args.snapshot}")
        snapshot = json.loads(args.snapshot.read_text(encoding="utf-8"))
        report = build_report(snapshot, args.snapshot)
    except (DataError, json.JSONDecodeError) as error:
        print(f"失败：{error}", file=sys.stderr)
        return 1

    start = report["period"]["start"]
    end = report["period"]["end"]
    out_path = args.out or (OUT_ROOT / f"report_week_{start}_{end}.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    quality = report["quality"]
    print(f"产物：{out_path}")
    print("校验：快照校验和一致；期间、员工、过程三类聚合与 SQL 参考值一致")
    print(
        f"数据质量：业务 {quality['business_rows']} 行，过程 {quality['process_rows']} 行"
        f"（全空 {quality['process_blank_rows']} 行），员工 {quality['employees']} 人，"
        f"上周缺失 {len(quality['employees_missing_previous'])} 人，"
        f"出催金额异常 {quality['recovered_amount_mismatch']} 件"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
