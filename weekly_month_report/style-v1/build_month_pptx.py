# -*- coding: utf-8 -*-
"""月报 PPTX 渲染器：从同一份 deck JSON 生成原生文本框和原生表格。

- 页面尺寸按 1920x1080 设计稿等比映射为 20 x 11.25 英寸（16:9），1 像素 = 9525 EMU；
- 颜色、字体、页面结构复用 A 主题与 HTML 版面 JSON，不重新计算业务数字；
- 支持封面、同页紧凑、分页表格、七步分析、逐日计划、培训六类页面；
- 不依赖 HTML 转 PPTX，所有文字和表格均为 PowerPoint 原生对象，方便后续编辑。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from lxml import etree
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Emu, Pt

ROOT = Path(__file__).resolve().parent
OUT_ROOT = ROOT / "out"

EMU_PER_PX = 9525
BODY_FONT = "Microsoft YaHei"
NUM_FONT = "Segoe UI"

BG = RGBColor(0xF2, 0xF5, 0xF9)
SURFACE = RGBColor(0xFF, 0xFF, 0xFF)
INK = RGBColor(0x16, 0x20, 0x2C)
MUTED = RGBColor(0x5C, 0x6C, 0x7E)
LINE = RGBColor(0xD7, 0xDF, 0xEA)
ACCENT = RGBColor(0x2B, 0x5F, 0xD9)
ACCENT_SOFT = RGBColor(0xE7, 0xEE, 0xFC)
DOWN = RGBColor(0xC0, 0x39, 0x2B)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)


class DataError(RuntimeError):
    """版面数据不满足 PPTX 渲染契约。"""


def require(obj: object, key: str, where: str):
    if not isinstance(obj, dict):
        raise DataError(f"{where} 应为对象")
    if key not in obj:
        raise DataError(f"{where} 缺少字段 {key}")
    value = obj[key]
    if value is None or (isinstance(value, str) and not value.strip()):
        raise DataError(f"{where}.{key} 为空")
    return value


def require_list(obj: object, key: str, where: str) -> list:
    value = require(obj, key, where)
    if not isinstance(value, list) or not value:
        raise DataError(f"{where}.{key} 必须是非空数组")
    return value


def px(value: float) -> Emu:
    return Emu(int(round(value * EMU_PER_PX)))


def fpt(value: float) -> Pt:
    """设计稿像素转磅值：20 英寸宽画布下 1px = 0.75pt。"""
    return Pt(value * 0.75)


def set_run_font(run, size_px: float, color: RGBColor, bold: bool = False, font: str = BODY_FONT) -> None:
    run.font.size = fpt(size_px)
    run.font.bold = bold
    run.font.name = font
    run.font.color.rgb = color
    rpr = run._r.get_or_add_rPr()
    for old in rpr.findall(qn("a:ea")):
        rpr.remove(old)
    ea = etree.SubElement(rpr, qn("a:ea"))
    ea.set("typeface", font)


def add_text(
    slide,
    x: float,
    y: float,
    w: float,
    h: float,
    text: str | list[str],
    size_px: float,
    color: RGBColor = INK,
    bold: bool = False,
    font: str = BODY_FONT,
    align=PP_ALIGN.LEFT,
    anchor=MSO_ANCHOR.TOP,
    line_spacing: float = 1.2,
    space_after_px: float = 0,
):
    box = slide.shapes.add_textbox(px(x), px(y), px(w), px(h))
    frame = box.text_frame
    frame.word_wrap = True
    frame.auto_size = MSO_AUTO_SIZE.NONE
    frame.vertical_anchor = anchor
    frame.margin_left = 0
    frame.margin_right = 0
    frame.margin_top = 0
    frame.margin_bottom = 0
    items = text if isinstance(text, list) else [text]
    for index, item in enumerate(items):
        paragraph = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
        paragraph.alignment = align
        paragraph.line_spacing = line_spacing
        paragraph.space_before = Pt(0)
        paragraph.space_after = fpt(space_after_px)
        run = paragraph.add_run()
        run.text = item
        set_run_font(run, size_px, color, bold, font)
    return box


def add_rect(
    slide,
    x: float,
    y: float,
    w: float,
    h: float,
    fill: RGBColor | None = None,
    line: RGBColor | None = None,
    line_px: float = 1,
    rounded: bool = False,
):
    shape_type = MSO_SHAPE.ROUNDED_RECTANGLE if rounded else MSO_SHAPE.RECTANGLE
    shape = slide.shapes.add_shape(shape_type, px(x), px(y), px(w), px(h))
    shape.shadow.inherit = False
    if fill is None:
        shape.fill.background()
    else:
        shape.fill.solid()
        shape.fill.fore_color.rgb = fill
    if line is None:
        shape.line.fill.background()
    else:
        shape.line.color.rgb = line
        shape.line.width = fpt(line_px)
    return shape


def set_slide_background(slide) -> None:
    background = slide.background
    background.fill.solid()
    background.fill.fore_color.rgb = BG


def clear_table_style(table) -> None:
    """使用无网格表样式，边框完全由单元格 XML 控制。"""
    tbl = table._tbl
    tbl_pr = tbl.tblPr
    tbl_pr.set("firstRow", "0")
    tbl_pr.set("bandRow", "0")
    for old in tbl_pr.findall(qn("a:tableStyleId")):
        tbl_pr.remove(old)
    style = etree.SubElement(tbl_pr, qn("a:tableStyleId"))
    style.text = "{2D5ABB26-0587-4C30-8999-92F81FD0307C}"


def set_cell_border(cell, sides: dict[str, tuple[RGBColor, float]]) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    for side in ("L", "R", "T", "B"):
        for old in tc_pr.findall(qn(f"a:ln{side}")):
            tc_pr.remove(old)
    for side in ("L", "R", "T", "B"):
        if side not in sides:
            continue
        color, width_px = sides[side]
        line = etree.SubElement(tc_pr, qn(f"a:ln{side}"))
        line.set("w", str(int(width_px * 0.75 * 12700)))
        line.set("cap", "flat")
        line.set("cmpd", "sng")
        line.set("algn", "ctr")
        fill = etree.SubElement(line, qn("a:solidFill"))
        srgb = etree.SubElement(fill, qn("a:srgbClr"))
        srgb.set("val", str(color))
        dash = etree.SubElement(line, qn("a:prstDash"))
        dash.set("val", "solid")


def write_cell(
    cell,
    text: str,
    size_px: float,
    color: RGBColor,
    bold: bool,
    font: str,
    align,
    fill: RGBColor | None,
    borders: dict[str, tuple[RGBColor, float]],
) -> None:
    set_cell_border(cell, borders)
    if fill is None:
        cell.fill.background()
    else:
        cell.fill.solid()
        cell.fill.fore_color.rgb = fill
    frame = cell.text_frame
    frame.clear()
    frame.word_wrap = True
    cell.vertical_anchor = MSO_ANCHOR.MIDDLE
    cell.margin_left = Emu(int(0.02 * 914400))
    cell.margin_right = Emu(int(0.02 * 914400))
    cell.margin_top = 0
    cell.margin_bottom = 0
    paragraph = frame.paragraphs[0]
    paragraph.alignment = align
    paragraph.line_spacing = 0.95
    paragraph.space_before = Pt(0)
    paragraph.space_after = Pt(0)
    run = paragraph.add_run()
    run.text = text
    set_run_font(run, size_px, color, bold, font)


def add_data_table(
    slide,
    x: float,
    y: float,
    widths: list[float],
    header: list[str],
    rows: list[list[str]],
    body_size_px: float,
    header_size_px: float,
    header_h: float,
    body_h: float,
    total_index: int | None = None,
    focus_index: int | None = None,
):
    height = header_h + body_h * len(rows)
    shape = slide.shapes.add_table(
        len(rows) + 1, len(header), px(x), px(y), px(sum(widths)), px(height)
    )
    table = shape.table
    clear_table_style(table)
    for index, width in enumerate(widths):
        table.columns[index].width = px(width)
    table.rows[0].height = px(header_h)
    for row_index in range(1, len(rows) + 1):
        table.rows[row_index].height = px(body_h)

    for column_index, label in enumerate(header):
        write_cell(
            table.cell(0, column_index),
            label,
            header_size_px,
            MUTED,
            True,
            BODY_FONT,
            PP_ALIGN.LEFT if column_index == focus_index else PP_ALIGN.CENTER,
            None,
            {"B": (INK, 2)},
        )

    for row_index, row in enumerate(rows, start=1):
        body_index = row_index - 1
        is_total = total_index is not None and body_index == total_index
        fill = ACCENT_SOFT if (body_index % 2 == 1 and not is_total) else None
        for column_index, text in enumerate(row):
            color = DOWN if str(text).startswith("-") else INK
            font = BODY_FONT if column_index == 0 or column_index == focus_index else NUM_FONT
            align = PP_ALIGN.LEFT if column_index == focus_index else PP_ALIGN.CENTER
            borders = {"T": (INK, 2)} if is_total else {"B": (LINE, 1)}
            write_cell(
                table.cell(row_index, column_index),
                str(text),
                body_size_px,
                color,
                is_total,
                font,
                align,
                fill,
                borders,
            )
    return shape


def add_footer(slide, footer: str, page_no: int, total: int) -> None:
    add_text(slide, 112, 1020, 900, 24, footer, 18, MUTED)
    add_text(
        slide,
        1200,
        1020,
        608,
        24,
        f"{page_no:02d} / {total:02d}",
        18,
        MUTED,
        align=PP_ALIGN.RIGHT,
        font=NUM_FONT,
    )


def add_kicker(slide, label: str, y: float = 88) -> None:
    add_text(slide, 112, y, 900, 24, label, 20, MUTED, bold=True)


def add_highlights(slide, items: list[dict], x: float, y: float, w: float, h: float) -> None:
    gap = 18
    card_w = (w - gap * 2) / 3
    for index, item in enumerate(items):
        left = x + index * (card_w + gap)
        add_rect(slide, left, y, card_w, h, fill=SURFACE, line=LINE, rounded=True)
        add_text(slide, left + 20, y + 14, card_w - 40, 22, item["label"], 15, MUTED)
        add_text(slide, left + 20, y + 38, card_w - 40, 34, item["value"], 25, INK, bold=True, font=NUM_FONT)
        add_text(slide, left + 20, y + 76, card_w - 40, 20, item["note"], 13, MUTED)


def add_modules(slide, modules: list[dict], x: float, y: float, w: float) -> None:
    gap = 22
    card_w = (w - gap * 2) / 3
    for index, module in enumerate(modules):
        left = x + index * (card_w + gap)
        add_rect(slide, left, y, card_w, 3, fill=ACCENT)
        add_text(slide, left, y + 12, card_w, 18, module["no"], 13, ACCENT, bold=True, font=NUM_FONT)
        add_text(slide, left, y + 34, card_w, 28, module["title"], 18, INK, bold=True)
        add_text(slide, left, y + 66, card_w, 56, module["body"], 17, MUTED, line_spacing=1.5)


def add_acceptance(slide, acceptance: dict, x: float, y: float, w: float, h: float) -> None:
    add_rect(slide, x, y, w, h, fill=ACCENT_SOFT, line=None, rounded=True)
    add_rect(slide, x, y, 6, h, fill=ACCENT)
    add_text(slide, x + 22, y + 14, w - 44, 24, acceptance["title"], 16, INK, bold=True)
    gap = 26
    item_w = (w - 44 - gap * 2) / 3
    for index, item in enumerate(acceptance["items"]):
        left = x + 22 + index * (item_w + gap)
        add_text(slide, left, y + 44, item_w, 20, item["label"], 14, MUTED)
        add_text(slide, left, y + 64, item_w, 24, item["value"], 18, INK, bold=True)
        add_text(slide, left, y + 92, item_w, 20, item["note"], 14, MUTED)


def build_cover(slide, page: dict, footer: str, page_no: int, total: int) -> None:
    meta = require(page, "meta", "cover")
    for key in ("title", "subtitle", "week", "period", "kicker", "year_week"):
        require(meta, key, "cover.meta")
    add_rect(slide, 0, 0, 260, 8, fill=ACCENT)
    add_text(slide, 112, 88, 900, 24, meta["kicker"], 20, MUTED, bold=True)
    add_text(slide, 1500, 88, 308, 24, meta["year_week"], 20, MUTED, align=PP_ALIGN.RIGHT, font=NUM_FONT)
    add_text(slide, 112, 190, 1500, 190, meta["title"], 137, INK, bold=True, line_spacing=1.0)
    add_text(slide, 112, 395, 1400, 60, meta["subtitle"], 36, MUTED)
    add_rect(slide, 112, 480, 200, 10, fill=ACCENT)
    add_text(slide, 112, 520, 1300, 40, f"{meta['week']} · {meta['period']}", 22, MUTED)
    issue = str(meta["year_week"]).split("/")[-1].strip()
    add_text(
        slide,
        1320,
        620,
        520,
        360,
        issue,
        300,
        ACCENT_SOFT,
        bold=True,
        font=NUM_FONT,
        align=PP_ALIGN.RIGHT,
        anchor=MSO_ANCHOR.BOTTOM,
        line_spacing=0.9,
    )
    add_footer(slide, footer, page_no, total)


COMPACT_WIDTHS = [246, 246, 212, 212, 178, 212, 212, 178]


def build_compact(slide, page: dict, footer: str, page_no: int, total: int) -> None:
    title = require(page, "title", "compact")
    summary = require_list(page, "summary", "compact")
    table = require(page, "table", "compact")
    analysis = require_list(page, "analysis", "compact")
    columns = require_list(table, "columns", "compact.table")
    rows = require_list(table, "rows", "compact.table")
    if len(columns) != 8:
        raise DataError("紧凑版表格必须是 8 列")

    add_kicker(slide, "月度业绩")
    add_text(slide, 112, 128, 1696, 46, title, 33, INK, bold=True)
    add_text(slide, 112, 182, 1696, 110, summary, 19, MUTED, line_spacing=1.6, space_after_px=6)
    add_data_table(
        slide,
        112,
        302,
        COMPACT_WIDTHS,
        [column["label"] for column in columns],
        [[row[column["key"]] for column in columns] for row in rows],
        19,
        15,
        44,
        40,
        total_index=len(rows) - 1,
    )
    add_text(slide, 112, 638, 1696, 34, require(table, "note", "compact.table"), 13, MUTED, line_spacing=1.45)
    add_rect(slide, 112, 680, 4, 250, fill=ACCENT)
    add_text(slide, 134, 680, 1674, 280, analysis, 21, INK, line_spacing=1.72, space_after_px=12)
    add_footer(slide, footer, page_no, total)


TABLE_WIDTHS = [246, 246, 212, 212, 178, 212, 212, 178]


def build_table_page(slide, page: dict, footer: str, page_no: int, total: int) -> None:
    add_kicker(slide, require(page, "kicker", "table"))
    add_text(slide, 112, 128, 1696, 60, require(page, "title", "table"), 42, INK, bold=True)
    add_text(
        slide,
        112,
        200,
        1696,
        130,
        require_list(page, "summary", "table"),
        22.5,
        MUTED,
        line_spacing=1.55,
        space_after_px=8,
    )
    table = require(page, "table", "table")
    columns = require_list(table, "columns", "table.table")
    rows = require_list(table, "rows", "table.table")
    add_data_table(
        slide,
        112,
        350,
        TABLE_WIDTHS,
        [column["label"] for column in columns],
        [[row[column["key"]] for column in columns] for row in rows],
        23,
        19,
        50,
        50,
        total_index=len(rows) - 1,
    )
    add_highlights(slide, require_list(page, "highlights", "table"), 112, 780, 1696, 100)
    add_text(slide, 112, 890, 1696, 40, require(table, "note", "table.table"), 13, MUTED, line_spacing=1.45)
    add_footer(slide, footer, page_no, total)


def add_analysis_card(slide, step: dict, x: float, y: float, w: float, h: float) -> None:
    add_rect(slide, x, y, w, 2, fill=ACCENT)
    add_text(slide, x, y + 12, 44, 24, step["no"], 14, ACCENT, bold=True, font=NUM_FONT)
    add_text(slide, x + 50, y + 12, w - 50, 34, step["heading"], 24, INK, bold=True)
    # 正文行数按 19px 字号与卡片宽度估算，要点紧随正文，避免长短不一时互相压字
    chars_per_line = max(1, int((w - 10) / 19))
    body_lines = max(1, -(-len(step["body"]) // chars_per_line))
    body_h = body_lines * 28
    add_text(slide, x, y + 52, w, body_h, step["body"], 19, MUTED, line_spacing=1.45)
    bullets = [f"• {item}" for item in step["bullets"]]
    bullets_y = y + 62 + body_h
    add_text(slide, x, bullets_y, w, h - (bullets_y - y) - 4, bullets, 18, INK, line_spacing=1.4, space_after_px=4)


def build_analysis(slide, page: dict, footer: str, page_no: int, total: int) -> None:
    add_kicker(slide, page.get("kicker") or "七步分析")
    add_text(slide, 112, 128, 1696, 60, require(page, "title", "analysis"), 45, INK, bold=True)
    steps = require_list(page, "steps", "analysis")
    if len(steps) == 4:
        card_w = (1696 - 48) / 2
        add_analysis_card(slide, steps[0], 112, 210, card_w, 360)
        add_analysis_card(slide, steps[1], 984, 210, card_w, 360)
        add_analysis_card(slide, steps[2], 112, 640, card_w, 360)
        add_analysis_card(slide, steps[3], 984, 640, card_w, 360)
    elif len(steps) == 3:
        # 三步页改三列等宽，避免第二步要点过长压到第三步
        gap = 28
        card_w = (1696 - gap * 2) / 3
        add_analysis_card(slide, steps[0], 112, 210, card_w, 780)
        add_analysis_card(slide, steps[1], 112 + card_w + gap, 210, card_w, 780)
        add_analysis_card(slide, steps[2], 112 + (card_w + gap) * 2, 210, card_w, 780)
    else:
        raise DataError("分析页只支持 4 步或 3 步")
    add_footer(slide, footer, page_no, total)


PLAN_WIDTHS = [305, 187, 153, 271, 288, 220, 272]


def build_daily_plan(slide, page: dict, footer: str, page_no: int, total: int) -> None:
    plan = require(page, "plan", "daily_plan")
    add_kicker(slide, "追赶计划")
    add_text(slide, 112, 128, 1696, 60, require(plan, "title", "daily_plan.plan"), 43, INK, bold=True)
    add_text(
        slide,
        112,
        200,
        1696,
        120,
        require_list(plan, "summary", "daily_plan.plan"),
        23,
        MUTED,
        line_spacing=1.6,
        space_after_px=8,
    )
    columns = require_list(plan, "columns", "daily_plan.plan")
    rows = require_list(plan, "rows", "daily_plan.plan")
    total_row = require(plan, "total", "daily_plan.plan")
    keys = ("date", "kind", "weight", "need", "cumulative", "rate", "remaining")
    body = [[row[key] for key in keys] for row in rows] + [[total_row[key] for key in keys]]
    add_data_table(
        slide,
        112,
        330,
        PLAN_WIDTHS,
        columns,
        body,
        23,
        18,
        46,
        44,
        total_index=len(body) - 1,
    )
    add_highlights(slide, require_list(plan, "highlights", "daily_plan.plan"), 112, 670, 1696, 100)
    add_text(slide, 112, 785, 1696, 40, require(plan, "note", "daily_plan.plan"), 13, MUTED, line_spacing=1.45)
    add_footer(slide, footer, page_no, total)


TRAINING_WIDTHS = [170, 170, 153, 187, 204, 170, 170, 472]


def build_training(slide, page: dict, footer: str, page_no: int, total: int) -> None:
    training = require(page, "training", "training")
    add_kicker(slide, "培训计划")
    add_text(slide, 112, 128, 1696, 56, require(training, "title", "training.training"), 42, INK, bold=True)
    add_text(
        slide,
        112,
        195,
        1696,
        120,
        require_list(training, "summary", "training.training"),
        22,
        MUTED,
        line_spacing=1.6,
        space_after_px=8,
    )
    columns = require_list(training, "columns", "training.training")
    rows = require_list(training, "rows", "training.training")
    keys = ("employee_id", "recovery_rate", "wow_pp", "large_rate", "large_share", "mid_rate", "small_rate", "focus")
    body = [[row[key] for key in keys] for row in rows]
    add_data_table(
        slide,
        112,
        325,
        TRAINING_WIDTHS,
        columns,
        body,
        19,
        16,
        44,
        56,
        focus_index=7,
    )
    add_modules(slide, require_list(training, "modules", "training.training"), 112, 565, 1696)
    add_acceptance(slide, require(training, "acceptance", "training.training"), 112, 690, 1696, 120)
    add_text(slide, 112, 825, 1696, 40, require(training, "note", "training.training"), 13, MUTED, line_spacing=1.45)
    add_footer(slide, footer, page_no, total)


def build_custom(slide, page: dict, footer: str, page_no: int, total: int) -> None:
    """自定义页面：标题 + 小节，每节为要点列表或简单表格"""
    title = require(page, "title", "custom")
    sections = require_list(page, "sections", "custom")
    if len(sections) > 3:
        raise DataError("自定义页面最多 3 个章节")
    add_kicker(slide, "自定义页面")
    add_text(slide, 112, 128, 1696, 56, title, 42, INK, bold=True)
    subtitle = str(page.get("subtitle") or "").strip()
    base = 210
    if subtitle:
        add_text(slide, 112, 188, 1696, 28, subtitle, 20, MUTED)
        base = 230
    block_h = (990 - base) / len(sections)
    for index, section in enumerate(sections):
        y = base + index * block_h
        heading = require(section, "heading", "custom.sections[]")
        add_rect(slide, 112, y, 64, 4, fill=ACCENT)
        add_text(slide, 112, y + 12, 1696, 30, heading, 26, INK, bold=True)
        content_y = y + 52
        table = section.get("table")
        if table:
            columns = require_list(table, "columns", "custom.table")
            rows = require_list(table, "rows", "custom.table")
            if len(columns) > 5 or len(rows) > 5:
                raise DataError("自定义表格最多 5 列 5 行")
            width = 1696 / len(columns)
            add_data_table(
                slide,
                112,
                content_y,
                [width] * len(columns),
                columns,
                rows,
                18,
                15,
                32,
                30,
            )
            continue
        bullets = require_list(section, "bullets", "custom.sections[]")
        add_text(
            slide,
            112,
            content_y,
            1696,
            block_h - 56,
            [f"• {item}" for item in bullets],
            19,
            INK,
            line_spacing=1.45,
            space_after_px=4,
        )
    add_footer(slide, footer, page_no, total)


BUILDERS = {
    "cover": build_cover,
    "compact": build_compact,
    "table": build_table_page,
    "analysis": build_analysis,
    "daily_plan": build_daily_plan,
    "training": build_training,
    "custom": build_custom,
}


def build(data: dict, out_path: Path) -> dict:
    footer = require(data, "footer", "data")
    pages = require_list(data, "pages", "data")
    variant = require(data, "variant", "data")

    presentation = Presentation()
    presentation.slide_width = px(1920)
    presentation.slide_height = px(1080)
    blank = presentation.slide_layouts[6]

    for index, page in enumerate(pages, start=1):
        page_type = require(page, "type", "data.pages[]")
        builder = BUILDERS.get(page_type)
        if builder is None:
            raise DataError(f"未知页面类型：{page_type}")
        slide = presentation.slides.add_slide(blank)
        set_slide_background(slide)
        builder(slide, page, footer, index, len(pages))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    presentation.save(out_path)
    return {
        "path": out_path,
        "variant": variant,
        "slides": len(presentation.slides),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="月报 PPTX 渲染器")
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

    try:
        data = json.loads(args.data.read_text(encoding="utf-8"))
        variant = require(data, "variant", "data")
        out_path = args.out or (OUT_ROOT / f"month_pptx_{variant}" / "deck.pptx")
        result = build(data, out_path)
    except (DataError, json.JSONDecodeError) as error:
        print(f"失败：{error}", file=sys.stderr)
        return 1

    print(f"PPTX: {result['path']}")
    print(f"页面：{result['slides']} 页，变体 {result['variant']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
