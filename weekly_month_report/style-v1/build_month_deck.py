# -*- coding: utf-8 -*-
"""月报阶段 3 渲染器：月报版面 JSON -> HTML / PNG / PDF。

- 复用 build_samples.py 的 BASE_CSS 与 A 主题 token，不重写主题；
- 支持同页紧凑版与分页版两套页面计划，表格 8 列全居中，负数环比标红；
- 渲染后用浏览器实测校验：页面越界、横向溢出、单元格裁切、居中/右对齐错误都会失败。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from build_samples import BASE_CSS, THEMES, esc
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent
THEME_PATH = ROOT / "theme.json"
OUT_ROOT = ROOT / "out"

TABLE_WIDTHS = ("14%", "14%", "12%", "12%", "10%", "12%", "12%", "10%")
TRAINING_WIDTHS = ("10%", "10%", "9%", "11%", "12%", "10%", "10%", "28%")

MONTH_CSS = """
.compact .page-head { margin-bottom: 18px; }
.compact .title { font-size: 33px; margin-bottom: 10px; }
.compact-summary { margin: 0 0 10px; }
.compact-summary p { margin: 0 0 5px; font-size: 19px; line-height: 1.6; color: var(--muted); }
.compact .table-note { margin-top: 8px; font-size: 13px; line-height: 1.45; }
.compact-analysis { margin-top: 18px; padding-left: 22px; border-left: 4px solid var(--accent); }
.compact-analysis p { margin: 0 0 12px; font-size: 21px; line-height: 1.72; }
.compact-analysis p:last-child { margin-bottom: 0; }
.month-table table { table-layout: fixed; width: 100%; }
.month-table th, .month-table td { text-align: center; }
.month-table th.ctr { text-align: center; font-family: var(--font-body); }
.month-table td.ctr { text-align: center; font-family: var(--font-num); }
.month-table td.name-cell { font-family: var(--font-body); font-weight: 600; }
.month-table td.neg { color: var(--down); }
.compact-table table { font-size: 19px; }
.compact-table th { padding: 9px 6px; font-size: 15px; }
.compact-table td { padding: 10px 6px; }
.table-page .title { font-size: 42px; margin-bottom: 16px; }
.table-summary { margin: 0 0 18px; }
.table-summary p { margin: 0 0 6px; font-size: 22.5px; line-height: 1.55; color: var(--muted); }
.table-page .month-table table { font-size: 23px; }
.table-page .month-table th { padding: 14px 12px; font-size: 19px; }
.table-page .month-table td { padding: 14px 12px; }
.month-highlights { display: grid; grid-template-columns: repeat(3, 1fr); gap: 18px; margin-top: 20px; }
.month-highlight { padding: 16px 20px; background: var(--surface); border: 1px solid var(--line); border-radius: var(--radius); }
.month-highlight .label { margin-bottom: 7px; font-size: 15px; color: var(--muted); }
.month-highlight .value { font: 700 25px/1.15 var(--font-num); }
.month-highlight .note { margin-top: 6px; font-size: 13px; color: var(--muted); }
.analysis-page .title { font-size: 45px; margin-bottom: 24px; }
.analysis-two-col { display: grid; grid-template-columns: 1fr 1fr; gap: 28px 48px; }
.analysis-card { padding-top: 14px; border-top: 1px solid var(--line); }
.analysis-card.wide { grid-column: 1 / -1; }
.analysis-card-head { display: flex; align-items: baseline; gap: 10px; margin-bottom: 8px; }
.analysis-no { font: 600 14px/1 var(--font-num); letter-spacing: .12em; color: var(--accent); }
.analysis-card h2 { margin: 0; font-size: 24px; }
.analysis-card p { margin: 0 0 9px; font-size: 19px; line-height: 1.6; color: var(--muted); }
.analysis-card ul { margin: 0; padding-left: 20px; }
.analysis-card li { margin-bottom: 5px; font-size: 18px; line-height: 1.5; }
.plan-page .title { font-size: 43px; margin-bottom: 18px; }
.plan-summary { margin: 0 0 18px; }
.plan-summary p { margin: 0 0 6px; font-size: 23px; line-height: 1.6; color: var(--muted); }
.plan-table table { font-size: 23px; }
.plan-table th { padding: 15px 10px; font-size: 18px; }
.plan-table td { padding: 15px 10px; }
.training-page .title { font-size: 42px; margin-bottom: 16px; }
.training-summary { margin: 0 0 16px; }
.training-summary p { margin: 0 0 6px; font-size: 22px; line-height: 1.6; color: var(--muted); }
.training-table table { font-size: 19px; }
.training-table th { padding: 12px 8px; font-size: 16px; }
.training-table td { padding: 12px 8px; }
.training-table th.focus-head { text-align: left; }
.training-table td.focus { text-align: left; font-family: var(--font-body); font-size: 17px; line-height: 1.5; }
.modules { display: grid; grid-template-columns: repeat(3, 1fr); gap: 22px; margin-top: 24px; }
.module { padding-top: 13px; border-top: 2px solid var(--accent); }
.module .no { font: 600 13px/1 var(--font-num); color: var(--accent); letter-spacing: .1em; }
.module h3 { margin: 6px 0 6px; font-size: 18px; }
.module p { margin: 0; font-size: 17px; line-height: 1.55; color: var(--muted); }
.acceptance { display: grid; grid-template-columns: repeat(3, 1fr); gap: 18px; margin-top: 24px; padding: 18px 22px; background: var(--accent-soft); border-left: 6px solid var(--accent); border-radius: var(--radius); }
.acceptance-title { grid-column: 1 / -1; font-size: 16px; font-weight: 700; }
.acceptance .label { margin-bottom: 5px; font-size: 14px; color: var(--muted); }
.acceptance .value { font-size: 18px; font-weight: 700; }
.acceptance .note { margin-top: 5px; font-size: 14px; color: var(--muted); }
.cover-title { font-size: 137px; }
.cover-sub { font-size: 36px; }
.cover-meta { font-size: 22px; }
.custom-page .title { font-size: 40px; margin-bottom: 12px; }
.custom-sub { margin: 0 0 14px; font-size: 21px; color: var(--muted); }
.custom-sections { display: grid; gap: 20px; }
.custom-section { padding-top: 10px; border-top: 1px solid var(--line); }
.custom-section h2 { margin: 0 0 6px; font-size: 24px; }
.custom-section ul { margin: 0; padding-left: 22px; }
.custom-section li { margin-bottom: 4px; font-size: 19px; line-height: 1.45; }
.custom-table table { font-size: 17px; }
.custom-table thead th { padding: 5px 8px; font-size: 15px; }
.custom-table tbody td { padding: 5px 8px; }
"""


class DataError(RuntimeError):
    """版面数据不满足契约。"""


class LayoutError(RuntimeError):
    """渲染结果不满足版式约束。"""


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


def load_theme() -> dict:
    theme = json.loads(THEME_PATH.read_text(encoding="utf-8"))
    for key in ("id", "vars", "css", "layout"):
        require(theme, key, "theme.json")
    sample = next((item for item in THEMES if item["id"] == theme["id"]), None)
    if sample is None:
        raise DataError(f"theme.json 的 id {theme['id']} 不在 build_samples.THEMES 中")
    if sample["vars"] != theme["vars"]:
        raise DataError("theme.json 的 token 与 build_samples 中的样张主题不一致")
    for key in ("page_width", "page_height"):
        require(theme["layout"], key, "theme.json.layout")
    return theme


def page_foot(footer: str, num: int, total: int) -> str:
    return (
        f'<div class="page-foot"><span>{esc(footer)}</span>'
        f"<span>{num:02d} / {total:02d}</span></div>"
    )


def page_head(label: str) -> str:
    return f'<div class="page-head"><div class="kicker">{esc(label)}</div></div>'


def cover_page(meta: dict, footer: str, num: int, total: int) -> str:
    for key in ("title", "subtitle", "week", "period", "kicker", "year_week"):
        require(meta, key, "meta")
    issue = str(meta["year_week"]).split("/")[-1].strip()
    owner = meta.get("owner")
    owner_line = f"<br>{esc(owner)}" if owner else ""
    return f"""
