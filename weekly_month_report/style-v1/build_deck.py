# -*- coding: utf-8 -*-
"""周报阶段 3 渲染器：data.json -> HTML / PNG / PDF。

设计要点：
1. 复用 build_samples.py 中已验证的 BASE_CSS 与 A 主题版式，不重写页面结构；
2. 表格按实测行高与行数阈值自动拆页，每页重复表头，口径脚注随每页输出；
3. 渲染完成后用浏览器实测校验：内容越界、文本横向溢出、数字列未右对齐都会直接失败。

用法：
    python build_deck.py                 # 正式渲染 data.json，输出到 out/render
    python build_deck.py --stress 6      # 复制现有行做拆页压力测试，输出到 out/stress
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from build_samples import BASE_CSS, THEMES, esc
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent
DATA_PATH = ROOT / "data.json"
THEME_PATH = ROOT / "theme.json"
RENDER_DIR = ROOT / "out" / "render"
STRESS_DIR = ROOT / "out" / "stress"


class DataError(RuntimeError):
    """数据契约不满足：字段缺失、为空或取值非法。"""


class LayoutError(RuntimeError):
    """渲染结果不满足版式约束：内容越界、溢出或对齐错误。"""


def require(obj: object, key: str, where: str):
    """按契约取字段，缺失或为空直接报错，不做补造。"""
    if not isinstance(obj, dict):
        raise DataError(f"{where} 应为对象，实际为 {type(obj).__name__}")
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
    # 冻结主题必须与样张主题一致，避免两处 token 漂移
    sample = next((item for item in THEMES if item["id"] == theme["id"]), None)
    if sample is None:
        raise DataError(f"theme.json 的 id {theme['id']} 不在 build_samples.THEMES 中")
    if sample["vars"] != theme["vars"]:
        raise DataError("theme.json 的 token 与 build_samples 中的样张主题不一致")
    for key in ("page_width", "page_height", "table_max_rows_per_page"):
        require(theme["layout"], key, "theme.json.layout")
    return theme


def page_foot(footer: str, num: int, total: int) -> str:
    return (
        f'<div class="page-foot"><span>{esc(footer)}</span>'
        f"<span>{num:02d} / {total:02d}</span></div>"
    )


def page_head(label: str) -> str:
    return f'<div class="page-head"><div class="kicker">{esc(label)}</div></div>'


def cover_page(data: dict, footer: str, num: int, total: int) -> str:
    meta = require(data, "meta", "data")
    for key in ("title", "subtitle", "week", "period", "kicker", "year_week"):
        require(meta, key, "data.meta")
    issue = str(meta["year_week"]).split("W")[-1]
    # 部门信息不由数据源提供，缺失时不输出该行，避免补造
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


def overview_page(data: dict, footer: str, num: int, total: int) -> str:
    overview = require(data, "overview", "data")
    for key in ("title", "conclusion", "note", "highlights"):
        require(overview, key, "data.overview")
    highlights = require_list(overview, "highlights", "data.overview")
    for index, text in enumerate(highlights):
        if not isinstance(text, str) or not text.strip():
            raise DataError(f"data.overview.highlights[{index}] 必须是非空字符串")

    cards = []
    kpis = require_list(data, "kpis", "data")
    for index, item in enumerate(kpis):
        where = f"data.kpis[{index}]"
        for key in ("label", "value", "delta", "note"):
            require(item, key, where)
        down = " down" if str(item["delta"]).strip().startswith("-") else ""
        cards.append(
            '<div class="kpi">'
            f'<div class="kpi-label">{esc(item["label"])}</div>'
            f'<div class="kpi-value">{esc(item["value"])}</div>'
            f'<div><span class="kpi-delta{down}">{esc(item["delta"])}</span>'
            f'<span class="kpi-note">{esc(item["note"])}</span></div>'
            "</div>"
        )

    highlight_html = "".join(
        '<div class="highlight">'
        f'<div class="highlight-index">{index:02d}</div>'
        f'<div class="highlight-text">{esc(text)}</div>'
        "</div>"
        for index, text in enumerate(highlights, start=1)
    )
    return f"""
<section class="page">
  {page_head("本周概览")}
  <h1 class="title">{esc(overview["title"])}</h1>
  <p class="conclusion">{esc(overview["conclusion"])}</p>
  <div class="kpi-grid">{"".join(cards)}</div>
  <div class="highlights">{highlight_html}</div>
  <div class="footnote">{esc(overview["note"])}</div>
  {page_foot(footer, num, total)}
