# -*- coding: utf-8 -*-
"""阶段 3 数据接入：把归一化后的周报数据 JSON 映射为渲染器使用的版面 JSON。

- 只做展示格式转换（金额万元、比率百分数、环比带符号），不改变任何数值；
- 概览页只写事实性陈述，不推断原因，不做计划；
- 分析页与计划页需要人工或 Agent 提供文案，本脚本不生成。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

OUT_ROOT = Path(__file__).resolve().parent / "out"


class DataError(RuntimeError):
    """周报数据不满足映射契约。"""


def need(mapping: object, key: str, where: str):
    if not isinstance(mapping, dict):
        raise DataError(f"{where} 应为对象")
    if key not in mapping:
        raise DataError(f"{where} 缺少字段 {key}")
    value = mapping[key]
    if value is None or (isinstance(value, str) and not value.strip()):
        raise DataError(f"{where}.{key} 为空")
    return value


def amount_wan(value: float) -> str:
    return f"{value / 10000:,.2f}"


def amount_cell(value: float) -> str:
    return f"{value / 10000:,.2f}"


def count_cell(value: int) -> str:
    return f"{value:,}"


def rate_cell(value: float) -> str:
    return f"{value * 100:.2f}%"


def change_cell(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value * 100:+.2f}%"


def kpi_delta(kpi: dict) -> str:
    change = kpi.get("change")
    if change is None:
        return "—"
    if kpi["change_type"] == "pp":
        return f"{change:+.2f}pt"
    return f"{change * 100:+.2f}%"


def kpi_value(kpi: dict) -> str:
    unit = kpi["unit"]
    if unit == "元":
        return f"{amount_wan(kpi['value'])} 万"
    if unit == "ratio":
        return rate_cell(kpi["value"])
    return count_cell(kpi["value"])


def direction(change: float) -> str:
    if change > 0:
        return "上升"
    if change < 0:
        return "下降"
    return "持平"


def build_overview(report: dict) -> dict:
    kpis = {item["key"]: item for item in report["kpis"]}
    for key in ("recovery_amount", "recovery_rate", "case_count", "touch_rate"):
        if key not in kpis:
            raise DataError(f"kpis 缺少指标 {key}")

    amount = kpis["recovery_amount"]
    rate = kpis["recovery_rate"]
    cases = kpis["case_count"]
    touch = kpis["touch_rate"]
    case_diff = cases["value"] - cases["previous"]
    case_word = "增加" if case_diff > 0 else ("减少" if case_diff < 0 else "持平")

    conclusion = (
        f"本周回收金额 {amount_wan(amount['value'])} 万元，环比"
        f"{direction(amount['change'] or 0)}{abs((amount['change'] or 0) * 100):.2f}%；"
        f"金额回收率 {rate_cell(rate['value'])}，较上周{direction(rate['change'] or 0)}"
        f"{abs(rate['change'] or 0):.2f} 个百分点；"
        f"案件数 {count_cell(cases['value'])} 件，较上周{case_word} {abs(case_diff)} 件；"
        f"平均触碰率 {rate_cell(touch['value'])}，较上周{direction(touch['change'] or 0)}"
        f"{abs(touch['change'] or 0):.2f} 个百分点。"
    )

    rows = report["table"]["rows"]
    if not rows:
        raise DataError("table.rows 为空，无法生成概览")
    top = rows[0]
    above = sum(1 for row in rows if row["recovery_rate"] > rate["value"])
    quality = report["quality"]
    blank = quality["process_blank_rows"]
    process_rows = quality["process_rows"]
    valid = process_rows - blank
    blank_ratio = blank / process_rows if process_rows else 0

    highlights = [
        f"回收金额最高：{top['employee_id']}，{amount_wan(top['recovery_amount'])} 万元，"
        f"回收率 {rate_cell(top['recovery_rate'])}",
        f"{above} 名员工回收率高于整体 {rate_cell(rate['value'])}",
        f"过程数据有效 {valid} 行，全空 {blank} 行（{blank_ratio * 100:.2f}%）",
    ]
    return {
        "title": f"本周回收 {amount_wan(amount['value'])} 万元，回收率 {rate_cell(rate['value'])}",
        "conclusion": conclusion,
        "highlights": highlights,
        "note": "口径：回收率 = 回收金额 / 期初金额；过程指标按文档口径取周均值；空值行不计入。",
    }


def build_table(report: dict) -> dict:
    source = need(report, "table", "report")
    columns = need(source, "columns", "report.table")
    rows = need(source, "rows", "report.table")
    total = need(source, "total", "report.table")
    if not rows:
        raise DataError("report.table.rows 为空")

    labels = {
        "employee_id": "工号",
        "opening_amount": "期初金额（万元）",
        "case_count": "案件数",
        "recovery_amount": "回收金额（万元）",
        "recovery_rate": "回收率",
        "wow": "环比",
    }
    out_columns = []
    for column in columns:
        key = need(column, "key", "report.table.columns[]")
        if key not in labels:
            raise DataError(f"未支持的表格列：{key}")
        out_columns.append(
            {"label": labels[key], "key": key, "align": column.get("align", "right")}
        )

    def format_row(row: dict) -> dict:
        return {
            "employee_id": row["employee_id"],
            "opening_amount": amount_cell(row["opening_amount"]),
            "case_count": count_cell(row["case_count"]),
            "recovery_amount": amount_cell(row["recovery_amount"]),
            "recovery_rate": rate_cell(row["recovery_rate"]),
            "wow": change_cell(row["wow"]),
            **({"total": True} if row.get("total") else {}),
        }

    return {
        "title": need(source, "title", "report.table"),
        "columns": out_columns,
        "rows": [format_row(row) for row in rows] + [format_row(total)],
        "note": need(source, "note", "report.table"),
    }


def compose(report: dict) -> dict:
    if need(report, "schema_version", "report") != "1.0":
        raise DataError("周报数据版本不受支持")
    if need(report, "kind", "report") != "weekly_report_data":
        raise DataError("周报数据类型不正确")
    verification = need(report, "verification", "report")
    for key, value in verification.items():
        if value != "pass":
            raise DataError(f"周报数据校验未通过：{key}")

    meta = dict(need(report, "meta", "report"))
    period = need(report, "period", "report")
    kpis = []
    for index, kpi in enumerate(need(report, "kpis", "report")):
        where = f"report.kpis[{index}]"
        need(kpi, "label", where)
        kpis.append(
            {
                "label": kpi["label"],
                "value": kpi_value(kpi),
                "delta": kpi_delta(kpi),
                "note": "环比上周",
            }
        )

    return {
        "meta": meta,
        "kpis": kpis,
        "overview": build_overview(report),
        "table": build_table(report),
        "footer": f"数据源 data.sqlite · {period['iso_week']}",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="把周报数据 JSON 映射为版面 JSON")
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

    try:
        if not args.report.exists():
            raise DataError(f"周报数据不存在：{args.report}")
        report = json.loads(args.report.read_text(encoding="utf-8"))
        deck_data = compose(report)
    except (DataError, json.JSONDecodeError) as error:
        print(f"失败：{error}", file=sys.stderr)
        return 1

    start = report["period"]["start"]
    end = report["period"]["end"]
    out_path = args.out or (OUT_ROOT / f"deck_week_{start}_{end}.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(deck_data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"版面数据：{out_path}")
    print(f"概览标题：{deck_data['overview']['title']}")
    print(f"表格行数：{len(deck_data['table']['rows'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