<section class="page cover">
  <div class="cover-top">
    <div class="kicker">{esc(meta["kicker"])}</div>
    <div class="cover-week">{esc(meta["year_week"])}</div>
  </div>
  <div class="cover-main">
    <div class="cover-title">{esc(meta["title"])}</div>
    <div class="cover-sub">{esc(meta["subtitle"])}</div>
    <div class="cover-rule"></div>
    <div class="cover-meta">{esc(meta["week"])} · {esc(meta["period"])}{owner_line}</div>
  </div>
  <div class="cover-index">{esc(issue)}</div>
  {page_foot(footer, num, total)}
</section>"""


def table_html(table: dict, compact: bool) -> str:
    columns = require_list(table, "columns", "table")
    rows = require_list(table, "rows", "table")
    if len(columns) != len(TABLE_WIDTHS):
        raise DataError("月报表格必须是 8 列")
    head = "".join(f'<th class="ctr">{esc(col["label"])}</th>' for col in columns)
    body = []
    for row in rows:
        cells = []
        for index, col in enumerate(columns):
            value = require(row, col["key"], "table.rows[]")
            classes = ["ctr"]
            if index == 0:
                classes.append("name-cell")
            if str(value).startswith("-"):
                classes.append("neg")
            cells.append(f'<td class="{" ".join(classes)}">{esc(value)}</td>')
        row_class = ' class="total"' if row.get("total") else ""
        body.append(f"<tr{row_class}>{''.join(cells)}</tr>")
    widths = "".join(f'<col style="width:{width}">' for width in TABLE_WIDTHS)
    return (
        f'<div class="table-wrap month-table {"compact-table" if compact else ""}">'
        f'<table><colgroup>{widths}</colgroup>'
        f"<thead><tr>{head}</tr></thead><tbody>{''.join(body)}</tbody></table></div>"
    )


def summary_html(lines: list[str], css_class: str) -> str:
    paragraphs = "".join(f"<p>{esc(line)}</p>" for line in lines)
    return f'<div class="{css_class}">{paragraphs}</div>'


def compact_page(page: dict, footer: str, num: int, total: int) -> str:
    title = require(page, "title", "compact")
    summary = require_list(page, "summary", "compact")
    table = require(page, "table", "compact")
    analysis = require_list(page, "analysis", "compact")
    paragraphs = "".join(f"<p>{esc(item)}</p>" for item in analysis)
    return f"""