</section>"""


def table_columns(data: dict) -> list:
    """校验表格列定义：首列放名称，其余列必须是右对齐的数字列。"""
    table = require(data, "table", "data")
    columns = require_list(table, "columns", "data.table")
    for index, col in enumerate(columns):
        where = f"data.table.columns[{index}]"
        require(col, "label", where)
        require(col, "key", where)
        align = col.get("align", "left")
        if index > 0 and align != "right":
            raise DataError(f"{where} 为数字列，align 必须为 right")
    return columns


def table_rows(data: dict, columns: list) -> list:
    """校验表格行：每个单元格字段必须存在，且为字符串，不补造数字。"""
    table = require(data, "table", "data")
    rows = require_list(table, "rows", "data.table")
    for row_index, row in enumerate(rows):
        for col in columns:
            value = require(row, col["key"], f"data.table.rows[{row_index}]")
            if not isinstance(value, str):
                raise DataError(
                    f"data.table.rows[{row_index}].{col['key']} 必须为字符串"
                )
    return rows


def table_page(
    rows: list,
    columns: list,
    footer: str,
    num: int,
    total: int,
    label: str,
    title: str,
    note: str,
) -> str:
    head_cells = "".join(
        f'<th class="{"num" if col.get("align") == "right" else "name"}">'
        f"{esc(col['label'])}</th>"
        for col in columns
    )
    body_rows = []
    for row in rows:
        cells = []
        for index, col in enumerate(columns):
            key = col["key"]
            css_class = "num" if col.get("align") == "right" else "name"
            if index > 0 and str(row[key]).strip().startswith("-"):
                css_class += " neg"
            cells.append(f'<td class="{css_class}">{esc(row[key])}</td>')
        row_class = ' class="total"' if row.get("total") else ""
        body_rows.append(f"<tr{row_class}>{''.join(cells)}</tr>")
    return f"""
<section class="page">
  {page_head(label)}
  <h1 class="title">{esc(title)}</h1>
  <div class="table-wrap">
    <table>
      <thead><tr>{head_cells}</tr></thead>
      <tbody>{''.join(body_rows)}</tbody>
    </table>
  </div>
  <div class="table-note">{esc(note)}</div>
  {page_foot(footer, num, total)}
</section>"""


def analysis_page(data: dict, footer: str, num: int, total: int) -> str:
    analysis = require(data, "analysis", "data")
    for key in ("title", "sections", "risk"):
        require(analysis, key, "data.analysis")
    sections = require_list(analysis, "sections", "data.analysis")
    blocks = []
    for index, section in enumerate(sections):
        where = f"data.analysis.sections[{index}]"
        for key in ("heading", "body", "bullets"):
            require(section, key, where)
        bullets = require_list(section, "bullets", where)
        for bullet_index, item in enumerate(bullets):
            if not isinstance(item, str) or not item.strip():
                raise DataError(f"{where}.bullets[{bullet_index}] 必须是非空字符串")
        bullet_html = "".join(f"<li>{esc(item)}</li>" for item in bullets)
        blocks.append(
            '<div class="analysis-block">'
            f'<h2>{esc(section["heading"])}</h2>'
            f'<p>{esc(section["body"])}</p>'
            f"<ul>{bullet_html}</ul>"
            "</div>"
        )

    risk = analysis["risk"]
    for key in ("title", "body", "metrics"):
        require(risk, key, "data.analysis.risk")
    metrics = require_list(risk, "metrics", "data.analysis.risk")
    for index, item in enumerate(metrics):
        where = f"data.analysis.risk.metrics[{index}]"
        require(item, "label", where)
        require(item, "value", where)
    metric_html = "".join(
        f'<div class="risk-metric"><span>{esc(item["label"])}</span>'
        f'<strong>{esc(item["value"])}</strong></div>'
        for item in metrics
    )
    return f"""
<section class="page">
  {page_head("问题分析")}
  <h1 class="title">{esc(analysis["title"])}</h1>
  <div class="analysis-grid">
    <div>{"".join(blocks)}</div>
    <aside class="risk-card">
      <h2>{esc(risk["title"])}</h2>
      <p>{esc(risk["body"])}</p>
      <div class="risk-metrics">{metric_html}</div>
    </aside>
  </div>
  {page_foot(footer, num, total)}
</section>"""


def plan_page(data: dict, footer: str, num: int, total: int) -> str:
    plan = require(data, "plan", "data")
    for key in ("title", "items", "note"):
        require(plan, key, "data.plan")
    items = require_list(plan, "items", "data.plan")
    rows = [
        '<div class="plan-row plan-head">'
        "<div>行动项</div><div>负责人</div><div>截止</div><div>优先级</div>"
        "</div>"
    ]
    for index, item in enumerate(items):
        where = f"data.plan.items[{index}]"
        for key in ("action", "owner", "due", "priority"):
            require(item, key, where)
        priority_cls = "priority" + ("" if item["priority"] == "高" else " mid")
        rows.append(
            '<div class="plan-row">'
            f'<div class="plan-action">{esc(item["action"])}</div>'
            f'<div class="plan-meta">{esc(item["owner"])}</div>'
            f'<div class="plan-meta">{esc(item["due"])}</div>'
            f'<div><span class="{priority_cls}">{esc(item["priority"])}</span></div>'
            "</div>"
        )
    return f"""
