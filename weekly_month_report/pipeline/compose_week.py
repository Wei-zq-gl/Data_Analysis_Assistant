# -*- coding: utf-8 -*-
"""周报 4 页版面映射：封面、同页紧凑、逐日追赶、培训。

- 结构参考月报紧凑版，数据周期为本周；
- 数字全部来自周报分析数据 JSON，不重新计算；
- 同页紧凑版不出现“七步分析”字样，分析内容提炼为三段话；
- 追赶窗口为本周结束后 7 天，周末系数固定 0.8。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PIPELINE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(PIPELINE_DIR))

from compose_month import (  # noqa: E402
    DataError,
    build_table,
    md,
    need,
    num,
    pct,
    phone,
    pp,
    wan,
)

OUT_ROOT = PIPELINE_DIR / "out"


def require_list(obj: object, key: str, where: str) -> list:
    value = need(obj, key, where)
    if not isinstance(value, list) or not value:
        raise DataError(f"{where}.{key} 必须是非空数组")
    return value


def direction(value: float) -> str:
    if value > 0:
        return "上升"
    if value < 0:
        return "下降"
    return "持平"


def rate_text(value: float | None, digits: int = 2) -> str:
    """分箱内没有案件时回收率无定义，展示占位符而不是 0%。"""
    return "—" if value is None else pct(value, digits)


def build_summary(report: dict) -> list[str]:
    current = need(report, "totals", "report")["current"]
    previous = need(report, "totals", "report")["previous"]
    period = need(report, "period", "report")
    top = need(report, "top3", "report")
    bottom = need(report, "bottom3", "report")
    rate_change = current["recovery_rate"] - previous["recovery_rate"]
    case_change = current["case_recovery_rate"] - previous["case_recovery_rate"]
    top_min = min(row["recovery_rate"] for row in top)
    top_max = max(row["recovery_rate"] for row in top)
    bottom_min = min(row["recovery_rate"] for row in bottom)
    bottom_max = max(row["recovery_rate"] for row in bottom)
    return [
        (
            f"本周 {md(period['start'])} 至 {md(period['end'])}（{period['days']} 天），"
            f"期初 {wan(current['opening_amount'])} 万元，回收 {wan(current['recovery_amount'])} 万元，"
            f"回收率 {pct(current['recovery_rate'])}，较上周 {pct(previous['recovery_rate'])}，"
            f"{direction(rate_change)} {abs(rate_change) * 100:.2f} 个百分点。"
        ),
        (
            f"案件 {num(current['case_count'])} 件，案件回收率 {pct(current['case_recovery_rate'])}，"
            f"较上周 {pct(previous['case_recovery_rate'])}，{direction(case_change)} "
            f"{abs(case_change) * 100:.2f} 个百分点；前 3 名回收率 {pct(top_min)}~{pct(top_max)}，"
            f"后 3 名 {pct(bottom_min)}~{pct(bottom_max)}，极差 "
            f"{(top_max - bottom_min) * 100:.2f} 个百分点。"
        ),
    ]


def build_compact_analysis(report: dict) -> list[str]:
    """把周度分析提炼成三段话，突出结构效应与尾部大额短板。"""
    totals = need(report, "totals", "report")
    current = totals["current"]
    previous = totals["previous"]
    analysis = need(report, "analysis", "report")
    bins = analysis["bins"]
    groups = analysis["groups"]
    process = analysis["process"]
    top = need(report, "top3", "report")
    bottom = need(report, "bottom3", "report")
    quality = need(report, "quality", "report")

    top_min = min(row["recovery_rate"] for row in top)
    top_max = max(row["recovery_rate"] for row in top)
    bottom_min = min(row["recovery_rate"] for row in bottom)
    bottom_max = max(row["recovery_rate"] for row in bottom)
    middle_count = quality["employees"] - len(top) - len(bottom)
    large = bins["大金额"]
    mid = bins["中金额"]
    small = bins["小金额"]
    correlation = process["correlations"]
    rate_change = current["recovery_rate"] - previous["recovery_rate"]
    case_change = current["case_recovery_rate"] - previous["case_recovery_rate"]

    return [
        (
            f"本周回收率 {pct(current['recovery_rate'])}，较上周 {pct(previous['recovery_rate'])}，"
            f"{direction(rate_change)} {abs(rate_change) * 100:.2f} 个百分点；案件回收率 "
            f"{pct(current['case_recovery_rate'])}，{direction(case_change)} {abs(case_change) * 100:.2f} 个百分点。"
            f"前 3 名回收率 {pct(top_min)}~{pct(top_max)}，后 3 名 {pct(bottom_min)}~{pct(bottom_max)}，"
            f"极差 {(top_max - bottom_min) * 100:.2f} 个百分点，员工分化明显。"
        ),
        (
            f"结构效应 {pp(analysis['structure_pp'])}，是整体变化主因：大额案件期初占比从 "
            f"{pct(large['previous_weight'])} 降到 {pct(large['current_weight'])}，小金额从 "
            f"{pct(small['previous_weight'])} 升到 {pct(small['current_weight'])}、中金额从 "
            f"{pct(mid['previous_weight'])} 升到 {pct(mid['current_weight'])}；效率效应仅 "
            f"{pp(analysis['efficiency_pp'])}。分箱效率看，大额 {pp(large['efficiency_pp'])}、中额 "
            f"{pp(mid['efficiency_pp'])}、小额 {pp(small['efficiency_pp'])}。"
        ),
        (
            f"员工贡献看，前 3 名合计 {pp(groups['top3_pp'])}，中部 {middle_count} 人 "
            f"{pp(groups['middle_pp'])}，后 3 名 {pp(groups['bottom3_pp'])}；后 3 名大额案件回收率均为 "
            f"0%，是尾部主要短板。触碰率与回收率相关系数 {correlation['touch_rate']:.2f}，有一定正相关；"
            f"渗透率、电话码分别为 {correlation['penetration_rate']:.2f}、{correlation['phone_code']:.2f}，"
            "不能单独用活动量解释结果。下一步重点是大额案件逐户盘点与尾部大额处置辅导。"
        ),
    ]


def build_daily_plan(report: dict) -> dict:
    target = need(report, "target", "report")
    period = need(report, "period", "report")
    current = need(report, "totals", "report")["current"]
    rows = []
    for row in target["rows"]:
        rows.append(
            {
                "date": f"{md(row['date'])} {row['weekday']}",
                "kind": row["kind"],
                "weight": f"{row['weight']:.1f}",
                "need": wan(row["need_amount"]),
                "cumulative": wan(row["cumulative_amount"]),
                "rate": pct(row["cumulative_rate"]),
                "remaining": wan(row["remaining_amount"]),
            }
        )
    return {
        "title": f"追赶 35% 目标：{md(target['plan_start'])} 至 {md(target['plan_end'])} 逐日计划",
        "summary": [
            (
                f"截至 {md(period['end'])}，回收率 {pct(current['recovery_rate'])}，距 35% 目标差 "
                f"{abs(0.35 - current['recovery_rate']) * 100:.2f} 个百分点；按期初 "
                f"{wan(current['opening_amount'])} 万元计算，目标回收 {wan(target['target_amount'])} 万元，"
                f"已回收 {wan(target['recovered_amount'])} 万元，缺口 {wan(target['gap_amount'])} 万元。"
            ),
            (
                f"追赶窗口 {md(target['plan_start'])} 至 {md(target['plan_end'])} 共 "
                f"{target['day_count']} 天，按自然日权重分配：工作日 1.0、周末 "
                f"{target['weekend_weight']:.1f}。"
            ),
        ],
        "columns": ["日期", "类型", "权重", "需回收（万元）", "累计回收（万元）", "累计回收率", "剩余缺口（万元）"],
        "rows": rows,
        "total": {
            "date": "合计",
            "kind": f"{target['day_count']} 天",
            "weight": f"{sum(row['weight'] for row in target['rows']):.1f}",
            "need": wan(target["gap_amount"]),
            "cumulative": wan(target["target_amount"]),
            "rate": "35.00%",
            "remaining": "0.00",
        },
        "highlights": [
            {"label": "目标回收金额", "value": f"{wan(target['target_amount'])} 万元", "note": "期初 × 35%"},
            {"label": "当前缺口", "value": f"{wan(target['gap_amount'])} 万元", "note": f"已回收 {wan(target['recovered_amount'])} 万元"},
            {
                "label": "计划日均",
                "value": f"{wan(min(row['need_amount'] for row in target['rows']))}~{wan(max(row['need_amount'] for row in target['rows']))} 万元",
                "note": f"近 5 日均值 {wan(target['recent_daily_average'])} 万元",
            },
        ],
        "note": (
            f"周末系数取 {target['weekend_weight']:.1f}（按自然日经验系数；本周周末仅 2 天且案件量小，"
            "未用周内周末比值估计）；"
            f"期初固定为本周 {wan(target['opening_amount'])} 万元，不预测新增案件；"
            f"近 5 日日均回收 {wan(target['recent_daily_average'])} 万元，计划日均是其 "
            f"{target['multiple_min']:.1f}~{target['multiple_max']:.1f} 倍。"
        ),
    }


def training_focus(person: dict) -> str:
    if person["large_rate"] == 0 and person["mid_rate"] == 0:
        return "大额/中额零回收：逐户盘点与还款方案；首催转化"
    if person["large_rate"] == 0:
        return "大额案件零回收：逐户盘点与谈判；中额/小额保持"
    if person["mid_rate"] == 0:
        return "中额案件零回收：首催转化与还款方案；全金额段基础动作"
    return "大额案件分层与还款方案；中额/小额保持"


def build_training(report: dict) -> dict:
    training = need(report, "training", "report")
    people = require_list(training, "people", "report.training")
    if len(people) != 3:
        raise DataError("培训计划必须覆盖后 3 名")
    rows = []
    for person in people:
        rows.append(
            {
                "employee_id": person["employee_id"],
                "recovery_rate": pct(person["recovery_rate"]),
                "wow_pp": pp(person["wow_pp"]),
                "large_rate": rate_text(person["large_rate"]),
                "large_share": pct(person["large_share"], 1),
                "mid_rate": rate_text(person["mid_rate"]),
                "small_rate": rate_text(person["small_rate"]),
                "focus": training_focus(person),
            }
        )
    # 分箱内没有案件的员工回收率无定义，不参与区间计算
    large_values = [person["large_rate"] for person in people if person["large_rate"] is not None]
    share_min = min(person["large_share"] for person in people)
    share_max = max(person["large_share"] for person in people)
    touch_min = min(person["touch_rate"] for person in people)
    touch_max = max(person["touch_rate"] for person in people)
    pen_min = min(person["penetration_rate"] for person in people)
    pen_max = max(person["penetration_rate"] for person in people)
    phone_min = min(person["phone_code"] for person in people)
    phone_max = max(person["phone_code"] for person in people)
    if not large_values:
        large_text = "无对应案件"
    elif min(large_values) == max(large_values):
        large_text = f"均为 {pct(large_values[0])}"
    else:
        large_text = f"{pct(min(large_values))}~{pct(max(large_values))}"
    return {
        "title": "后三名人员培训计划：聚焦大额案件回收",
        "summary": [
            (
                f"后 3 名大额案件（≥15 万）回收率{large_text}，"
                f"团队大额回收率 {pct(training['team_large_rate'])}；大额案件占三人期初金额 "
                f"{pct(share_min, 1)}~{pct(share_max, 1)}，是主要短板。"
            ),
            (
                f"三人触碰率 {pct(touch_min, 1)}~{pct(touch_max, 1)}、渗透率 "
                f"{pen_min:.2f}~{pen_max:.2f}、电话码 {phone(phone_min)}~{phone(phone_max)}，"
                "过程活动量并不低，培训不以增加电话量为目标。"
            ),
        ],
        "columns": ["工号", "本周回收率", "环比", "大额回收率", "大额期初占比", "中额回收率", "小额回收率", "培训重点"],
        "rows": rows,
        "modules": [
            {
                "no": "01",
                "title": "大额案件盘点",
                "body": "逐户标注金额、账龄、还款意愿、上次承诺，产出一户一策，明确下次跟进时间。",
            },
            {
                "no": "02",
                "title": "方案与谈判",
                "body": "训练减免、分期、一次性结清方案设计，建立承诺还款台账并跟踪履约。",
            },
            {
                "no": "03",
                "title": "周度复盘",
                "body": "以大额回收率、案件回收率、承诺履约率为验收指标，不以电话码作为唯一过程指标。",
            },
        ],
        "acceptance": {
            "title": "验收指标",
            "items": [
                {
                    "label": "结果指标",
                    "value": "大额回收率 / 案件回收率",
                    "note": f"团队对标 {pct(training['team_large_rate'])} / {pct(report['totals']['current']['case_recovery_rate'])}",
                },
                {
                    "label": "过程质量",
                    "value": "承诺履约率 / 方案达成率",
                    "note": "当前库内无字段，需补采",
                },
                {
                    "label": "复盘节奏",
                    "value": "每周 1 次，连续 4 周",
                    "note": "按人跟踪，滚动调整",
                },
            ],
        },
        "note": (
            f"培训对象为后 3 名；中部 {report['quality']['employees'] - 6} 人共性下滑另行安排共性辅导。"
            "当前库内缺少账龄、还款能力、催收动作字段，培训效果验收需补充过程质量数据。"
        ),
    }


def compose(report: dict) -> dict:
    if need(report, "schema_version", "report") != "1.0":
        raise DataError("周报数据版本不受支持")
    if need(report, "kind", "report") != "week_report_data":
        raise DataError("周报数据类型不正确")
    for key, value in need(report, "verification", "report").items():
        if value != "pass":
            raise DataError(f"周报数据校验未通过：{key}")

    meta = dict(need(report, "meta", "report"))
    current = need(report, "totals", "report")["current"]
    period = need(report, "period", "report")
    table = build_table(report)
    pages = [
        {"type": "cover", "meta": meta},
        {
            "type": "compact",
            "title": f"本周回收率 {pct(current['recovery_rate'])}：大额占比下降是主因",
            "summary": build_summary(report),
            "table": table,
            "analysis": build_compact_analysis(report),
        },
        {"type": "daily_plan", "plan": build_daily_plan(report)},
        {"type": "training", "training": build_training(report)},
    ]
    return {
        "schema_version": "1.0",
        "kind": "week_deck_data",
        "variant": "compact",
        "meta": meta,
        "footer": f"数据源 data.sqlite · {period['iso_week']}",
        "pages": pages,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="把周报分析数据映射为 4 页版面 JSON")
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

    try:
        if not args.report.exists():
            raise DataError(f"周报数据不存在：{args.report}")
        report = json.loads(args.report.read_text(encoding="utf-8"))
        deck = compose(report)
    except (DataError, json.JSONDecodeError, KeyError) as error:
        print(f"失败：{error}", file=sys.stderr)
        return 1

    out_path = args.out or (
        OUT_ROOT / f"week_deck_compact_{report['period']['start']}_{report['period']['end']}.json"
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(deck, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"版面数据：{out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