<section class="page compact">
  {page_head("月度业绩")}
  <h1 class="title">{esc(title)}</h1>
  {summary_html(summary, "compact-summary")}
  {table_html(table, True)}
  <div class="table-note">{esc(require(table, "note", "compact.table"))}</div>
  <div class="compact-analysis">{paragraphs}</div>
  {page_foot(footer, num, total)}
</section>"""


def table_page(page: dict, footer: str, num: int, total: int) -> str:
    title = require(page, "title", "table")
    summary = require_list(page, "summary", "table")
    table = require(page, "table", "table")
    highlights = require_list(page, "highlights", "table")
    cards = "".join(
        '<div class="month-highlight">'
        f'<div class="label">{esc(item["label"])}</div>'
        f'<div class="value">{esc(item["value"])}</div>'
        f'<div class="note">{esc(item["note"])}</div>'
        "</div>"
        for item in highlights
    )
    return f"""
<section class="page table-page">
  {page_head(require(page, "kicker", "table"))}
  <h1 class="title">{esc(title)}</h1>
  {summary_html(summary, "table-summary")}
  {table_html(table, False)}
  <div class="table-note">{esc(require(table, "note", "table.table"))}</div>
  <div class="month-highlights">{cards}</div>
  {page_foot(footer, num, total)}
</section>"""


def analysis_page(page: dict, footer: str, num: int, total: int) -> str:
    title = require(page, "title", "analysis")
    steps = require_list(page, "steps", "analysis")
    cards = []
    for index, step in enumerate(steps):
        no = require(step, "no", "analysis.steps[]")
        heading = require(step, "heading", "analysis.steps[]")
        body = require(step, "body", "analysis.steps[]")
        bullets = require_list(step, "bullets", "analysis.steps[]")
        bullet_html = "".join(f"<li>{esc(item)}</li>" for item in bullets)
        wide = " wide" if len(steps) == 3 and index == len(steps) - 1 else ""
        cards.append(
            f'<div class="analysis-card{wide}">'
            f'<div class="analysis-card-head"><span class="analysis-no">{esc(no)}</span>'
            f"<h2>{esc(heading)}</h2></div>"
            f"<p>{esc(body)}</p><ul>{bullet_html}</ul></div>"
        )
    return f"""
<section class="page analysis-page">
  {page_head(page.get("kicker") or "七步分析")}
  <h1 class="title">{esc(title)}</h1>
  <div class="analysis-two-col">{"".join(cards)}</div>
  {page_foot(footer, num, total)}