<section class="page">
  {page_head("下周计划")}
  <h1 class="title">{esc(plan["title"])}</h1>
  <div class="plan">{"".join(rows)}</div>
  <div class="plan-note">{esc(plan["note"])}</div>
  {page_foot(footer, num, total)}
</section>"""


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
</style>
</head>
<body class="{theme['id']}">
{"".join(pages)}
</body>
</html>"""


# 实测表格页各块高度，用于按真实渲染尺寸拆页
MEASURE_JS = """() => {
  const page = document.querySelector('.page');
  const pageStyle = getComputedStyle(page);
  const pageRect = page.getBoundingClientRect();
  const tableRect = document.querySelector('table').getBoundingClientRect();
  const noteEl = document.querySelector('.table-note');
  const noteStyle = getComputedStyle(noteEl);
  const padTop = parseFloat(pageStyle.paddingTop);
  const padBottom = parseFloat(pageStyle.paddingBottom);
  return {
    usable: page.clientHeight - padTop - padBottom,
    offsetTop: tableRect.top - pageRect.top - padTop,
    thead: document.querySelector('thead').getBoundingClientRect().height,
    note: noteEl.getBoundingClientRect().height + parseFloat(noteStyle.marginTop || '0'),
    rows: Array.from(document.querySelectorAll('tbody tr')).map(
      (row) => row.getBoundingClientRect().height
    ),
  };
}"""


