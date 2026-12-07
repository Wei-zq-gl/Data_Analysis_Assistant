# -*- coding: utf-8 -*-
"""周报分析数据：周快照 -> 周报 4 页结构所需的完整分析 JSON。

- 复用月报的分箱、员工贡献、结构效率、过程相关性和培训计算函数；
- 只读取周快照，不访问数据库，不补造数字；
- 周期合计、员工、团队过程指标与快照内 SQL 参考值对账；
- 分箱、每日、员工过程指标由同一批明细计算，周快照没有对应 SQL 参考值，不伪造对账标记。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

PIPELINE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(PIPELINE_DIR))

from build_month_report import (  # noqa: E402
    MIN_CASES_FOR_RANK,
    TARGET_RATE,
    WEEKDAY_NAMES,
    WEEKDAY_WEIGHT,
    WEEKEND_WEIGHT,
    build_bin_decomposition,
    build_daily,
    build_employee_table,
    build_training,
    build_weekend_stats,
    collect_dimensions,
    collect_employee_process,
    pct,
    pp,
)
from normalize import (  # noqa: E402
    DataError,
    RATE_SCALE,
    collect_business,
    collect_process,
    need,
    reconcile,
    recovery_rate,
    to_number,
    verify_checksum,
)

OUT_ROOT = PIPELINE_DIR / "out"


def build_change_contributions(
    current: dict,
    previous: dict,
    current_total: Decimal,
    previous_total: Decimal,
) -> dict[str, Decimal]:
    """按加权回收率变化计算员工贡献，合计严格等于整体回收率变化。"""
    contributions = {}
    for employee_id, row in current.items():
        if employee_id not in previous:
            raise DataError(f"员工 {employee_id} 在上周缺失，无法计算环比贡献")
        previous_row = previous[employee_id]
        current_rate = recovery_rate(row["recovery_amount"], row["opening_amount"], employee_id)
        previous_rate = recovery_rate(previous_row["recovery_amount"], previous_row["opening_amount"], employee_id)
        contributions[employee_id] = (
            row["opening_amount"] / current_total * current_rate
            - previous_row["opening_amount"] / previous_total * previous_rate
        )
    return contributions


def build_week_target_plan(
    end: date,
    opening: Decimal,
    recovered: Decimal,
    daily_rows: list[dict],
) -> dict:
    """从周结束后一天起，按未来 7 个自然日分配 35% 目标缺口。"""
    target_amount = opening * TARGET_RATE
    gap = target_amount - recovered
    if gap <= 0:
        raise DataError("本周已达成 35% 目标，不需要追赶计划")

    plan_start = end + timedelta(days=1)
    plan_end = plan_start + timedelta(days=6)
    days = []
    cursor = plan_start
    while cursor <= plan_end:
        weight = WEEKEND_WEIGHT if cursor.weekday() >= 5 else WEEKDAY_WEIGHT
        days.append((cursor, weight))
        cursor += timedelta(days=1)
    weight_sum = sum((weight for _, weight in days), Decimal(0))

    recent = daily_rows[-5:]
    if not recent:
        raise DataError("缺少近期每日数据，无法计算追赶倍数")
    recent_avg = sum((Decimal(str(item["recovery_amount"])) for item in recent), Decimal(0)) / len(recent)

    rows = []
    cumulative = Decimal(0)
    for day, weight in days:
        need_amount = gap * weight / weight_sum
        cumulative += need_amount
        rows.append(
            {
                "date": day.isoformat(),
                "weekday": WEEKDAY_NAMES[day.weekday()],
                "kind": "周末" if day.weekday() >= 5 else "工作日",
                "weight": float(weight),
                "need_amount": to_number(need_amount.quantize(Decimal("1"), rounding=ROUND_HALF_UP)),
                "cumulative_amount": to_number((recovered + cumulative).quantize(Decimal("1"), rounding=ROUND_HALF_UP)),
                "cumulative_rate": pct((recovered + cumulative) / opening),
                "remaining_amount": to_number((gap - cumulative).quantize(Decimal("1"), rounding=ROUND_HALF_UP)),
            }
        )
    return {
        "target_rate": float(TARGET_RATE),
        "target_amount": to_number(target_amount.quantize(Decimal("1"), rounding=ROUND_HALF_UP)),
        "recovered_amount": to_number(recovered),
        "gap_amount": to_number(gap.quantize(Decimal("1"), rounding=ROUND_HALF_UP)),
        "opening_amount": to_number(opening),
        "plan_start": plan_start.isoformat(),
        "plan_end": plan_end.isoformat(),
        "day_count": len(days),
        "weekend_weight": float(WEEKEND_WEIGHT),
        "recent_daily_average": to_number(recent_avg.quantize(Decimal("1"), rounding=ROUND_HALF_UP)),
        "multiple_min": float((min(Decimal(str(row["need_amount"])) for row in rows) / recent_avg).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
        "multiple_max": float((max(Decimal(str(row["need_amount"])) for row in rows) / recent_avg).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
        "rows": rows,
    }


def build_report(snapshot: dict, snapshot_path: Path) -> dict:
    if need(snapshot, "schema_version", "snapshot") != "1.0":
        raise DataError("快照版本不受支持")
    if need(snapshot, "kind", "snapshot") != "weekly_source_snapshot":
        raise DataError("快照类型不正确，周报需要 weekly_source_snapshot")
    verify_checksum(snapshot)

    period = need(snapshot, "period", "snapshot")
    start = date.fromisoformat(need(period, "start", "snapshot.period"))
    end = date.fromisoformat(need(period, "end", "snapshot.period"))
    prev_start = date.fromisoformat(need(period, "prev_start", "snapshot.period"))
    prev_end = date.fromisoformat(need(period, "prev_end", "snapshot.period"))
    if (end - start).days + 1 != (prev_end - prev_start).days + 1:
        raise DataError("本周与上周周期长度不一致")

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
    current_bins, current_daily, employee_bins = collect_dimensions(
        need(snapshot, "business_rows", "snapshot"), start, end, "business_rows"
    )
    previous_bins, previous_daily, _ = collect_dimensions(
        need(snapshot, "previous_business_rows", "snapshot"),
        prev_start,
        prev_end,
        "previous_business_rows",
    )
    employee_process, _ = collect_employee_process(
        need(snapshot, "process_rows", "snapshot"), start, end, "process_rows"
    )

    reference = need(snapshot, "sql_reference", "snapshot")
    reconcile(
        {"totals": current_totals, "employees": current_employees, "process": current_process},
        need(reference, "current", "snapshot.sql_reference"),
        "本周",
    )
    reconcile(
        {"totals": prev_totals, "employees": prev_employees, "process": previous_process},
        need(reference, "previous", "snapshot.sql_reference"),
        "上周",
    )

    current_rate = recovery_rate(current_totals["recovery_amount"], current_totals["opening_amount"], "本周回收率")
    previous_rate = recovery_rate(prev_totals["recovery_amount"], prev_totals["opening_amount"], "上周回收率")
    current_case_rate = Decimal(current_totals["recovered_cases"]) / Decimal(current_totals["case_count"])
    previous_case_rate = Decimal(prev_totals["recovered_cases"]) / Decimal(prev_totals["case_count"])

    contributions = build_change_contributions(
        current_employees,
        prev_employees,
        current_totals["opening_amount"],
        prev_totals["opening_amount"],
    )
    bins_decomposition = build_bin_decomposition(
        current_bins, previous_bins, current_totals["opening_amount"], prev_totals["opening_amount"]
    )
    daily_rows = build_daily(current_daily)
    weekend_stats = build_weekend_stats(daily_rows)
    target_plan = build_week_target_plan(
        end, current_totals["opening_amount"], current_totals["recovery_amount"], daily_rows
    )

    employees, top, bottom, total_row = build_employee_table(
        current_employees,
        prev_employees,
        employee_process,
        employee_bins,
        current_process,
        {
            **current_totals,
            "previous_recovery_rate": previous_rate,
        },
    )
    training = build_training(bottom, bins_decomposition)

    top_ids = {row["employee_id"] for row in top}
    bottom_ids = {row["employee_id"] for row in bottom}
    group_contributions = {
        "top3_pp": pp(sum((contributions[employee_id] for employee_id in top_ids), Decimal(0))),
        "bottom3_pp": pp(sum((contributions[employee_id] for employee_id in bottom_ids), Decimal(0))),
        "middle_pp": pp(
            sum(
                (value for employee_id, value in contributions.items() if employee_id not in top_ids and employee_id not in bottom_ids),
                Decimal(0),
            )
        ),
    }
    total_contribution = group_contributions["top3_pp"] + group_contributions["bottom3_pp"] + group_contributions["middle_pp"]
    actual_change = pp(current_rate - previous_rate)
    if abs(total_contribution - actual_change) > 0.05:
        raise DataError(
            f"员工贡献分解与整体变化不一致：分组合计 {total_contribution:.2f}pp，实际 {actual_change:.2f}pp"
        )

    bin_total = bins_decomposition["structure_pp"] + bins_decomposition["efficiency_pp"]
    if abs(bin_total - actual_change) > 0.05:
        raise DataError(
            f"结构-效率分解与整体变化不一致：分解合计 {bin_total:.2f}pp，实际 {actual_change:.2f}pp"
        )

    iso = start.isocalendar()
    week_label = f"第 {iso.week} 周"
    date_label = f"{start:%Y.%m.%d} - {end:%m.%d}"
    iso_week = f"{iso.year}-W{iso.week:02d}"

    kpis = [
        {
            "key": "opening_amount",
            "label": "期初金额",
            "unit": "元",
            "value": to_number(current_totals["opening_amount"]),
            "previous": to_number(prev_totals["opening_amount"]),
            "change": float(
                ((current_totals["opening_amount"] - prev_totals["opening_amount"]) / prev_totals["opening_amount"]).quantize(
                    RATE_SCALE, rounding=ROUND_HALF_UP
                )
            ),
            "change_type": "ratio",
        },
        {
            "key": "recovery_amount",
            "label": "回收金额",
            "unit": "元",
            "value": to_number(current_totals["recovery_amount"]),
            "previous": to_number(prev_totals["recovery_amount"]),
            "change": float(
                ((current_totals["recovery_amount"] - prev_totals["recovery_amount"]) / prev_totals["recovery_amount"]).quantize(
                    RATE_SCALE, rounding=ROUND_HALF_UP
                )
            ),
            "change_type": "ratio",
        },
        {
            "key": "recovery_rate",
            "label": "回收率",
            "unit": "ratio",
            "value": pct(current_rate),
            "previous": pct(previous_rate),
            "change": pp(current_rate - previous_rate),
            "change_type": "pp",
        },
        {
            "key": "case_count",
            "label": "案件数",
            "unit": "件",
            "value": current_totals["case_count"],
            "previous": prev_totals["case_count"],
            "change": float(
                (
                    (Decimal(current_totals["case_count"]) - Decimal(prev_totals["case_count"]))
                    / Decimal(prev_totals["case_count"])
                ).quantize(RATE_SCALE, rounding=ROUND_HALF_UP)
            ),
            "change_type": "ratio",
        },
        {
            "key": "case_recovery_rate",
            "label": "案件回收率",
            "unit": "ratio",
            "value": pct(current_case_rate),
            "previous": pct(previous_case_rate),
            "change": pp(current_case_rate - previous_case_rate),
            "change_type": "pp",
        },
    ]

    return {
        "schema_version": "1.0",
        "kind": "week_report_data",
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
            "iso_week": iso_week,
        },
        "meta": {
            "title": "周报分析",
            "subtitle": "回收表现与过程指标",
            "week": week_label,
            "period": date_label,
            "kicker": "WEEKLY REPORT",
            "year_week": f"{iso.year} / W{iso.week:02d}",
        },
        "units": {"amount": "元", "rate": "ratio", "count": "件"},
        "kpis": kpis,
        "totals": {
            "current": {
                "opening_amount": to_number(current_totals["opening_amount"]),
                "recovery_amount": to_number(current_totals["recovery_amount"]),
                "case_count": current_totals["case_count"],
                "recovered_cases": current_totals["recovered_cases"],
                "recovery_rate": pct(current_rate),
                "case_recovery_rate": pct(current_case_rate),
            },
            "previous": {
                "opening_amount": to_number(prev_totals["opening_amount"]),
                "recovery_amount": to_number(prev_totals["recovery_amount"]),
                "case_count": prev_totals["case_count"],
                "recovered_cases": prev_totals["recovered_cases"],
                "recovery_rate": pct(previous_rate),
                "case_recovery_rate": pct(previous_case_rate),
            },
        },
        "employees": employees,
        "table": {
            "title": "员工业绩：前 3 名与后 3 名",
            "columns": [
                {"label": "工号", "key": "employee_id", "align": "center", "type": "text"},
                {"label": "期初（万元）", "key": "opening_amount", "align": "center", "type": "amount"},
                {"label": "回收率", "key": "recovery_rate", "align": "center", "type": "rate"},
                {"label": "环比回收率", "key": "wow_pp", "align": "center", "type": "pp"},
                {"label": "案件数量", "key": "case_count", "align": "center", "type": "count"},
                {"label": "触碰率", "key": "touch_rate", "align": "center", "type": "rate"},
                {"label": "渗透率", "key": "penetration_rate", "align": "center", "type": "rate"},
                {"label": "电话码", "key": "phone_code", "align": "center", "type": "count"},
            ],
            "rows": top + bottom,
            "total": total_row,
            "note": (
                "排名按本周金额回收率，仅展示前 3 名与后 3 名，参评要求案件数不少于 10；"
                "环比为回收率较上周的百分点差；期初单位万元；"
                "触碰率/渗透率/电话码为本周均值，空值不计入对应指标分母。"
            ),
        },
        "analysis": {
            "total_pp": actual_change,
            "structure_pp": bins_decomposition["structure_pp"],
            "efficiency_pp": bins_decomposition["efficiency_pp"],
            "bins": bins_decomposition["bins"],
            "groups": group_contributions,
            "weekend": weekend_stats,
            "process": {
                "team": {
                    "touch_rate": pct(current_process["触碰率"]),
                    "penetration_rate": pct(current_process["渗透率"]),
                    "phone_code": float(current_process["电话码"].quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
                    "previous_touch_rate": pct(previous_process["触碰率"]),
                    "previous_penetration_rate": pct(previous_process["渗透率"]),
                    "previous_phone_code": float(previous_process["电话码"].quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
                },
                "top3_ranges": {
                    "touch_rate": [min(row["touch_rate"] for row in top), max(row["touch_rate"] for row in top)],
                    "penetration_rate": [min(row["penetration_rate"] for row in top), max(row["penetration_rate"] for row in top)],
                    "phone_code": [min(row["phone_code"] for row in top), max(row["phone_code"] for row in top)],
                },
                "bottom3_ranges": {
                    "touch_rate": [min(row["touch_rate"] for row in bottom), max(row["touch_rate"] for row in bottom)],
                    "penetration_rate": [min(row["penetration_rate"] for row in bottom), max(row["penetration_rate"] for row in bottom)],
                    "phone_code": [min(row["phone_code"] for row in bottom), max(row["phone_code"] for row in bottom)],
                },
                "correlations": {
                    "touch_rate": correlation_out(employees, "touch_rate"),
                    "penetration_rate": correlation_out(employees, "penetration_rate"),
                    "phone_code": correlation_out(employees, "phone_code"),
                },
            },
        },
        "top3": top,
        "bottom3": bottom,
        "daily": daily_rows,
        "target": target_plan,
        "training": training,
        "quality": {
            "business_rows": len(snapshot["business_rows"]),
            "process_rows": len(snapshot["process_rows"]),
            "process_blank_rows": blank_rows,
            "employees": len(current_employees),
            "employees_missing_previous": sorted(set(current_employees) - set(prev_employees)),
            "employees_extra_previous": sorted(set(prev_employees) - set(current_employees)),
            "recovered_amount_mismatch": mismatch,
            "rank_candidates": len([row for row in employees if row["case_count"] >= MIN_CASES_FOR_RANK]),
        },
        "verification": {
            "snapshot_checksum": "pass",
            "sql_reference_period": "pass",
            "sql_reference_employees": "pass",
            "sql_reference_process": "pass",
        },
    }


def correlation_out(rows: list[dict], key: str) -> float:
    """皮尔逊相关系数，复用月报同样的计算口径。"""
    from build_month_report import correlation_out as month_correlation_out

    return month_correlation_out(rows, key)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="周报归一化：快照生成 4 页结构所需的分析数据 JSON")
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
    out_path = args.out or (OUT_ROOT / f"report_week_analysis_{start}_{end}.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"分析数据：{out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