</section>"""


def daily_plan_page(page: dict, footer: str, num: int, total: int) -> str:
    plan = require(page, "plan", "daily_plan")
    title = require(plan, "title", "daily_plan.plan")
    summary = require_list(plan, "summary", "daily_plan.plan")
    columns = require_list(plan, "columns", "daily_plan.plan")
    rows = require_list(plan, "rows", "daily_plan.plan")
    total_row = require(plan, "total", "daily_plan.plan")
    keys = ("date", "kind", "weight", "need", "cumulative", "rate", "remaining")
    head = "".join(f'<th class="ctr">{esc(label)}</th>' for label in columns)
    body = []
    for row in rows + [total_row]:
        cells = []
        for key in keys:
            value = require(row, key, "daily_plan.plan.rows[]")
            classes = ["ctr"]
            if str(value).startswith("-"):
                classes.append("neg")
            cells.append(f'<td class="{" ".join(classes)}">{esc(value)}</td>')
        row_class = ' class="total"' if row is total_row else ""
        body.append(f"<tr{row_class}>{''.join(cells)}</tr>")
    cards = "".join(
        '<div class="month-highlight">'
        f'<div class="label">{esc(item["label"])}</div>'
        f'<div class="value">{esc(item["value"])}</div>'
        f'<div class="note">{esc(item["note"])}</div>'
        "</div>"
        for item in require_list(plan, "highlights", "daily_plan.plan")
    )
    return f"""
<section class="page plan-page">
  {page_head("追赶计划")}
  <h1 class="title">{esc(title)}</h1>
  {summary_html(summary, "plan-summary")}
  <div class="table-wrap month-table plan-table">
    <table><colgroup><col style="width:18%"><col style="width:11%"><col style="width:9%"><col style="width:16%"><col style="width:17%"><col style="width:13%"><col style="width:16%"></colgroup>
      <thead><tr>{head}</tr></thead><tbody>{''.join(body)}</tbody></table>
  </div>
  <div class="month-highlights">{cards}</div>
  <div class="table-note">{esc(require(plan, "note", "daily_plan.plan"))}</div>
  {page_foot(footer, num, total)}
</section>"""


def training_page(page: dict, footer: str, num: int, total: int) -> str:
    training = require(page, "training", "training")
    title = require(training, "title", "training.training")
    summary = require_list(training, "summary", "training.training")
    columns = require_list(training, "columns", "training.training")
    rows = require_list(training, "rows", "training.training")
    if len(columns) != len(TRAINING_WIDTHS):
        raise DataError("培训表必须是 8 列")
    head = "".join(
        f'<th class="{"ctr" if index < len(columns) - 1 else "focus-head"}">{esc(label)}</th>'
        for index, label in enumerate(columns)
    )
    body = []
    for row in rows:
        cells = []
        for index, column_key in enumerate(("employee_id", "recovery_rate", "wow_pp", "large_rate", "large_share", "mid_rate", "small_rate")):
            value = require(row, column_key, "training.training.rows[]")
            classes = ["ctr", "name-cell"] if index == 0 else ["ctr"]
            if str(value).startswith("-"):
                classes.append("neg")
            cells.append(f'<td class="{" ".join(classes)}">{esc(value)}</td>')
        cells.append(f'<td class="focus">{esc(require(row, "focus", "training.training.rows[]"))}</td>')
        body.append(f"<tr>{''.join(cells)}</tr>")
    widths = "".join(f'<col style="width:{width}">' for width in TRAINING_WIDTHS)
    modules = "".join(
        '<div class="module">'
        f'<div class="no">{esc(module["no"])}</div>'
        f"<h3>{esc(module['title'])}</h3>"
        f"<p>{esc(module['body'])}</p>"
        "</div>"
        for module in require_list(training, "modules", "training.training")
    )
    acceptance = require(training, "acceptance", "training.training")
    acceptance_items = "".join(
        '<div class="acceptance-item">'
        f'<div class="label">{esc(item["label"])}</div>'
        f'<div class="value">{esc(item["value"])}</div>'
        f'<div class="note">{esc(item["note"])}</div>'
        "</div>"
        for item in require_list(acceptance, "items", "training.acceptance")
    )
    return f"""
<section class="page training-page">
  {page_head("培训计划")}
  <h1 class="title">{esc(title)}</h1>
  {summary_html(summary, "training-summary")}
  <div class="table-wrap month-table training-table">
    <table><colgroup>{widths}</colgroup>
      <thead><tr>{head}</tr></thead><tbody>{''.join(body)}</tbody></table>
  </div>
  <div class="modules">{modules}</div>
  <div class="acceptance">
    <div class="acceptance-title">{esc(require(acceptance, "title", "training.acceptance"))}</div>
    {acceptance_items}
  </div>
  <div class="table-note">{esc(require(training, "note", "training.training"))}</div>
  {page_foot(footer, num, total)}