# 渲染后校验：内容越界、文本横向溢出、数字列未右对齐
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
      problems.push({
        page: pageNumber,
        kind: 'page-scroll',
        detail: page.scrollHeight + ' > ' + page.clientHeight,
      });
    }

    // 绝对定位节点（页脚、封面水印）连同其子树一起跳过，它们本就落在内容区外
    const walk = (el, insidePositioned) => {
      const cs = getComputedStyle(el);
      if (cs.display === 'none') return;
      const positioned = cs.position === 'absolute' || cs.position === 'fixed';
      if (!insidePositioned && !positioned) {
        const r = el.getBoundingClientRect();
        if (r.width > 0.5 && r.height > 0.5) {
          if (r.bottom > contentBottom + 0.5) {
            problems.push({
              page: pageNumber,
              kind: 'vertical',
              tag: el.tagName,
              cls: String(el.className),
              bottom: Math.round(r.bottom - contentTop),
            });
          }
          if (r.right > contentRight + 0.5) {
            problems.push({
              page: pageNumber,
              kind: 'horizontal',
              tag: el.tagName,
              cls: String(el.className),
              right: Math.round(r.right - contentLeft),
            });
          }
          if (r.left < contentLeft - 0.5) {
            problems.push({
              page: pageNumber,
              kind: 'horizontal-left',
              tag: el.tagName,
              cls: String(el.className),
              left: Math.round(r.left - contentLeft),
            });
          }
        }
        if (['TD', 'TH'].includes(el.tagName) && el.scrollWidth > el.clientWidth + 1) {
          problems.push({
            page: pageNumber,
            kind: 'cell-clip',
            cls: String(el.className),
            scrollWidth: el.scrollWidth,
            clientWidth: el.clientWidth,
          });
        }
        if (el.matches('td.num, th.num') && cs.textAlign !== 'right') {
          problems.push({
            page: pageNumber,
            kind: 'align',
            cls: String(el.className),
            textAlign: cs.textAlign,
          });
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


def plan_table_pages(row_heights: list[float], metrics: dict, layout: dict) -> list[list[int]]:
    """按实测行高与单页行数阈值做贪婪拆页，每页预留表头与脚注高度。"""
    capacity = metrics["usable"] - metrics["offsetTop"] - metrics["thead"] - metrics["note"]
    if capacity <= 0:
        raise LayoutError("标题与表头占位过高，表格没有可用高度")
    limit = int(layout["table_max_rows_per_page"])
    pages: list[list[int]] = []
    index = 0
    while index < len(row_heights):
        picked: list[int] = []
        used = 0.0
        while index < len(row_heights) and len(picked) < limit:
            if used + row_heights[index] > capacity + 0.5:
                break
            picked.append(index)
            used += row_heights[index]
            index += 1
        if not picked:
            raise LayoutError(f"第 {index + 1} 行单行高度超出单页可用空间")
        pages.append(picked)
    return pages


def make_stress_data(data: dict, repeats: int) -> dict:
    """压力测试数据：复制现有行验证拆页，不新增任何数值。"""
    stress = json.loads(json.dumps(data))
    table = require(stress, "table", "data")
    base_rows = [row for row in require_list(table, "rows", "data.table") if not row.get("total")]
    rows = []
    for round_index in range(repeats):
        for row in base_rows:
            copied = dict(row)
            copied["channel"] = f"{row['channel']}·样本{round_index + 1}"
            rows.append(copied)
    table["rows"] = rows
    table["title"] = "压力测试：表格拆页与表头重复"
    table["note"] = "压力测试：复制现有行验证拆页，数值不代表业务数据。"
    stress["footer"] = "压力测试输出 · 非业务数据"
    return stress


def render(data: dict, theme: dict, out_dir: Path) -> dict:
    out_dir = out_dir.resolve()
    layout = theme["layout"]
    footer = require(data, "footer", "data")
    table = require(data, "table", "data")
    table_title = require(table, "title", "data.table")
    table_note = require(table, "note", "data.table")
    columns = table_columns(data)
    rows = table_rows(data, columns)

    out_dir.mkdir(parents=True, exist_ok=True)
    pages_dir = out_dir / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)
    for stale in pages_dir.glob("*.png"):
        stale.unlink()

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(
            viewport={"width": layout["page_width"], "height": layout["page_height"]},
            device_scale_factor=1,
        )
        try:
            # 第一次：整表放在一页里，实测行高与固定块高度
            probe_page = table_page(
                rows, columns, footer, 1, 1, "核心数据", table_title, table_note
            )
            page.set_content(compose_html(theme, "probe", [probe_page]))
            page.evaluate("document.fonts.ready")
            page.wait_for_timeout(300)
            metrics = page.evaluate(MEASURE_JS)
            if len(metrics["rows"]) != len(rows):
                raise LayoutError("实测行数与数据行数不一致")

            # 第二次：按实测结果拆页，每页重复表头
            groups = plan_table_pages(metrics["rows"], metrics, layout)
            has_analysis = "analysis" in data
            has_plan = "plan" in data
            total_pages = 2 + len(groups) + int(has_analysis) + int(has_plan)
            pages = [cover_page(data, footer, 1, total_pages), overview_page(data, footer, 2, total_pages)]
            for part_index, group in enumerate(groups, start=1):
                if len(groups) == 1:
                    label = "核心数据"
                    title = table_title
                else:
                    label = f"核心数据 {part_index}/{len(groups)}"
                    title = table_title if part_index == 1 else f"{table_title}（续）"
                pages.append(
                    table_page(
                        [rows[i] for i in group],
                        columns,
                        footer,
                        2 + part_index,
                        total_pages,
                        label,
                        title,
                        table_note,
                    )
                )
            next_number = 3 + len(groups)
            if has_analysis:
                pages.append(analysis_page(data, footer, next_number, total_pages))
                next_number += 1
            if has_plan:
                pages.append(plan_page(data, footer, next_number, total_pages))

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
                raise LayoutError(
                    f"页面数量不符：预期 {total_pages}，实际 {validation['pages']}"
                )
            if validation["headerMissing"]:
                raise LayoutError("存在缺少表头的表格页")
            if validation["problems"]:
                first = validation["problems"][0]
                raise LayoutError(
                    f"版式校验未通过，共 {len(validation['problems'])} 处，首处：{first}"
                )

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
    parser = argparse.ArgumentParser(description="周报阶段 3 渲染器")
    parser.add_argument("--data", type=Path, default=DATA_PATH)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument(
        "--stress", type=int, default=0, help="复制现有行做拆页压力测试，参数为复制轮数"
    )
    args = parser.parse_args(argv)

    try:
        theme = load_theme()
        data = json.loads(args.data.read_text(encoding="utf-8"))
        if args.stress > 0:
            data = make_stress_data(data, args.stress)
            out_dir = args.out or STRESS_DIR
        else:
            out_dir = args.out or RENDER_DIR
        result = render(data, theme, out_dir)
    except (DataError, LayoutError) as error:
        print(f"失败：{error}", file=sys.stderr)
        return 1

    validation = result["validation"]
    print(f"HTML: {result['html']}")
    print(f"PDF:  {result['pdf']}")
    print(f"PNG:  {result['pages']}")
    print(
        f"校验：共 {validation['rendered_pages']} 页，其中表格页 {validation['table_pages']} 页，"
        f"未发现越界、溢出或对齐问题"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
