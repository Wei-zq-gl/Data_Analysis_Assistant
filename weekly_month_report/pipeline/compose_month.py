# -*- coding: utf-8 -*-
"""月报版面映射：把分析数据 JSON 映射为渲染器使用的两套版面 JSON。

- 同页紧凑版：表格 + 整体情况 + 七步分析压在一页；
- 分页版：表格页、七步分析页（两张）、逐日计划页、培训页分开；
- 只做展示格式转换与文案组织，所有数字均取自分析数据 JSON，不重新计算；
- 不访问数据库，不推断报告之外的原因。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, timedelta
from pathlib import Path

OUT_ROOT = Path(__file__).resolve().parent / "out"


class DataError(RuntimeError):
    """分析数据不满足映射契约。"""


def need(mapping: object, key: str, where: str):
    if not isinstance(mapping, dict):
        raise DataError(f"{where} 应为对象")
    if key not in mapping:
        raise DataError(f"{where} 缺少字段 {key}")
    value = mapping[key]
    if value is None or (isinstance(value, str) and not value.strip()):
        raise DataError(f"{where}.{key} 为空")
    return value


def wan(value: float) -> str:
    return f"{value / 10000:,.2f}"


def pct(value: float, digits: int = 2) -> str:
    return f"{value * 100:.{digits}f}%"


def pp(value: float, digits: int = 2) -> str:
    return f"{value:+.{digits}f}pt"


def num(value: int | float) -> str:
    return f"{int(round(value)):,}"


def phone(value: float) -> str:
    return f"{value:.0f}"


def md(value: str) -> str:
    """2026-09-01 -> 09-01。"""
    return value[5:]


def next_month_label(value: str) -> str:
    """2026-09-30 -> 2026 年 10 月。"""
    day = date.fromisoformat(value)
    nxt = (day.replace(day=1) + timedelta(days=32)).replace(day=1)
    return f"{nxt.year} 年 {nxt.month} 月"


def direction(value: float) -> str:
    if value > 0:
        return "上升"
    if value < 0:
        return "下降"
    return "持平"


def format_table_row(row: dict) -> dict:
    return {
        "employee_id": row["employee_id"],
        "opening_amount": wan(row["opening_amount"]),
        "recovery_rate": pct(row["recovery_rate"]),
        "wow_pp": pp(row["wow_pp"]),
        "case_count": num(row["case_count"]),
        "touch_rate": pct(row["touch_rate"], 1),
        "penetration_rate": pct(row["penetration_rate"], 1),
        "phone_code": phone(row["phone_code"]),
        **({"total": True} if row.get("total") else {}),
    }


def build_table(report: dict) -> dict:
    source = need(report, "table", "report")
    columns = need(source, "columns", "report.table")
    rows = need(source, "rows", "report.table")
    total = need(source, "total", "report.table")
    if len(columns) != 8:
        raise DataError("月报表格必须是 8 列")
    for index, column in enumerate(columns):
        need(column, "label", f"report.table.columns[{index}]")
        need(column, "key", f"report.table.columns[{index}]")
        if column.get("align") != "center":
            raise DataError(f"report.table.columns[{index}] 必须为居中列")

    return {
        "title": need(source, "title", "report.table"),
        "columns": columns,
        "rows": [format_table_row(row) for row in rows] + [format_table_row(total)],
        "note": need(source, "note", "report.table"),
    }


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
            f"本期 {md(period['start'])} 至 {md(period['end'])}（{period['days']} 天），"
            f"期初 {wan(current['opening_amount'])} 万元，回收 {wan(current['recovery_amount'])} 万元，"
            f"回收率 {pct(current['recovery_rate'])}，较上月同期 {pct(previous['recovery_rate'])}，"
            f"{direction(rate_change)} {abs(rate_change) * 100:.2f} 个百分点。"
        ),
        (
            f"案件 {num(current['case_count'])} 件，案件回收率 {pct(current['case_recovery_rate'])}，"
            f"较上月同期 {pct(previous['case_recovery_rate'])}，{direction(case_change)} "
            f"{abs(case_change) * 100:.2f} 个百分点；前 3 名回收率 {pct(top_min)}~{pct(top_max)}，"
            f"后 3 名 {pct(bottom_min)}~{pct(bottom_max)}，极差 "
            f"{(top_max - bottom_min) * 100:.2f} 个百分点。"
        ),
    ]


def build_compact_analysis(report: dict) -> list[str]:
    """把七步分析提炼成三段话，用于同页紧凑版，不出现步骤标题。"""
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
    top_large_min = min(row["bins"]["大"]["recovery_rate"] for row in top)
    top_large_max = max(row["bins"]["大"]["recovery_rate"] for row in top)
    bottom_large_min = min(row["bins"]["大"]["recovery_rate"] for row in bottom)
    bottom_large_max = max(row["bins"]["大"]["recovery_rate"] for row in bottom)
    middle_count = quality["employees"] - len(top) - len(bottom)
    large = bins["大金额"]
    correlation = process["correlations"]
    rate_change = current["recovery_rate"] - previous["recovery_rate"]
    case_change = current["case_recovery_rate"] - previous["case_recovery_rate"]

    return [
        (
            f"本期回收率 {pct(current['recovery_rate'])}，较上月同期 {pct(previous['recovery_rate'])}，"
            f"下降 {abs(rate_change) * 100:.2f} 个百分点；案件回收率 {pct(current['case_recovery_rate'])}，"
            f"下降 {abs(case_change) * 100:.2f} 个百分点。前 3 名回收率 {pct(top_min)}~{pct(top_max)}，"
            f"后 3 名 {pct(bottom_min)}~{pct(bottom_max)}，极差 {(top_max - bottom_min) * 100:.2f} 个百分点，"
            "员工分化在扩大。"
        ),
        (
            f"好在头部：前 3 名大额案件回收率 {pct(top_large_min)}~{pct(top_large_max)}，高于团队 "
            f"{pct(large['current_rate'])}，把整体抬高 {abs(groups['top3_pp']):.2f} 个百分点。"
            f"差在大额与中部：大额案件回收率从 {pct(large['previous_rate'])} 降到 {pct(large['current_rate'])}，"
            f"效率效应 {pp(large['efficiency_pp'])}，占整体降幅 "
            f"{abs(large['efficiency_pp'] / analysis['total_pp']) * 100:.0f}%；中部 {middle_count} 人合计 "
            f"{pp(groups['middle_pp'])}，后 3 名大额仅 {pct(bottom_large_min)}~{pct(bottom_large_max)}，"
            f"合计 {pp(groups['bottom3_pp'])}。"
        ),
        (
            f"结构效应仅 {pp(analysis['structure_pp'])}，下滑不是案件金额结构变化；触碰率、渗透率、电话码"
            f"与回收率的相关系数分别为 {correlation['touch_rate']:.2f}、{correlation['penetration_rate']:.2f}、"
            f"{correlation['phone_code']:.2f}，过程活动量不解释结果。下一步重点是大额案件逐户盘点与分层辅导，"
            "后 3 名按大额案件处置质量制定个人改进计划。"
        ),
    ]


def build_highlights(report: dict) -> list[dict]:
    analysis = need(report, "analysis", "report")
    top = need(report, "top3", "report")
    bottom = need(report, "bottom3", "report")
    large = analysis["bins"]["大金额"]
    return [
        {
            "label": "前 3 名回收率",
            "value": f"{pct(min(row['recovery_rate'] for row in top))}~{pct(max(row['recovery_rate'] for row in top))}",
            "note": "全部较上月同期提升",
        },
        {
            "label": "后 3 名回收率",
            "value": f"{pct(min(row['recovery_rate'] for row in bottom))}~{pct(max(row['recovery_rate'] for row in bottom))}",
            "note": "全部较上月同期下降",
        },
        {
            "label": "大额案件回收率",
            "value": pct(large["current_rate"]),
            "note": f"较上月同期 {(large['current_rate'] - large['previous_rate']) * 100:+.2f} 个百分点",
        },
    ]


def recent_and_earlier(report: dict) -> dict:
    daily = need(report, "daily", "report")
    if len(daily) <= 5:
        raise DataError("每日数据不足 6 天，无法区分近期与前期")
    recent = daily[-5:]
    earlier = daily[:-5]
    recent_cases = sum(row["case_count"] for row in recent)
    recent_opening = sum(row["opening_amount"] for row in recent)
    recent_recovery = sum(row["recovery_amount"] for row in recent)
    earlier_recovery = sum(row["recovery_amount"] for row in earlier)
    opening = need(report, "totals", "report")["current"]["opening_amount"]
    return {
        "recent_start": recent[0]["date"],
        "recent_end": recent[-1]["date"],
        "recent_cases": recent_cases,
        "recent_average": recent_recovery / len(recent),
        "earlier_average": earlier_recovery / len(earlier),
        "recent_share": recent_opening / opening,
        "recent_min_rate": min(row["recovery_rate"] for row in recent),
        "recent_max_rate": max(row["recovery_rate"] for row in recent),
    }


def build_steps(report: dict) -> list[dict]:
    period = need(report, "period", "report")
    totals = need(report, "totals", "report")
    current = totals["current"]
    previous = totals["previous"]
    analysis = need(report, "analysis", "report")
    bins = analysis["bins"]
    groups = analysis["groups"]
    process = analysis["process"]
    target = need(report, "target", "report")
    quality = need(report, "quality", "report")
    top = need(report, "top3", "report")
    bottom = need(report, "bottom3", "report")
    recent = recent_and_earlier(report)

    top_min = min(row["recovery_rate"] for row in top)
    top_max = max(row["recovery_rate"] for row in top)
    bottom_min = min(row["recovery_rate"] for row in bottom)
    bottom_max = max(row["recovery_rate"] for row in bottom)
    top_large_min = min(row["bins"]["大"]["recovery_rate"] for row in top)
    top_large_max = max(row["bins"]["大"]["recovery_rate"] for row in top)
    bottom_large_min = min(row["bins"]["大"]["recovery_rate"] for row in bottom)
    bottom_large_max = max(row["bins"]["大"]["recovery_rate"] for row in bottom)
    middle_count = quality["employees"] - len(top) - len(bottom)
    rate_change = current["recovery_rate"] - previous["recovery_rate"]
    case_change = current["case_recovery_rate"] - previous["case_recovery_rate"]
    large = bins["大金额"]
    mid = bins["中金额"]
    small = bins["小金额"]
    correlation = process["correlations"]
    top_range = process["top3_ranges"]
    bottom_range = process["bottom3_ranges"]
    ids = "、".join(row["employee_id"] for row in bottom)

    weekday_rows = [row for row in target["rows"] if row["kind"] == "工作日"]
    weekend_rows = [row for row in target["rows"] if row["kind"] == "周末"]
    has_plan = bool(weekday_rows and weekend_rows)
    weekday_need = weekday_rows[0]["need_amount"] if weekday_rows else 0
    weekend_need = weekend_rows[0]["need_amount"] if weekend_rows else 0
    next_label = next_month_label(period["end"])
    step7_body = (
        f"35% 目标回收率对应回收金额 {wan(target['target_amount'])} 万元，截至 "
        f"{md(period['end'])} 已回收 {wan(target['recovered_amount'])} 万元，"
        f"缺口 {wan(target['gap_amount'])} 万元。"
    )
    if has_plan:
        step7_bullets = [
            (
                f"按自然日 {md(target['plan_start'])}~{md(target['plan_end'])} 共 "
                f"{target['day_count']} 天安排追赶：{len(weekday_rows)} 个工作日每天 "
                f"{wan(weekday_need)} 万元，{len(weekend_rows)} 个周末日每天 "
                f"{wan(weekend_need)} 万元（周末系数 {target['weekend_weight']:.1f}）。"
            ),
            (
                f"缺口是 {md(recent['recent_start'])}~{md(recent['recent_end'])} 日均回收 "
                f"{wan(recent['recent_average'])} 万元的 {target['multiple_min']:.1f}~"
                f"{target['multiple_max']:.1f} 倍，仅靠现有节奏 {target['day_count']} 天完成不现实；"
                f"建议把 35% 作为全月复盘目标，同时提前部署{next_label}大额案件专项。"
            ),
            "大额案件专项：对 ≥15 万未回收案件逐户盘点，明确责任人、还款方案和下次跟进时间，按周复盘回收率。",
            (
                f"人员分层：中部 {middle_count} 人做共性辅导，后 3 名（{ids}）做个人改进计划，"
                "重点是大额案件处置质量，而不是提高电话量。"
            ),
            "补齐过程质量指标：大额案件跟进覆盖率、承诺还款履约率、方案达成率；这些字段当前库内没有，需要后续补采。",
        ]
        step7_short = (
            f"缺口 {wan(target['gap_amount'])} 万元，{md(target['plan_start'])}~{md(target['plan_end'])} "
            f"日均需 {wan(weekend_need)}~{wan(weekday_need)} 万元，是近 5 日均值 "
            f"{target['multiple_min']:.1f}~{target['multiple_max']:.1f} 倍；先做大额专项与分层培训。"
        )
    else:
        close_line = (
            "本期为完整自然月，已到月末，无剩余追赶窗口。"
            if target["closed"]
            else "本期已达成 35% 目标，不需要追赶计划。"
        )
        if target["achieved"]:
            gap_text = "已达成 35% 目标"
            gap_line = "本期已达成 35% 目标，后续保持现有节奏并复盘有效做法。"
        else:
            gap_text = f"缺口 {wan(target['gap_amount'])} 万元"
            gap_line = f"{gap_text}，建议纳入{next_label}重点计划。"
        step7_bullets = [
            close_line,
            gap_line,
            "大额案件专项：对 ≥15 万未回收案件逐户盘点，明确责任人、还款方案和下次跟进时间，按周复盘回收率。",
            (
                f"人员分层：中部 {middle_count} 人做共性辅导，后 3 名（{ids}）做个人改进计划，"
                "重点是大额案件处置质量，而不是提高电话量。"
            ),
            "补齐过程质量指标：大额案件跟进覆盖率、承诺还款履约率、方案达成率；这些字段当前库内没有，需要后续补采。",
        ]
        step7_short = (
            f"全月收官，回收率 {pct(current['recovery_rate'])}，{gap_text}；"
            "下月重点是大额专项与分层辅导。"
        )

    return [
        {
            "no": "01",
            "heading": "看数据",
            "body": (
                f"本期 {md(period['start'])} 至 {md(period['end'])}，共 {period['days']} 天；"
                f"业绩表 {num(current['case_count'])} 件案件，期初 {wan(current['opening_amount'])} 万元，"
                f"回收 {wan(current['recovery_amount'])} 万元，金额回收率 {pct(current['recovery_rate'])}；"
                f"回收案件 {num(current['recovered_cases'])} 件，案件回收率 {pct(current['case_recovery_rate'])}。"
                f"过程表 {num(quality['process_rows'])} 行，其中 {num(quality['process_blank_rows'])} 行三项过程指标全空。"
            ),
            "bullets": [
                (
                    f"环比采用上月同期 {md(period['prev_start'])} 至 {md(period['prev_end'])}"
                    f"（同为 {period['days']} 天）：回收率 {pct(previous['recovery_rate'])}，"
                    f"本期{direction(rate_change)} {abs(rate_change) * 100:.2f} 个百分点。"
                ),
                f"员工 {num(quality['employees'])} 人，本期与上月同期员工集合一致，可直接做同人对比。",
                "金额口径为出催金额，仅已回收案件计价；过程指标为期间均值，空值行不计入分母。",
            ],
            "short": (
                f"{period['days']} 天、{num(current['case_count'])} 件案件，期初 "
                f"{wan(current['opening_amount'])} 万元，回收率 {pct(current['recovery_rate'])}，"
                f"环比 {pp(rate_change * 100)}。"
            ),
        },
        {
            "no": "02",
            "heading": "找异常和差异",
            "body": (
                f"最显著的差异在员工之间：前 3 名回收率 {pct(top_min)}~{pct(top_max)}，"
                f"后 3 名 {pct(bottom_min)}~{pct(bottom_max)}，极差 "
                f"{(top_max - bottom_min) * 100:.2f} 个百分点；前 3 名全部较上月同期提升，"
                "后 3 名全部下降，分化在扩大。"
            ),
            "bullets": [
                (
                    f"金额分箱看，大额（≥15 万）案件贡献 {pct(large['current_weight'])} 的期初金额，"
                    f"回收率 {pct(large['current_rate'])}，较上月同期下降 "
                    f"{abs(large['current_rate'] - large['previous_rate']) * 100:.2f} 个百分点；"
                    f"中额下降 {abs(mid['current_rate'] - mid['previous_rate']) * 100:.2f} 个百分点，"
                    f"小额下降 {abs(small['current_rate'] - small['previous_rate']) * 100:.2f} 个百分点。"
                ),
                (
                    f"时间上看，{md(recent['recent_start'])}~{md(recent['recent_end'])} 案件量 "
                    f"{num(recent['recent_cases'])} 件，日均回收 {wan(recent['recent_average'])} 万元，"
                    f"低于前期 {wan(recent['earlier_average'])} 万元；这 5 天期初仅占全期 "
                    f"{pct(recent['recent_share'])}。"
                ),
                (
                    f"分箱对比看，前 3 名大额回收率 {pct(top_large_min)}~{pct(top_large_max)}，"
                    f"后 3 名仅 {pct(bottom_large_min)}~{pct(bottom_large_max)}，团队 {pct(large['current_rate'])}；"
                    "好与差的差距主要集中在大额案件。"
                ),
                (
                    f"过程指标看，后 3 名触碰率 {pct(bottom_range['touch_rate'][0], 1)}~"
                    f"{pct(bottom_range['touch_rate'][1], 1)}、渗透率 "
                    f"{bottom_range['penetration_rate'][0]:.2f}~{bottom_range['penetration_rate'][1]:.2f}、"
                    f"电话码 {phone(bottom_range['phone_code'][0])}~{phone(bottom_range['phone_code'][1])}，"
                    f"与前 3 名（{pct(top_range['touch_rate'][0], 1)}~{pct(top_range['touch_rate'][1], 1)}、"
                    f"{top_range['penetration_rate'][0]:.2f}~{top_range['penetration_rate'][1]:.2f}、"
                    f"{phone(top_range['phone_code'][0])}~{phone(top_range['phone_code'][1])}）没有系统性差距。"
                ),
            ],
            "short": (
                f"前 3 名大额 {pct(top_large_min)}~{pct(top_large_max)}，后 3 名 "
                f"{pct(bottom_large_min)}~{pct(bottom_large_max)}，差距集中在大额；"
                f"大额整体 {(large['current_rate'] - large['previous_rate']) * 100:+.2f}pt。"
            ),
        },
        {
            "no": "03",
            "heading": "提假设",
            "body": "围绕上述差异提出五个可检验假设，逐一用数据验证，不先入为主归因。",
            "bullets": [
                "H1：回收率下降主要来自单位金额回收效率下降，而不是案件金额结构变化。",
                "H2：大额案件回收效率下降是整体下滑的主要来源。",
                "H3：员工分化加剧，头部提升抵消部分降幅，中部大范围下滑是最大拖累，尾部 3 人绝对水平最低。",
                "H4：触碰率、渗透率、电话码等活动量指标与回收率没有稳定正相关，不能把下滑简单归因于活动量不足。",
                "H5：月末案件量骤降会放大日回收率波动，但对全期金额影响有限。",
            ],
            "short": "下滑来自效率而非结构；大额案件是主因；员工分化加剧；过程活动量与结果弱相关；月末量小影响有限。",
        },
        {
            "no": "04",
            "heading": "拆指标",
            "body": "把回收率拆到可计算、可复核的维度，所有口径与库内 nl2sql 指标定义一致。",
            "bullets": [
                "金额回收率 = 回收金额 / 期初金额；案件回收率 = 回收案件数 / 案件数。",
                "金额分箱沿用库内口径：小金额 < 5 万，中金额 5~15 万，大金额 ≥ 15 万。",
                "员工贡献（pp）= 本期期初_i ×（本期回收率_i − 上月同期回收率_i）/ 本期总期初。",
                "结构-效率分解：ΔR = Σ(w_本期 − w_上期) × r_上期 + Σ w_本期 × (r_本期 − r_上期)，第一项为结构效应，第二项为效率效应。",
                "过程指标为期间均值：分子累加，分母为该指标大于 0 的行数。",
            ],
            "short": "回收率=回收/期初；金额分箱小<5万、中5-15万、大≥15万；员工贡献=期初×(本期率-上期率)/总期初。",
        },
        {
            "no": "05",
            "heading": "选模型验证",
            "body": "用结构-效率分解、员工贡献分解和 Pearson 相关三类方法交叉验证假设，结果如下。",
            "bullets": [
                (
                    f"H1 成立：结构效应 {pp(analysis['structure_pp'])}，效率效应 "
                    f"{pp(analysis['efficiency_pp'])}，下滑几乎全部来自效率。"
                ),
                (
                    f"H2 成立：大额案件效率效应 {pp(large['efficiency_pp'])}，占整体降幅 "
                    f"{abs(large['efficiency_pp'] / analysis['total_pp']) * 100:.0f}%；中额 "
                    f"{pp(mid['efficiency_pp'])}、小额 {pp(small['efficiency_pp'])}。"
                ),
                (
                    f"H3 成立：前 3 名贡献 {pp(groups['top3_pp'])}，中部 {middle_count} 人贡献 "
                    f"{pp(groups['middle_pp'])}，后 3 名贡献 {pp(groups['bottom3_pp'])}。"
                ),
                (
                    f"H4 成立：回收率与触碰率、渗透率、电话码的相关系数分别为 "
                    f"{correlation['touch_rate']:.2f}、{correlation['penetration_rate']:.2f}、"
                    f"{correlation['phone_code']:.2f}，均无正相关。"
                ),
                (
                    f"H5 成立：{md(recent['recent_start'])}~{md(recent['recent_end'])} 期初占全期 "
                    f"{pct(recent['recent_share'])}，日均回收 {wan(recent['recent_average'])} 万元，"
                    "影响集中在日度波动。"
                ),
            ],
            "short": (
                f"结构 {pp(analysis['structure_pp'])}、效率 {pp(analysis['efficiency_pp'])}；"
                f"大额效率 {pp(large['efficiency_pp'])}；相关系数 "
                f"{correlation['touch_rate']:.2f}/{correlation['penetration_rate']:.2f}/"
                f"{correlation['phone_code']:.2f}。"
            ),
        },
        {
            "no": "06",
            "heading": "解释结论",
            "body": (
                f"本期回收率 {pct(current['recovery_rate'])}，较上月同期下降 "
                f"{abs(rate_change) * 100:.2f} 个百分点，核心不是案件结构变差，"
                "而是大额案件回收效率下降叠加中部员工普遍下滑。"
            ),
            "bullets": [
                (
                    f"结构效应仅 {pp(analysis['structure_pp'])}，说明案件金额分布变化解释不了下滑；"
                    f"大额案件占比 {pct(large['current_weight'])}，但大额回收率从 "
                    f"{pct(large['previous_rate'])} 降到 {pct(large['current_rate'])}，把整体拉低 "
                    f"{abs(large['efficiency_pp']):.2f} 个百分点。"
                ),
                (
                    f"前 3 名的大额回收率 {pct(top_large_min)}~{pct(top_large_max)}，高于团队 "
                    f"{pct(large['current_rate'])}，说明头部好在高金额案件的处置效率；后 3 名仅 "
                    f"{pct(bottom_large_min)}~{pct(bottom_large_max)}，短板同样集中在大额。"
                ),
                (
                    f"员工层面，前 3 名把整体抬高 {abs(groups['top3_pp']):.2f} 个百分点，但中部 "
                    f"{middle_count} 人合计拉低 {abs(groups['middle_pp']):.2f} 个百分点；后 3 名绝对水平最低"
                    f"（{pct(bottom_min)}~{pct(bottom_max)}），合计拉低 {abs(groups['bottom3_pp']):.2f} 个百分点。"
                ),
                "过程活动量不能解释结果差异：后 3 名触碰率、渗透率、电话码并不低于前 3 名，相关系数也不支持“活动量越多回收率越高”。",
                (
                    f"月末 {md(recent['recent_start'])}~{md(recent['recent_end'])} 案件量骤降，"
                    f"日回收率在 {pct(recent['recent_min_rate'])}~{pct(recent['recent_max_rate'])} 间波动，"
                    f"但这 5 天期初只占 {pct(recent['recent_share'])}，不改变全期结论。"
                ),
                "不确定之处：缺少案件级账龄、客户还款能力、催收动作记录，无法进一步验证大额案件下滑的具体原因；本报告结论停留在数据证据层。",
            ],
            "short": (
                f"结构没变差，大额效率下降叠加中部 {middle_count} 人 {pp(groups['middle_pp'])}；"
                f"头部 {pp(groups['top3_pp'])} 部分抵消；过程量不解释结果。"
            ),
        },
        {
            "no": "07",
            "heading": "写建议报告",
            "body": step7_body,
            "bullets": step7_bullets,
            "short": step7_short,
        },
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
            f"周末系数取 {target['weekend_weight']:.1f}（实测 9 月周末与工作日日均回收率之比 "
            f"{report['analysis']['weekend']['weekend_to_weekday']:.2f}）；"
            f"期初固定为本期 {wan(target['opening_amount'])} 万元，不预测新增案件；"
            f"近 5 日日均回收 {wan(target['recent_daily_average'])} 万元，计划日均是其 "
            f"{target['multiple_min']:.1f}~{target['multiple_max']:.1f} 倍。"
        ),
    }


def build_closing_page(report: dict) -> dict:
    """整月收官页：没有追赶窗口时替代逐日计划页，保持 4 页结构。"""
    period = need(report, "period", "report")
    totals = need(report, "totals", "report")
    current = totals["current"]
    previous = totals["previous"]
    target = need(report, "target", "report")
    analysis = need(report, "analysis", "report")
    bins = analysis["bins"]
    groups = analysis["groups"]
    large = bins["大金额"]
    middle_count = need(report, "quality", "report")["employees"] - len(
        need(report, "top3", "report")
    ) - len(need(report, "bottom3", "report"))
    next_label = next_month_label(period["end"])
    if target["achieved"]:
        gap_text = "已达成 35% 目标"
        gap_line = "本期已达成 35% 目标，后续保持现有节奏并复盘有效做法。"
    else:
        gap_text = f"缺口 {wan(target['gap_amount'])} 万元"
        gap_line = f"{gap_text}，建议纳入{next_label}重点计划。"
    close_line = (
        "本期为完整自然月，已到月末，无剩余追赶窗口。"
        if target["closed"]
        else "本期已达成 35% 目标，不需要追赶计划。"
    )
    return {
        "type": "analysis",
        "kicker": "月度收官",
        "title": f"月度收官：回收率 {pct(current['recovery_rate'])}，{gap_text}",
        "steps": [
            {
                "no": "01",
                "heading": "本期结果",
                "body": (
                    f"{md(period['start'])} 至 {md(period['end'])} 共 {period['days']} 天，"
                    f"期初 {wan(current['opening_amount'])} 万元，回收 {wan(current['recovery_amount'])} 万元，"
                    f"回收率 {pct(current['recovery_rate'])}，较上月同期 "
                    f"{pp((current['recovery_rate'] - previous['recovery_rate']) * 100)}。"
                ),
                "bullets": [
                    f"案件 {num(current['case_count'])} 件，案件回收率 {pct(current['case_recovery_rate'])}。",
                    f"目标回收 {wan(target['target_amount'])} 万元，已回收 {wan(target['recovered_amount'])} 万元，{gap_line}",
                ],
            },
            {
                "no": "02",
                "heading": "核心结论",
                "body": "结构-效率分解与员工贡献显示，本期结果主要由大额案件效率与员工分层决定。",
                "bullets": [
                    f"结构效应 {pp(analysis['structure_pp'])}、效率效应 {pp(analysis['efficiency_pp'])}。",
                    f"大额案件效率效应 {pp(large['efficiency_pp'])}；中部 {middle_count} 人合计 {pp(groups['middle_pp'])}。",
                ],
            },
            {
                "no": "03",
                "heading": "下月动作",
                "body": f"{close_line}建议把本期缺口与问题带入 {next_label} 的计划。",
                "bullets": [
                    "大额案件专项：对 ≥15 万未回收案件逐户盘点，明确责任人、还款方案和下次跟进时间。",
                    f"人员分层：中部 {middle_count} 人做共性辅导，后 3 名做个人改进计划，重点是大额案件处置质量。",
                    "补齐过程质量指标：大额案件跟进覆盖率、承诺还款履约率、方案达成率。",
                ],
            },
        ],
    }


def training_focus(person: dict) -> str:
    if person["mid_rate"] == 0:
        return "中额案件零回收：首催转化与还款方案；全金额段基础动作"
    if person["wow_pp"] <= -15:
        return "大额案件跟进与谈判；中额/小额保持"
    return "大额案件分层与还款方案；中额/小额保持"


def build_training(report: dict) -> dict:
    training = need(report, "training", "report")
    people = need(training, "people", "report.training")
    if len(people) != 3:
        raise DataError("培训计划必须覆盖后 3 名")
    rows = []
    for person in people:
        rows.append(
            {
                "employee_id": person["employee_id"],
                "recovery_rate": pct(person["recovery_rate"]),
                "wow_pp": pp(person["wow_pp"]),
                "large_rate": pct(person["large_rate"]),
                "large_share": pct(person["large_share"], 1),
                "mid_rate": pct(person["mid_rate"]),
                "small_rate": pct(person["small_rate"]),
                "focus": training_focus(person),
            }
        )
    large_min = min(person["large_rate"] for person in people)
    large_max = max(person["large_rate"] for person in people)
    share_min = min(person["large_share"] for person in people)
    share_max = max(person["large_share"] for person in people)
    touch_min = min(person["touch_rate"] for person in people)
    touch_max = max(person["touch_rate"] for person in people)
    pen_min = min(person["penetration_rate"] for person in people)
    pen_max = max(person["penetration_rate"] for person in people)
    phone_min = min(person["phone_code"] for person in people)
    phone_max = max(person["phone_code"] for person in people)
    return {
        "title": "后三名人员培训计划：聚焦大额案件回收",
        "summary": [
            (
                f"后 3 名大额案件（≥15 万）回收率 {pct(large_min)}~{pct(large_max)}，"
                f"团队大额回收率 {pct(training['team_large_rate'])}；大额案件占三人期初金额 "
                f"{pct(share_min, 1)}~{pct(share_max, 1)}，是主要短板。"
            ),
            (
                f"三人触碰率 {pct(touch_min, 1)}~{pct(touch_max, 1)}、渗透率 "
                f"{pen_min:.2f}~{pen_max:.2f}、电话码 {phone(phone_min)}~{phone(phone_max)}，"
                "过程活动量并不低，培训不以增加电话量为目标。"
            ),
        ],
        "columns": ["工号", "本期回收率", "环比", "大额回收率", "大额期初占比", "中额回收率", "小额回收率", "培训重点"],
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


def compose(report: dict, variant: str) -> dict:
    if need(report, "schema_version", "report") != "1.0":
        raise DataError("月报数据版本不受支持")
    if need(report, "kind", "report") != "month_report_data":
        raise DataError("月报数据类型不正确")
    verification = need(report, "verification", "report")
    for key, value in verification.items():
        if value != "pass":
            raise DataError(f"月报数据校验未通过：{key}")

    meta = dict(need(report, "meta", "report"))
    period = need(report, "period", "report")
    table = build_table(report)
    summary = build_summary(report)
    highlights = build_highlights(report)
    steps = build_steps(report)
    daily_plan = build_daily_plan(report) if need(report, "target", "report")["day_count"] else None
    training = build_training(report)
    footer = f"数据源 data.sqlite · {period['month']}"

    pages = [{"type": "cover", "meta": meta}]
    if variant == "compact":
        pages.append(
            {
                "type": "compact",
                "title": f"本期回收率 {pct(report['totals']['current']['recovery_rate'])}：好在大额，差也在大额",
                "summary": summary,
                "table": table,
                "analysis": build_compact_analysis(report),
            }
        )
    elif variant == "paginated":
        pages.append(
            {
                "type": "table",
                "kicker": "月度业绩",
                "title": table["title"],
                "summary": summary,
                "table": table,
                "highlights": highlights,
            }
        )
        pages.append(
            {
                "type": "analysis",
                "title": "七步分析（1/2）：看数据、找差异、提假设、拆指标",
                "steps": steps[:4],
            }
        )
        pages.append(
            {
                "type": "analysis",
                "title": "七步分析（2/2）：验证假设、解释结论、写建议报告",
                "steps": steps[4:],
            }
        )
    else:
        raise DataError(f"未知版面变体：{variant}")

    if daily_plan is not None:
        pages.append({"type": "daily_plan", "plan": daily_plan})
    else:
        pages.append(build_closing_page(report))
    pages.append({"type": "training", "training": training})
    return {
        "schema_version": "1.0",
        "kind": "month_deck_data",
        "variant": variant,
        "meta": meta,
        "footer": footer,
        "pages": pages,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="把月报分析数据映射为两套版面 JSON")
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, default=OUT_ROOT)
    args = parser.parse_args(argv)

    try:
        if not args.report.exists():
            raise DataError(f"月报数据不存在：{args.report}")
        report = json.loads(args.report.read_text(encoding="utf-8"))
        start = report["period"]["start"]
        end = report["period"]["end"]
        paths = []
        for variant in ("compact", "paginated"):
            deck = compose(report, variant)
            path = args.out_dir / f"month_deck_{variant}_{start}_{end}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(deck, ensure_ascii=False, indent=2), encoding="utf-8")
            paths.append(path)
    except (DataError, json.JSONDecodeError, KeyError) as error:
        print(f"失败：{error}", file=sys.stderr)
        return 1

    for path in paths:
        print(f"版面数据：{path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