</section>"""


def custom_page(page: dict, footer: str, num: int, total: int) -> str:
    """自定义页面：标题 + 小节，每节为要点列表或简单表格"""
    title = require(page, "title", "custom")
    sections = require_list(page, "sections", "custom")
    if len(sections) > 3:
        raise DataError("自定义页面最多 3 个章节")
    subtitle = str(page.get("subtitle") or "").strip()
    sub_html = f'<p class="custom-sub">{esc(subtitle)}</p>' if subtitle else ""
    blocks = []
    for section in sections:
        heading = require(section, "heading", "custom.sections[]")
        table = section.get("table")
        if table:
            columns = require_list(table, "columns", "custom.table")
            rows = require_list(table, "rows", "custom.table")
            if len(columns) > 5 or len(rows) > 5:
                raise DataError("自定义表格最多 5 列 5 行")
            head = "".join(f'<th class="ctr">{esc(label)}</th>' for label in columns)
            body = "".join(
                "<tr>"
                + "".join(f'<td class="ctr">{esc(cell)}</td>' for cell in row)
                + "</tr>"
                for row in rows
            )
            width = f"{100 / len(columns):.2f}%"
            widths = "".join(f'<col style="width:{width}">' for _ in columns)
            content = (
                '<div class="table-wrap month-table custom-table">'
                f"<table><colgroup>{widths}</colgroup>"
                f"<thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>"
            )
        else:
            bullets = require_list(section, "bullets", "custom.sections[]")
            content = "<ul>" + "".join(f"<li>{esc(item)}</li>" for item in bullets) + "</ul>"
        blocks.append(
            f'<div class="custom-section"><h2>{esc(heading)}</h2>{content}</div>'
        )
    return f"""
<section class="page custom-page">
  {page_head("自定义页面")}
  <h1 class="title">{esc(title)}</h1>
  {sub_html}
  <div class="custom-sections">{''.join(blocks)}</div>
  {page_foot(footer, num, total)}
</section>"""


PAGE_BUILDERS = {
    "cover": lambda page, footer, num, total: cover_page(require(page, "meta", "cover"), footer, num, total),
    "compact": compact_page,
    "table": table_page,
    "analysis": analysis_page,
    "daily_plan": daily_plan_page,
    "training": training_page,
    "custom": custom_page,
}


def theme_vars_css(theme: dict) -> str:
    body = "\n".join(f"  --{key}: {value};" for key, value in theme["vars"].items())
    return f"body.{theme['id']} {{\n{body}\n}}"


def compose_html(theme: dict, title: str, pages: list[str]) -> str:
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>{esc(title)}</title>
<style>
{BASE_CSS}
{theme_vars_css(theme)}
{theme["css"]}
{MONTH_CSS}
</style>
</head>
<body class="{theme['id']}">
{"".join(pages)}
</body>
</html>"""


VALIDATE_JS = """() => {
  const problems = [];
  const pages = Array.from(document.querySelectorAll('.page'));
  pages.forEach((page, pageIndex) => {
    const pageNumber = pageIndex + 1;
    const style = getComputedStyle(page);
    const rect = page.getBoundingClientRect();
    const padTop = parseFloat(style.paddingTop);
    const padRight = parseFloat(style.paddingRight);
    const padBottom = parseFloat(style.paddingBottom);
    const padLeft = parseFloat(style.paddingLeft);
    const contentTop = rect.top + padTop;
    const contentBottom = rect.bottom - padBottom;
    const contentLeft = rect.left + padLeft;
    const contentRight = rect.right - padRight;

    if (page.scrollHeight > page.clientHeight + 1) {
      problems.push({ page: pageNumber, kind: 'page-scroll', detail: page.scrollHeight + ' > ' + page.clientHeight });
    }

    const walk = (el, insidePositioned) => {
      const cs = getComputedStyle(el);
      if (cs.display === 'none') return;
      const positioned = cs.position === 'absolute' || cs.position === 'fixed';
      if (!insidePositioned && !positioned) {
        const r = el.getBoundingClientRect();
        if (r.width > 0.5 && r.height > 0.5) {
          if (r.bottom > contentBottom + 0.5) {
            problems.push({ page: pageNumber, kind: 'vertical', tag: el.tagName, cls: String(el.className), bottom: Math.round(r.bottom - contentTop) });
          }
          if (r.right > contentRight + 0.5) {
            problems.push({ page: pageNumber, kind: 'horizontal', tag: el.tagName, cls: String(el.className), right: Math.round(r.right - contentLeft) });
          }
          if (r.left < contentLeft - 0.5) {
            problems.push({ page: pageNumber, kind: 'horizontal-left', tag: el.tagName, cls: String(el.className), left: Math.round(r.left - contentLeft) });
          }
        }
        if (['TD', 'TH'].includes(el.tagName) && el.scrollWidth > el.clientWidth + 1) {
          problems.push({ page: pageNumber, kind: 'cell-clip', cls: String(el.className), scrollWidth: el.scrollWidth, clientWidth: el.clientWidth });
        }
        if (el.matches('td.ctr, th.ctr') && cs.textAlign !== 'center') {
          problems.push({ page: pageNumber, kind: 'align-center', cls: String(el.className), textAlign: cs.textAlign });
        }
      }
      Array.from(el.children).forEach((child) => walk(child, insidePositioned || positioned));
    };
    Array.from(page.children).forEach((child) => walk(child, false));
  });

  const tablePages = pages.filter((page) => page.querySelector('table'));
  return {
    pages: pages.length,
    tablePages: tablePages.length,
    headerMissing: tablePages.filter((page) => !page.querySelector('thead th')).length,
    problems,
  };
}"""


