# -*- coding: utf-8 -*-
"""周报 PPTX 渲染器：C 黑白红主题，4 页结构。

- 页面顺序：封面、同页紧凑、逐日追赶、培训；
- 数据来自 pipeline/out/week_deck_compact_*.json，只做版式渲染；
- 1920x1080 设计稿映射为 20 x 11.25 英寸，1 像素 = 9525 EMU；
- C 主题：白底、黑色顶栏、红色短条、无圆角、大号数字、黑色表头、红色短下划线。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from lxml import etree
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Emu, Pt

ROOT = Path(__file__).resolve().parent
OUT_ROOT = ROOT / "out"

EMU_PER_PX = 9525
BODY_FONT = "Microsoft YaHei"
NUM_FONT = "Segoe UI"

BG = RGBColor(0xFF, 0xFF, 0xFF)
SURFACE = RGBColor(0xF4, 0xF4, 0xF4)
INK = RGBColor(0x0C, 0x0C, 0x0C)
MUTED = RGBColor(0x5F, 0x5F, 0x5F)
LINE = RGBColor(0xD8, 0xD8, 0xD8)
ACCENT = RGBColor(0xE0, 0x31, 0x27)
ACCENT_SOFT = RGBColor(0xFB, 0xE7, 0xE5)
DOWN = RGBColor(0xC0, 0x28, 0x1F)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
BAND = RGBColor(0xFA, 0xFA, 0xFA)

COMPACT_WIDTHS = [246, 246, 212, 212, 178, 212, 212, 178]
PLAN_WIDTHS = [305, 187, 153, 271, 288, 220, 272]
TRAINING_WIDTHS = [170, 170, 153, 187, 204, 170, 170, 472]


class DataError(RuntimeError):
    """周报版面数据不满足 PPTX 渲染契约。"""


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


def add_outline_text(
    slide,
    x: float,
    y: float,
    w: float,
    h: float,
    text: str,
    size_px: float,
    color: RGBColor = LINE,
    line_px: float = 2,
    font: str = NUM_FONT,
):
    """描边文字，用于 C 主题封面的大号周次水印。"""
    box = slide.shapes.add_textbox(px(x), px(y), px(w), px(h))
    frame = box.text_frame
    frame.word_wrap = False
    frame.auto_size = MSO_AUTO_SIZE.NONE
    frame.vertical_anchor = MSO_ANCHOR.BOTTOM
    frame.margin_left = 0
    frame.margin_right = 0
    frame.margin_top = 0
    frame.margin_bottom = 0
    paragraph = frame.paragraphs[0]
    paragraph.alignment = PP_ALIGN.RIGHT
    paragraph.line_spacing = 0.9
    run = paragraph.add_run()
    run.text = text
    rpr = run._r.get_or_add_rPr()
    for child in list(rpr):
        rpr.remove(child)
    rpr.set("sz", str(int(size_px * 0.75 * 100)))
    rpr.set("b", "1")
    line = etree.SubElement(rpr, qn("a:ln"))
    line.set("w", str(int(line_px * 0.75 * 12700)))
    line.set("cap", "flat")
    fill = etree.SubElement(line, qn("a:solidFill"))
    srgb = etree.SubElement(fill, qn("a:srgbClr"))
    srgb.set("val", str(color))
    etree.SubElement(rpr, qn("a:noFill"))
    latin = etree.SubElement(rpr, qn("a:latin"))
    latin.set("typeface", font)
    ea = etree.SubElement(rpr, qn("a:ea"))
    ea.set("typeface", font)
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
):
    shape = slide.shapes.add_shape(1, px(x), px(y), px(w), px(h))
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


def add_top_bar(slide) -> None:
    add_rect(slide, 0, 0, 1920, 16, fill=INK)
    add_rect(slide, 112, 0, 120, 16, fill=ACCENT)


def add_title(
    slide,
    text: str,
    y: float = 128,
    size_px: float = 50,
    width: float = 1696,
    underline_offset: float = 76,
) -> None:
    add_text(slide, 112, y, width, 64, text, size_px, INK, bold=True)
    add_rect(slide, 112, y + underline_offset, 128, 8, fill=ACCENT)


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


def clear_table_style(table) -> None:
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
    cell.margin_left = Emu(int(0.04 * 914400))
    cell.margin_right = Emu(int(0.04 * 914400))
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
            WHITE,
            True,
            BODY_FONT,
            PP_ALIGN.LEFT if column_index == focus_index else PP_ALIGN.CENTER,
            INK,
            {},
        )

    for row_index, row in enumerate(rows, start=1):
        body_index = row_index - 1
        is_total = total_index is not None and body_index == total_index
        fill = BAND if (body_index % 2 == 1 and not is_total) else None
        for column_index, text in enumerate(row):
            color = DOWN if str(text).startswith("-") else INK
            font = BODY_FONT if column_index == focus_index else NUM_FONT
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


def build_cover(slide, page: dict, footer: str, page_no: int, total: int) -> None:
    meta = require(page, "meta", "cover")
    add_top_bar(slide)
    add_text(slide, 112, 88, 900, 24, meta["kicker"], 20, MUTED, bold=True)
    add_text(slide, 1500, 88, 308, 24, meta["year_week"], 20, MUTED, align=PP_ALIGN.RIGHT, font=NUM_FONT)
    add_text(slide, 112, 190, 1600, 230, meta["title"], 162, INK, bold=True, line_spacing=1.0)
    add_text(slide, 112, 430, 1400, 60, meta["subtitle"], 36, MUTED)
    add_rect(slide, 112, 500, 128, 8, fill=ACCENT)
    add_text(slide, 112, 540, 1300, 40, f"{meta['week']} · {meta['period']}", 22, MUTED)
    issue = str(meta["year_week"]).split("W")[-1]
    add_outline_text(slide, 1320, 620, 520, 360, issue, 330, LINE, 2, NUM_FONT)
    add_footer(slide, footer, page_no, total)


def build_compact(slide, page: dict, footer: str, page_no: int, total: int) -> None:
    title = require(page, "title", "compact")
    summary = require_list(page, "summary", "compact")
    table = require(page, "table", "compact")
    analysis = require_list(page, "analysis", "compact")
    columns = require_list(table, "columns", "compact.table")
    rows = require_list(table, "rows", "compact.table")
    if len(columns) != 8:
        raise DataError("紧凑版表格必须是 8 列")

    add_top_bar(slide)
    add_text(slide, 112, 88, 900, 24, "本周业绩", 20, MUTED, bold=True)
    add_title(slide, title, 128, 33, underline_offset=60)
    add_text(slide, 112, 205, 1696, 100, summary, 19, MUTED, line_spacing=1.6, space_after_px=6)
    add_data_table(
        slide,
        112,
        305,
        COMPACT_WIDTHS,
        [column["label"] for column in columns],
        [[row[column["key"]] for column in columns] for row in rows],
        19,
        15,
        44,
        40,
        total_index=len(rows) - 1,
    )
    add_text(slide, 112, 640, 1696, 34, require(table, "note", "compact.table"), 13, MUTED, line_spacing=1.45)
    add_rect(slide, 112, 680, 4, 320, fill=INK)
    add_text(slide, 134, 680, 1674, 320, analysis, 21, INK, line_spacing=1.72, space_after_px=12)
    add_footer(slide, footer, page_no, total)


def add_highlights(slide, items: list[dict], x: float, y: float, w: float) -> None:
    gap = 24
    item_w = (w - gap * 2) / 3
    for index, item in enumerate(items):
        left = x + index * (item_w + gap)
        add_rect(slide, left, y, 3, 100, fill=INK)
        add_text(slide, left + 18, y + 2, item_w - 18, 22, item["label"], 15, MUTED)
        add_text(slide, left + 18, y + 26, item_w - 18, 34, item["value"], 25, INK, bold=True, font=NUM_FONT)
        add_text(slide, left + 18, y + 66, item_w - 18, 20, item["note"], 13, MUTED)


def build_daily_plan(slide, page: dict, footer: str, page_no: int, total: int) -> None:
    plan = require(page, "plan", "daily_plan")
    add_top_bar(slide)
    add_text(slide, 112, 88, 900, 24, "追赶计划", 20, MUTED, bold=True)
    add_title(slide, require(plan, "title", "daily_plan.plan"), 128, 40, underline_offset=70)
    add_text(
        slide,
        112,
        215,
        1696,
        100,
        require_list(plan, "summary", "daily_plan.plan"),
        22,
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
    add_highlights(slide, require_list(plan, "highlights", "daily_plan.plan"), 112, 750, 1696)
    add_text(slide, 112, 870, 1696, 40, require(plan, "note", "daily_plan.plan"), 13, MUTED, line_spacing=1.45)
    add_footer(slide, footer, page_no, total)


def add_modules(slide, modules: list[dict], x: float, y: float, w: float) -> None:
    gap = 22
    card_w = (w - gap * 2) / 3
    for index, module in enumerate(modules):
        left = x + index * (card_w + gap)
        add_rect(slide, left, y, card_w, 3, fill=ACCENT)
        add_text(slide, left, y + 12, card_w, 18, module["no"], 13, ACCENT, bold=True, font=NUM_FONT)
        add_text(slide, left, y + 34, card_w, 28, module["title"], 18, INK, bold=True)
        add_text(slide, left, y + 66, card_w, 70, module["body"], 17, MUTED, line_spacing=1.45)


def add_acceptance(slide, acceptance: dict, x: float, y: float, w: float, h: float) -> None:
    add_rect(slide, x, y, w, h, fill=SURFACE)
    add_rect(slide, x, y, 6, h, fill=ACCENT)
    add_text(slide, x + 22, y + 14, w - 44, 24, acceptance["title"], 16, INK, bold=True)
    gap = 26
    item_w = (w - 44 - gap * 2) / 3
    for index, item in enumerate(acceptance["items"]):
        left = x + 22 + index * (item_w + gap)
        add_text(slide, left, y + 44, item_w, 20, item["label"], 14, MUTED)
        add_text(slide, left, y + 64, item_w, 24, item["value"], 18, INK, bold=True)
        add_text(slide, left, y + 92, item_w, 20, item["note"], 14, MUTED)


def build_training(slide, page: dict, footer: str, page_no: int, total: int) -> None:
    training = require(page, "training", "training")
    add_top_bar(slide)
    add_text(slide, 112, 88, 900, 24, "培训计划", 20, MUTED, bold=True)
    add_title(slide, require(training, "title", "training.training"), 128, 40, underline_offset=70)
    add_text(
        slide,
        112,
        215,
        1696,
        100,
        require_list(training, "summary", "training.training"),
        21,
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
        330,
        TRAINING_WIDTHS,
        columns,
        body,
        19,
        16,
        44,
        56,
        focus_index=7,
    )
    add_modules(slide, require_list(training, "modules", "training.training"), 112, 570, 1696)
    add_acceptance(slide, require(training, "acceptance", "training.training"), 112, 710, 1696, 120)
    add_text(slide, 112, 845, 1696, 40, require(training, "note", "training.training"), 13, MUTED, line_spacing=1.45)
    add_footer(slide, footer, page_no, total)


def build_custom(slide, page: dict, footer: str, page_no: int, total: int) -> None:
    """自定义页面：标题 + 小节，每节为要点列表或简单表格"""
    title = require(page, "title", "custom")
    sections = require_list(page, "sections", "custom")
    if len(sections) > 3:
        raise DataError("自定义页面最多 3 个章节")
    add_top_bar(slide)
    add_text(slide, 112, 88, 900, 24, "自定义页面", 20, MUTED, bold=True)
    add_title(slide, title, 128, 40, underline_offset=64)
    subtitle = str(page.get("subtitle") or "").strip()
    base = 230
    if subtitle:
        add_text(slide, 112, 208, 1696, 28, subtitle, 20, MUTED)
        base = 250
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
    "daily_plan": build_daily_plan,
    "training": build_training,
    "custom": build_custom,
}


def build(data: dict, out_path: Path) -> dict:
    if require(data, "kind", "data") != "week_deck_data":
        raise DataError("周报版面数据类型不正确")
    footer = require(data, "footer", "data")
    pages = require_list(data, "pages", "data")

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
    return {"path": out_path, "slides": len(presentation.slides)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="周报 PPTX 渲染器（C 黑白红主题，4 页结构）")
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

    try:
        data = json.loads(args.data.read_text(encoding="utf-8"))
        out_path = args.out or (OUT_ROOT / "week_pptx_compact" / "deck.pptx")
        result = build(data, out_path)
    except (DataError, json.JSONDecodeError) as error:
        print(f"失败：{error}", file=sys.stderr)
        return 1

    print(f"PPTX: {result['path']}")
    print(f"页面：{result['slides']} 页")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
