# -*- coding: utf-8 -*-
"""月报归一化与分析：原始快照 -> 月报分析数据 JSON。

- 取数与聚合口径复用周报 normalize.py 的校验、聚合和对账函数；
- 所有必需字段缺失、为空或类型非法直接报错，不补造数字；
- 归一化结果逐项与快照内 SQL 参考值对账，覆盖期间、员工、过程、员工过程、金额分箱、每日聚合；
- 本文件只产出数据与分析证据，不写页面文案；页面文案由 compose_month.py 生成。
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

from normalize import (
    DataError,
    RATE_SCALE,
    check_amount,
    check_count,
    check_rate,
    collect_business,
    collect_process,
    need,
    parse_day,
    parse_money,
    rate_out,
    reconcile,
    recovery_rate,
    to_number,
    verify_checksum,
)

OUT_ROOT = PIPELINE_DIR / "out"
TARGET_RATE = Decimal("0.35")
WEEKEND_WEIGHT = Decimal("0.8")
WEEKDAY_WEIGHT = Decimal("1.0")
MIN_CASES_FOR_RANK = 10
TOP_N = 3
BIN_LABELS = {"小金额": "小", "中金额": "中", "大金额": "大"}
WEEKDAY_NAMES = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")


def bin_name(opening: Decimal) -> str:
    """金额分箱阈值与 nl2sql.DIMENSIONS['金额分箱'] 保持一致。"""
    if opening < 50000:
        return "小金额"
    if opening < 150000:
        return "中金额"
    return "大金额"


def empty_bucket() -> dict:
    return {
        "opening_amount": Decimal(0),
        "recovery_amount": Decimal(0),
        "case_count": 0,
        "recovered_cases": 0,
    }


def add_row(bucket: dict, opening: Decimal, recovery: Decimal, recovered: bool) -> None:
    bucket["opening_amount"] += opening
    bucket["recovery_amount"] += recovery
    bucket["case_count"] += 1
    if recovered:
        bucket["recovered_cases"] += 1


def collect_dimensions(rows: list[dict], start: date, end: date, label: str) -> tuple[dict, dict, dict]:
    """校验业绩明细并按金额分箱、自然日、员工×金额分箱聚合。"""
    bins: dict[str, dict] = {}
    daily: dict[str, dict] = {}
    employee_bins: dict[str, dict] = {}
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
        else:
            recovery = parse_money(row.get("出催金额") or 0, where)

        name = bin_name(opening)
        add_row(bins.setdefault(name, empty_bucket()), opening, recovery, status == "是")
        add_row(daily.setdefault(day.isoformat(), empty_bucket()), opening, recovery, status == "是")
        per_employee = employee_bins.setdefault(employee_id, {})
        add_row(per_employee.setdefault(name, empty_bucket()), opening, recovery, status == "是")

    if not bins or not daily:
        raise DataError(f"{label} 没有有效明细，无法分箱或按日聚合")
    return bins, daily, employee_bins


def collect_employee_process(rows: list[dict], start: date, end: date, label: str) -> tuple[dict, int]:
    """按工号计算过程指标期间均值，口径与 METRICS 一致；全空行跳过。"""
    sums: dict[str, dict[str, Decimal]] = {}
    counts: dict[str, dict[str, int]] = {}
    blank_rows = 0
    for index, row in enumerate(rows):
        where = f"{label}[{index}]"
        day = parse_day(need(row, "日期", where), where)
        if not start <= day <= end:
            raise DataError(f"{where}.日期 超出周期：{day}")
        employee_id = need(row, "工号", where)
        if not isinstance(employee_id, str):
            raise DataError(f"{where}.工号 应为字符串")
        values = {"touch_rate": row.get("触碰率"), "penetration_rate": row.get("渗透率"), "phone_code": row.get("电话码")}
        if all(value is None for value in values.values()):
            blank_rows += 1
            continue
        employee_sum = sums.setdefault(employee_id, {key: Decimal(0) for key in values})
        employee_count = counts.setdefault(employee_id, {key: 0 for key in values})
        for key, value in values.items():
            if value is None:
                continue
            number = Decimal(str(value))
            if not number.is_finite():
                raise DataError(f"{where}.{key} 数值非法：{value!r}")
            employee_sum[key] += number
            if number > 0:
                employee_count[key] += 1

    result = {}
    for employee_id, employee_sum in sums.items():
        metrics = {}
        for key, total in employee_sum.items():
            if counts[employee_id][key] == 0:
                raise DataError(f"{label} 员工 {employee_id} 的 {key} 没有有效非空行")
            metrics[key] = total / counts[employee_id][key]
        result[employee_id] = metrics
    return result, blank_rows


def reconcile_dimensions(computed_bins: dict, computed_daily: dict, reference: dict, label: str) -> None:
    expected_bins = {row["bin_name"]: row for row in reference["bins"]}
    if set(expected_bins) != set(computed_bins):
        raise DataError(
            f"{label} 金额分箱集合对账失败：归一化 {sorted(computed_bins)}，SQL {sorted(expected_bins)}"
        )
    for name, row in computed_bins.items():
        ref = expected_bins[name]
        where = f"{label} 分箱 {name}"
        check_count(row["case_count"], ref["case_count"], f"{where} 案件数")
        check_count(row["recovered_cases"], ref["recovered_cases"], f"{where} 回收案件数")
        check_amount(row["opening_amount"], ref["opening_amount"], f"{where} 期初金额")
        check_amount(row["recovery_amount"], ref["recovery_amount"], f"{where} 回收金额")
        check_rate(
            recovery_rate(row["recovery_amount"], row["opening_amount"], where),
            ref["recovery_amount"] / ref["opening_amount"] if ref["opening_amount"] else None,
            f"{where} 回收率",
        )

    expected_daily = {row["day"]: row for row in reference["daily"]}
    if set(expected_daily) != set(computed_daily):
        raise DataError(f"{label} 每日集合对账失败")
    for day, row in computed_daily.items():
        ref = expected_daily[day]
        where = f"{label} {day}"
        check_count(row["case_count"], ref["case_count"], f"{where} 案件数")
        check_count(row["recovered_cases"], ref["recovered_cases"], f"{where} 回收案件数")
        check_amount(row["opening_amount"], ref["opening_amount"], f"{where} 期初金额")
        check_amount(row["recovery_amount"], ref["recovery_amount"], f"{where} 回收金额")


def reconcile_employee_process(computed: dict, reference: list[dict], label: str) -> None:
    expected = {row["employee_id"]: row for row in reference}
    if set(expected) != set(computed):
        raise DataError(
            f"{label} 员工过程集合对账失败：归一化 {sorted(computed)}，SQL {sorted(expected)}"
        )
    for employee_id, metrics in computed.items():
        ref = expected[employee_id]
        for key in ("touch_rate", "penetration_rate", "phone_code"):
            check_rate(metrics[key], ref[key], f"{label} 员工 {employee_id} {key}")


def pp(value: Decimal) -> float:
    return float((value * 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def pearson(xs: list[float], ys: list[float]) -> float:
    """皮尔逊相关系数，用于检验过程指标与回收率是否存在线性关系。"""
    if len(xs) != len(ys) or len(xs) < 2:
        raise DataError("相关系数计算需要等长且不少于 2 个样本")
    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys) / len(ys)
    numerator = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    denominator = (
        sum((x - mean_x) ** 2 for x in xs) * sum((y - mean_y) ** 2 for y in ys)
    ) ** 0.5
    if denominator == 0:
        raise DataError("相关系数分母为 0，过程指标没有波动")
    return numerator / denominator


def correlation_out(rows: list[dict], key: str) -> float:
    xs = [row["recovery_rate"] for row in rows]
    ys = [row[key] for row in rows]
    return float(Decimal(str(pearson(xs, ys))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def wan(value: Decimal) -> float:
    return float((value / 10000).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def pct(value: Decimal) -> float:
    return float(value.quantize(RATE_SCALE, rounding=ROUND_HALF_UP))


def group_rate(bucket: dict, where: str) -> Decimal:
    return recovery_rate(bucket["recovery_amount"], bucket["opening_amount"], where)


def build_decomposition(employees: dict, previous_employees: dict, total_opening: Decimal) -> dict:
    """员工贡献分解：本期期初 ×（本期回收率 − 上月同期回收率）/ 本期总期初。"""
    contributions = {}
    for employee_id, row in employees.items():
        if employee_id not in previous_employees:
            raise DataError(f"员工 {employee_id} 在上月同期缺失，无法计算同人环比贡献")
        previous = previous_employees[employee_id]
        current_rate = recovery_rate(row["recovery_amount"], row["opening_amount"], employee_id)
        previous_rate = recovery_rate(previous["recovery_amount"], previous["opening_amount"], employee_id)
        contributions[employee_id] = row["opening_amount"] * (current_rate - previous_rate) / total_opening
    return contributions


def build_bin_decomposition(current_bins: dict, previous_bins: dict, total_current: Decimal, total_previous: Decimal) -> dict:
    """结构-效率分解：ΔR = Σ(w_c−w_p)r_p + Σw_c(r_c−r_p)。"""
    rows = {}
    structure = Decimal(0)
    efficiency = Decimal(0)
    for name in ("小金额", "中金额", "大金额"):
        if name not in current_bins or name not in previous_bins:
            raise DataError(f"金额分箱 {name} 在本期或上月同期缺失")
        current = current_bins[name]
        previous = previous_bins[name]
        current_weight = current["opening_amount"] / total_current
        previous_weight = previous["opening_amount"] / total_previous
        current_rate = recovery_rate(current["recovery_amount"], current["opening_amount"], name)
        previous_rate = recovery_rate(previous["recovery_amount"], previous["opening_amount"], name)
        structure_effect = (current_weight - previous_weight) * previous_rate
        efficiency_effect = current_weight * (current_rate - previous_rate)
        structure += structure_effect
        efficiency += efficiency_effect
        rows[name] = {
            "current_weight": pct(current_weight),
            "previous_weight": pct(previous_weight),
            "current_rate": pct(current_rate),
            "previous_rate": pct(previous_rate),
            "structure_pp": pp(structure_effect),
            "efficiency_pp": pp(efficiency_effect),
        }
    return {
        "structure_pp": pp(structure),
        "efficiency_pp": pp(efficiency),
        "total_pp": pp(structure + efficiency),
        "bins": rows,
    }


def build_daily(daily: dict) -> list[dict]:
    rows = []
    for day_text in sorted(daily):
        row = daily[day_text]
        day = date.fromisoformat(day_text)
        rate = recovery_rate(row["recovery_amount"], row["opening_amount"], day_text)
        rows.append(
            {
                "date": day_text,
                "weekday": WEEKDAY_NAMES[day.weekday()],
                "is_weekend": day.weekday() >= 5,
                "opening_amount": to_number(row["opening_amount"]),
                "recovery_amount": to_number(row["recovery_amount"]),
                "case_count": row["case_count"],
                "recovered_cases": row["recovered_cases"],
                "recovery_rate": pct(rate),
            }
        )
    return rows


def build_weekend_stats(rows: list[dict]) -> dict:
    buckets = {"weekday": [], "weekend": []}
    for row in rows:
        if row["opening_amount"] <= 0:
            continue
        buckets["weekend" if row["is_weekend"] else "weekday"].append(row)
    for key, items in buckets.items():
        if not items:
            raise DataError(f"周期内没有{key}数据，无法计算周末系数")
    stats = {}
    for key, items in buckets.items():
        opening = sum((Decimal(str(item["opening_amount"])) for item in items), Decimal(0))
        recovery = sum((Decimal(str(item["recovery_amount"])) for item in items), Decimal(0))
        avg_daily_rate = sum((Decimal(str(item["recovery_rate"])) for item in items), Decimal(0)) / len(items)
        avg_daily_recovery = recovery / len(items)
        stats[key] = {
            "days": len(items),
            "weighted_rate": pct(recovery / opening),
            "avg_daily_rate": pct(avg_daily_rate),
            "avg_daily_recovery": to_number(avg_daily_recovery.quantize(Decimal("1"), rounding=ROUND_HALF_UP)),
        }
    ratio = Decimal(str(stats["weekend"]["avg_daily_rate"])) / Decimal(str(stats["weekday"]["avg_daily_rate"]))
    stats["weekend_to_weekday"] = float(ratio.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    return stats


def month_end(day: date) -> date:
    if day.month == 12:
        return date(day.year, 12, 31)
    return date(day.year, day.month + 1, 1) - timedelta(days=1)


def build_target_plan(start: date, end: date, opening: Decimal, recovered: Decimal, daily_rows: list[dict]) -> dict:
    target_amount = opening * TARGET_RATE
    gap = target_amount - recovered
    plan_start = end + timedelta(days=1)
    plan_end = month_end(end)
    # 月末收官或已达成目标时没有追赶窗口，返回不带逐日计划的收官数据
    if gap <= 0 or plan_start > plan_end:
        recent = daily_rows[-5:]
        recent_avg = (
            sum((Decimal(str(item["recovery_amount"])) for item in recent), Decimal(0)) / len(recent)
            if recent
            else Decimal(0)
        )
        return {
            "target_rate": float(TARGET_RATE),
            "target_amount": to_number(target_amount.quantize(Decimal("1"), rounding=ROUND_HALF_UP)),
            "recovered_amount": to_number(recovered),
            "gap_amount": to_number(max(gap, Decimal(0))),
            "opening_amount": to_number(opening),
            "plan_start": end.isoformat(),
            "plan_end": end.isoformat(),
            "day_count": 0,
            "weekend_weight": float(WEEKEND_WEIGHT),
            "recent_daily_average": to_number(recent_avg.quantize(Decimal("1"), rounding=ROUND_HALF_UP)),
            "multiple_min": 0.0,
            "multiple_max": 0.0,
            "rows": [],
            "closed": end == plan_end,
            "achieved": gap <= 0,
        }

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
        "closed": False,
        "achieved": False,
    }


def build_employee_table(
    employees: dict,
    previous_employees: dict,
    employee_process: dict,
    employee_bins: dict,
    team_process: dict,
    team_total: dict,
) -> tuple[list[dict], list[dict], list[dict], dict]:
    """生成员工明细、前 3、后 3 与全团队合计行。"""
    rows = []
    for employee_id, row in employees.items():
        if employee_id not in previous_employees:
            raise DataError(f"员工 {employee_id} 在上月同期缺失，无法计算环比")
        if employee_id not in employee_process:
            raise DataError(f"员工 {employee_id} 缺少过程指标")
        previous = previous_employees[employee_id]
        current_rate = recovery_rate(row["recovery_amount"], row["opening_amount"], employee_id)
        previous_rate = recovery_rate(previous["recovery_amount"], previous["opening_amount"], employee_id)
        process = employee_process[employee_id]
        bins = {}
        for name in ("小金额", "中金额", "大金额"):
            bucket = employee_bins.get(employee_id, {}).get(name)
            if bucket is None:
                bins[BIN_LABELS[name]] = {"case_count": 0, "opening_amount": 0, "recovery_amount": 0, "recovery_rate": None}
                continue
            bins[BIN_LABELS[name]] = {
                "case_count": bucket["case_count"],
                "opening_amount": to_number(bucket["opening_amount"]),
                "recovery_amount": to_number(bucket["recovery_amount"]),
                "recovery_rate": pct(recovery_rate(bucket["recovery_amount"], bucket["opening_amount"], employee_id)),
            }
        rows.append(
            {
                "employee_id": employee_id,
                "opening_amount": to_number(row["opening_amount"]),
                "recovery_amount": to_number(row["recovery_amount"]),
                "case_count": row["case_count"],
                "recovered_cases": row["recovered_cases"],
                "recovery_rate": pct(current_rate),
                "previous_recovery_rate": pct(previous_rate),
                "wow_pp": pp(current_rate - previous_rate),
                "touch_rate": pct(process["touch_rate"]),
                "penetration_rate": pct(process["penetration_rate"]),
                "phone_code": float(process["phone_code"].quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
                "bins": bins,
            }
        )

    candidates = [row for row in rows if row["case_count"] >= MIN_CASES_FOR_RANK]
    if len(candidates) < TOP_N * 2:
        raise DataError(f"案件数不少于 {MIN_CASES_FOR_RANK} 的员工不足 {TOP_N * 2} 人，无法取前 3 与后 3")
    ranked = sorted(candidates, key=lambda item: (-item["recovery_rate"], item["employee_id"]))
    top = ranked[:TOP_N]
    bottom = list(reversed(ranked[-TOP_N:]))

    team_rate = recovery_rate(team_total["recovery_amount"], team_total["opening_amount"], "全团队")
    team_previous_rate = Decimal(str(team_total["previous_recovery_rate"]))
    total_row = {
        "employee_id": "全团队",
        "opening_amount": to_number(team_total["opening_amount"]),
        "recovery_amount": to_number(team_total["recovery_amount"]),
        "case_count": team_total["case_count"],
        "recovered_cases": team_total["recovered_cases"],
        "recovery_rate": pct(team_rate),
        "previous_recovery_rate": pct(team_previous_rate),
        "wow_pp": pp(team_rate - team_previous_rate),
        "touch_rate": pct(team_process["触碰率"]),
        "penetration_rate": pct(team_process["渗透率"]),
        "phone_code": float(team_process["电话码"].quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
        "total": True,
    }
    return rows, top, bottom, total_row


def build_training(bottom: list[dict], bins_decomp: dict) -> dict:
    team_large_rate = bins_decomp["bins"]["大金额"]["current_rate"]
    people = []
    for row in bottom:
        large = row["bins"]["大"]
        large_share = large["opening_amount"] / row["opening_amount"] if row["opening_amount"] else 0
        people.append(
            {
                "employee_id": row["employee_id"],
                "recovery_rate": row["recovery_rate"],
                "wow_pp": row["wow_pp"],
                "opening_amount": row["opening_amount"],
                "large_rate": large["recovery_rate"],
                "large_share": float(Decimal(str(large_share)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)),
                "mid_rate": row["bins"]["中"]["recovery_rate"],
                "small_rate": row["bins"]["小"]["recovery_rate"],
                "touch_rate": row["touch_rate"],
                "penetration_rate": row["penetration_rate"],
                "phone_code": row["phone_code"],
            }
        )
    return {
        "team_large_rate": team_large_rate,
        "team_large_rate_change_pp": bins_decomp["bins"]["大金额"]["efficiency_pp"],
        "team_mid_rate": bins_decomp["bins"]["中金额"]["current_rate"],
        "team_small_rate": bins_decomp["bins"]["小金额"]["current_rate"],
        "people": people,
    }


def build_report(snapshot: dict, snapshot_path: Path) -> dict:
    if need(snapshot, "schema_version", "snapshot") != "1.0":
        raise DataError("快照版本不受支持")
    if need(snapshot, "kind", "snapshot") != "month_source_snapshot":
        raise DataError("快照类型不正确，月报需要 month_source_snapshot")
    verify_checksum(snapshot)

    period = need(snapshot, "period", "snapshot")
    start = date.fromisoformat(need(period, "start", "snapshot.period"))
    end = date.fromisoformat(need(period, "end", "snapshot.period"))
    prev_start = date.fromisoformat(need(period, "prev_start", "snapshot.period"))
    prev_end = date.fromisoformat(need(period, "prev_end", "snapshot.period"))
    if (end - start).days + 1 != (prev_end - prev_start).days + 1:
        raise DataError("本期与上月同期长度不一致")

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
    current_reference = need(reference, "current", "snapshot.sql_reference")
    previous_reference = need(reference, "previous", "snapshot.sql_reference")
    reconcile(
        {"totals": current_totals, "employees": current_employees, "process": current_process},
        current_reference,
        "本期",
    )
    reconcile(
        {"totals": prev_totals, "employees": prev_employees, "process": previous_process},
        previous_reference,
        "上月同期",
    )
    reconcile_dimensions(current_bins, current_daily, current_reference, "本期")
    reconcile_dimensions(previous_bins, previous_daily, previous_reference, "上月同期")
    reconcile_employee_process(employee_process, current_reference["employee_process"], "本期")

    current_rate = recovery_rate(current_totals["recovery_amount"], current_totals["opening_amount"], "本期回收率")
    previous_rate = recovery_rate(prev_totals["recovery_amount"], prev_totals["opening_amount"], "上月同期回收率")
    current_case_rate = Decimal(current_totals["recovered_cases"]) / Decimal(current_totals["case_count"])
    previous_case_rate = Decimal(prev_totals["recovered_cases"]) / Decimal(prev_totals["case_count"])

    contributions = build_decomposition(current_employees, prev_employees, current_totals["opening_amount"])
    bins_decomposition = build_bin_decomposition(
        current_bins, previous_bins, current_totals["opening_amount"], prev_totals["opening_amount"]
    )
    daily_rows = build_daily(current_daily)
    weekend_stats = build_weekend_stats(daily_rows)
    target_plan = build_target_plan(
        start, end, current_totals["opening_amount"], current_totals["recovery_amount"], daily_rows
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

    missing_previous = sorted(set(current_employees) - set(prev_employees))
    extra_previous = sorted(set(prev_employees) - set(current_employees))
    month_label = f"{start.year} 年 {start.month} 月"
    date_label = f"{start:%m.%d} - {end:%m.%d}"
    iso_month = f"{start.year}-{start.month:02d}"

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
        "kind": "month_report_data",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "source": {
            "snapshot": str(snapshot_path.resolve()),
            "snapshot_checksum": snapshot["checksum"],
            "database": need(need(snapshot, "source", "snapshot"), "database", "snapshot.source"),
        },
        "period": {
            "granularity": "month",
            "start": start.isoformat(),
            "end": end.isoformat(),
            "prev_start": prev_start.isoformat(),
            "prev_end": prev_end.isoformat(),
            "days": (end - start).days + 1,
            "month": iso_month,
        },
        "meta": {
            "title": "月报分析",
            "subtitle": "回收表现与过程指标",
            "week": month_label,
            "period": date_label,
            "kicker": "MONTHLY REPORT",
            "year_week": f"{start.year} / {start.month:02d}",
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
                "排名按本期金额回收率，仅展示前 3 名与后 3 名，参评要求案件数不少于 10；"
                "环比为回收率较上月同期（同长度）的百分点差；期初单位万元；"
                "触碰率/渗透率/电话码为期间均值，空值不计入对应指标分母。"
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
            "employees_missing_previous": missing_previous,
            "employees_extra_previous": extra_previous,
            "recovered_amount_mismatch": mismatch,
            "rank_candidates": len([row for row in employees if row["case_count"] >= MIN_CASES_FOR_RANK]),
        },
        "verification": {
            "snapshot_checksum": "pass",
            "sql_reference_period": "pass",
            "sql_reference_employees": "pass",
            "sql_reference_process": "pass",
            "sql_reference_employee_process": "pass",
            "sql_reference_bins": "pass",
            "sql_reference_daily": "pass",
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="月报归一化：快照生成分析数据 JSON")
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
    out_path = args.out or (OUT_ROOT / f"month_report_{start}_{end}.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    quality = report["quality"]
    print(f"产物：{out_path}")
    print("校验：快照校验和一致；期间、员工、过程、员工过程、金额分箱、每日聚合均与 SQL 参考值一致")
    print(
        f"数据质量：业务 {quality['business_rows']} 行，过程 {quality['process_rows']} 行"
        f"（全空 {quality['process_blank_rows']} 行），员工 {quality['employees']} 人，"
        f"上月同期缺失 {len(quality['employees_missing_previous'])} 人，"
        f"出催金额异常 {quality['recovered_amount_mismatch']} 件"
    )
    print(
        f"核心结论：回收率 {report['kpis'][2]['value']:.2%}，环比 {report['analysis']['total_pp']:+.2f}pp；"
        f"缺口 {report['target']['gap_amount'] / 10000:.2f} 万元"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