def render(data: dict, theme: dict, out_dir: Path) -> dict:
    out_dir = out_dir.resolve()
    layout = theme["layout"]
    footer = require(data, "footer", "data")
    page_specs = require_list(data, "pages", "data")
    total_pages = len(page_specs)

    out_dir.mkdir(parents=True, exist_ok=True)
    pages_dir = out_dir / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)
    for stale in pages_dir.glob("*.png"):
        stale.unlink()

    pages = []
    for index, spec in enumerate(page_specs, start=1):
        page_type = require(spec, "type", "data.pages[]")
        builder = PAGE_BUILDERS.get(page_type)
        if builder is None:
            raise DataError(f"未知页面类型：{page_type}")
        pages.append(builder(spec, footer, index, total_pages))

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(
            viewport={"width": layout["page_width"], "height": layout["page_height"]},
            device_scale_factor=1,
        )
        try:
            html_path = out_dir / "index.html"
            html_path.write_text(
                compose_html(theme, require(data["meta"], "title", "data.meta"), pages),
                encoding="utf-8",
            )
            page.goto(html_path.as_uri())
            page.evaluate("document.fonts.ready")
            page.wait_for_timeout(400)

            for index, element in enumerate(page.query_selector_all(".page"), start=1):
                element.screenshot(path=str(pages_dir / f"{index:02d}.png"))

            validation = page.evaluate(VALIDATE_JS)
            report = {
                "data_pages": total_pages,
                "rendered_pages": validation["pages"],
                "table_pages": validation["tablePages"],
                "table_header_missing": validation["headerMissing"],
                "problems": validation["problems"],
            }
            (out_dir / "validation.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            if validation["pages"] != total_pages:
                raise LayoutError(f"页面数量不符：预期 {total_pages}，实际 {validation['pages']}")
            if validation["headerMissing"]:
                raise LayoutError("存在缺少表头的表格页")
            if validation["problems"]:
                first = validation["problems"][0]
                raise LayoutError(f"版式校验未通过，共 {len(validation['problems'])} 处，首处：{first}")

            pdf_path = out_dir / "deck.pdf"
            page.pdf(
                path=str(pdf_path),
                width=f"{layout['page_width']}px",
                height=f"{layout['page_height']}px",
                print_background=True,
                margin={"top": "0", "bottom": "0", "left": "0", "right": "0"},
                prefer_css_page_size=True,
            )
        finally:
            browser.close()

    return {
        "html": html_path,
        "pdf": pdf_path,
        "pages": pages_dir,
        "validation": report,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="月报阶段 3 渲染器")
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

    try:
        theme = load_theme()
        data = json.loads(args.data.read_text(encoding="utf-8"))
        variant = require(data, "variant", "data")
        out_dir = args.out or (OUT_ROOT / f"month_{variant}")
        result = render(data, theme, out_dir)
    except (DataError, LayoutError, json.JSONDecodeError) as error:
        print(f"失败：{error}", file=sys.stderr)
        return 1

    validation = result["validation"]
    print(f"HTML: {result['html']}")
    print(f"PDF:  {result['pdf']}")
    print(f"PNG:  {result['pages']}")
    print(
        f"校验：共 {validation['rendered_pages']} 页，其中表格页 {validation['table_pages']} 页，"
        "未发现越界、溢出、裁切或居中错误"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
