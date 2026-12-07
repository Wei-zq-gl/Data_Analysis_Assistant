# -*- coding: utf-8 -*-
"""生成三套周报风格样张：同一份数据、同一版式骨架、不同主题。"""

from __future__ import annotations

import html
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "out"
DATA = json.loads((ROOT / "data.json").read_text(encoding="utf-8"))

TOTAL_PAGES = 5


def esc(value: object) -> str:
    return html.escape(str(value), quote=True)


BASE_CSS = """
@page { size: 1920px 1080px; margin: 0; }
* { box-sizing: border-box; }
html, body { margin: 0; padding: 0; }
body {
  font-family: var(--font-body);
  color: var(--ink);
  background: var(--bg);
  -webkit-print-color-adjust: exact;
  print-color-adjust: exact;
}
.page {
  position: relative;
  width: 1920px;
  height: 1080px;
  padding: 88px 112px 72px;
  background: var(--bg);
  overflow: hidden;
  break-after: page;
}
.page:last-child { break-after: auto; }
.page-head { display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 40px; }
.kicker { font-size: 20px; font-weight: 600; letter-spacing: .18em; color: var(--muted); }
.title { margin: 0 0 22px; font-size: 62px; line-height: 1.2; font-weight: 700; letter-spacing: -.02em; }
.conclusion { max-width: 1540px; margin: 0 0 44px; font-size: 28px; line-height: 1.65; color: var(--muted); }
.kpi-grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 22px; }
.kpi { padding: 30px 32px 28px; background: var(--surface); border: 1px solid var(--line); border-radius: var(--radius); }
.kpi-label { margin-bottom: 16px; font-size: 22px; color: var(--muted); }
.kpi-value { font: 700 66px/1.05 var(--font-num); letter-spacing: -.02em; font-variant-numeric: tabular-nums; }
.kpi-delta { display: inline-block; margin-top: 16px; font: 600 22px/1 var(--font-num); color: var(--accent); }
.kpi-delta.down { color: var(--down); }
.kpi-note { margin-left: 10px; font-size: 18px; color: var(--muted); }
.highlights { display: grid; grid-template-columns: repeat(3, 1fr); gap: 24px; margin-top: 44px; }
.highlight { padding-top: 18px; border-top: 1px solid var(--line); }
.highlight-index { margin-bottom: 10px; font: 600 18px/1 var(--font-num); color: var(--accent); }
.highlight-text { font-size: 22px; line-height: 1.6; }
.footnote { margin-top: 28px; font-size: 18px; color: var(--muted); }
.page-foot { position: absolute; left: 112px; right: 112px; bottom: 32px; display: flex; justify-content: space-between; font-size: 18px; color: var(--muted); }
.cover { display: flex; flex-direction: column; }
.cover-top { display: flex; justify-content: space-between; align-items: flex-start; }
.cover-week { font: 600 20px/1 var(--font-num); letter-spacing: .08em; color: var(--muted); }
.cover-main { margin-top: 54px; }
.cover-title { font-size: 152px; line-height: 1.04; font-weight: 800; letter-spacing: -.035em; }
.cover-sub { margin-top: 20px; font-size: 40px; color: var(--muted); }
.cover-rule { width: 200px; height: 10px; margin: 48px 0 36px; background: var(--accent); }
.cover-meta { font-size: 24px; line-height: 1.9; color: var(--muted); }
.cover-index { position: absolute; right: 96px; bottom: 96px; letter-spacing: -.06em; }
.table-wrap { margin-top: 4px; }
table { width: 100%; border-collapse: collapse; font-size: 26px; }
th { padding: 16px 20px; font-size: 22px; font-weight: 600; color: var(--muted); text-align: left; border-bottom: 2px solid var(--ink); }
td { padding: 21px 20px; border-bottom: 1px solid var(--line); font-variant-numeric: tabular-nums; }
th.num, td.num { text-align: right; font-family: var(--font-num); }
td.name, th.name { font-weight: 600; }
td.neg { color: var(--down); }
tr.total td { font-weight: 700; border-top: 2px solid var(--ink); border-bottom: none; }
.table-note { margin-top: 24px; font-size: 18px; color: var(--muted); }
.analysis-grid { display: grid; grid-template-columns: 1.55fr 1fr; gap: 64px; }
.analysis-block { padding-bottom: 26px; margin-bottom: 26px; border-bottom: 1px solid var(--line); }
.analysis-block h2 { margin: 0 0 14px; font-size: 30px; line-height: 1.3; }
.analysis-block p { margin: 0 0 16px; font-size: 23px; line-height: 1.7; color: var(--muted); }
.analysis-block ul { margin: 0; padding-left: 22px; }
.analysis-block li { margin-bottom: 8px; font-size: 22px; line-height: 1.65; }
.risk-card { align-self: start; padding: 34px; background: var(--accent-soft); border-left: 6px solid var(--accent); border-radius: var(--radius); }
.risk-card h2 { margin: 0 0 14px; font-size: 28px; }
.risk-card p { margin: 0 0 26px; font-size: 22px; line-height: 1.72; }
.risk-metrics { display: flex; flex-direction: column; gap: 14px; }
.risk-metric { display: flex; justify-content: space-between; align-items: baseline; padding-top: 14px; border-top: 1px solid var(--line); }
.risk-metric span { font-size: 19px; color: var(--muted); }
.risk-metric strong { font: 600 26px/1 var(--font-num); }
.plan { margin-top: 8px; border-top: 2px solid var(--ink); }
.plan-row { display: grid; grid-template-columns: 2.5fr .75fr .7fr .55fr; gap: 20px; align-items: center; padding: 24px 12px; border-bottom: 1px solid var(--line); }
.plan-head { padding: 16px 12px; font-size: 19px; font-weight: 600; letter-spacing: .1em; color: var(--muted); border-bottom: 1px solid var(--line); }
.plan-action { font-size: 25px; line-height: 1.45; font-weight: 600; }
.plan-meta { font: 400 22px/1.4 var(--font-num); color: var(--muted); }
.priority { display: inline-block; padding: 5px 14px; border: 1px solid var(--accent); border-radius: 999px; font-size: 18px; font-weight: 600; color: var(--accent); }
.priority.mid { border-color: var(--muted); color: var(--muted); }
.plan-note { margin-top: 24px; font-size: 18px; color: var(--muted); }
"""

THEMES = [
    {
        "id": "theme-a",
        "name": "A 冷灰蓝",
        "desc": "克制、清爽，适合常规周报与投影",
        "vars": {
            "bg": "#F2F5F9",
            "surface": "#FFFFFF",
            "ink": "#16202C",
            "muted": "#5C6C7E",
            "line": "#D7DFEA",
            "accent": "#2B5FD9",
            "accent-soft": "#E7EEFC",
            "down": "#C0392B",
            "radius": "14px",
            "font-body": '"Microsoft YaHei", "PingFang SC", sans-serif',
            "font-num": '"Segoe UI", "Arial", sans-serif',
        },
        "css": """
.theme-a .page::before { content: ""; position: absolute; top: 0; left: 0; width: 260px; height: 8px; background: var(--accent); }
.theme-a .kpi { border-top: 4px solid var(--accent); }
.theme-a tbody tr:nth-child(even) { background: var(--accent-soft); }
.theme-a .cover-index { font: 800 360px/1 var(--font-num); color: var(--accent-soft); }
""",
    },
    {
        "id": "theme-b",
        "name": "B 暖砖红",
        "desc": "编辑感、暖纸底，适合汇报与传阅",
        "vars": {
            "bg": "#FAF6EF",
            "surface": "#FFFDF9",
            "ink": "#241E1A",
            "muted": "#6E6158",
            "line": "#E2D7C9",
            "accent": "#A23A2D",
            "accent-soft": "#F2E2DD",
            "down": "#8C2F26",
            "radius": "0px",
            "font-body": '"Microsoft YaHei", "PingFang SC", sans-serif',
            "font-num": '"Cambria", "Times New Roman", serif',
        },
        "css": """
.theme-b .page::before { content: ""; position: absolute; left: 0; top: 0; width: 22px; height: 100%; background: var(--accent); }
.theme-b .kpi { border: none; border-top: 2px solid var(--ink); border-radius: 0; background: transparent; padding: 26px 24px 0 0; }
.theme-b .kpi-delta { color: var(--ink); }
.theme-b .kpi-delta.down { color: var(--accent); }
.theme-b tbody tr:nth-child(even) { background: transparent; }
.theme-b .analysis-block h2 { padding-left: 18px; border-left: 4px solid var(--accent); }
.theme-b .risk-card { background: transparent; border-radius: 0; padding: 6px 0 6px 30px; }
.theme-b .priority { border-radius: 0; }
.theme-b .cover-title { font-size: 160px; }
.theme-b .cover-index { top: 150px; right: 110px; font: 700 300px/1 var(--font-num); color: var(--accent-soft); }
""",
    },
    {
        "id": "theme-c",
        "name": "C 黑白红",
        "desc": "强对比、数字优先，适合发布会式汇报",
        "vars": {
            "bg": "#FFFFFF",
            "surface": "#F4F4F4",
            "ink": "#0C0C0C",
            "muted": "#5F5F5F",
            "line": "#D8D8D8",
            "accent": "#E03127",
            "accent-soft": "#FBE7E5",
            "down": "#C0281F",
            "radius": "0px",
            "font-body": '"Microsoft YaHei", "PingFang SC", sans-serif',
            "font-num": '"Segoe UI", "Arial", sans-serif',
        },
        "css": """
.theme-c .page::before { content: ""; position: absolute; top: 0; left: 0; width: 100%; height: 16px; background: var(--ink); }
.theme-c .page::after { content: ""; position: absolute; top: 0; left: 112px; width: 120px; height: 16px; background: var(--accent); }
.theme-c .title { padding-bottom: 14px; }
.theme-c .title::after { content: ""; display: block; width: 128px; height: 8px; margin-top: 16px; background: var(--accent); }
.theme-c .kpi { border: none; border-left: 3px solid var(--ink); border-radius: 0; background: transparent; padding: 8px 0 8px 26px; }
.theme-c .kpi-delta { color: var(--ink); }
.theme-c .kpi-delta.down { color: var(--accent); }
.theme-c .kpi-value { font-size: 84px; font-weight: 800; }
.theme-c thead th { background: var(--ink); color: #FFFFFF; border-bottom: none; padding: 18px 20px; }
.theme-c tbody tr:nth-child(even) { background: #FAFAFA; }
.theme-c .risk-card { border-radius: 0; }
.theme-c .priority { border-radius: 0; }
.theme-c .cover-title { font-size: 180px; }
.theme-c .cover-index { font: 900 330px/1 var(--font-num); color: transparent; -webkit-text-stroke: 2px var(--line); }
""",
    },
]


def page_foot(num: int) -> str:
    return (
        f'<div class="page-foot"><span>{esc(DATA["footer"])}</span>'
        f"<span>{num:02d} / {TOTAL_PAGES:02d}</span></div>"
    )


def page_head(label: str) -> str:
    return f'<div class="page-head"><div class="kicker">{esc(label)}</div></div>'


def cover_page() -> str:
    meta = DATA["meta"]
    issue = str(meta["year_week"]).split("W")[-1]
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
    <div class="cover-meta">{esc(meta["week"])} · {esc(meta["period"])}<br>{esc(meta["owner"])}</div>
  </div>
  <div class="cover-index">{esc(issue)}</div>
  {page_foot(1)}
</section>"""


def overview_page() -> str:
    data = DATA["overview"]
    cards = []
    for item in DATA["kpis"]:
        down = " down" if str(item["delta"]).strip().startswith("-") else ""
        cards.append(
            '<div class="kpi">'
            f'<div class="kpi-label">{esc(item["label"])}</div>'
            f'<div class="kpi-value">{esc(item["value"])}</div>'
            f'<div><span class="kpi-delta{down}">{esc(item["delta"])}</span>'
            f'<span class="kpi-note">{esc(item["note"])}</span></div>'
            "</div>"
        )
    highlights = "".join(
        '<div class="highlight">'
        f'<div class="highlight-index">{index:02d}</div>'
        f'<div class="highlight-text">{esc(text)}</div>'
        "</div>"
        for index, text in enumerate(data.get("highlights", []), start=1)
    )
    return f"""
<section class="page">
  {page_head("本周概览")}
  <h1 class="title">{esc(data["title"])}</h1>
  <p class="conclusion">{esc(data["conclusion"])}</p>
  <div class="kpi-grid">{"".join(cards)}</div>
  <div class="highlights">{"".join(highlights)}</div>
  <div class="footnote">{esc(data["note"])}</div>
  {page_foot(2)}
</section>"""


def table_page() -> str:
    data = DATA["table"]
    head_cells = []
    for col in data["columns"]:
        cls = "num" if col["align"] == "right" else "name"
        head_cells.append(f'<th class="{cls}">{esc(col["label"])}</th>')
    body_rows = []
    for row in data["rows"]:
        cells = []
        for index, col in enumerate(data["columns"]):
            key = col["key"]
            cls = "num" if col["align"] == "right" else "name"
            if index > 0 and str(row[key]).strip().startswith("-"):
                cls += " neg"
            cells.append(f'<td class="{cls}">{esc(row[key])}</td>')
        row_cls = ' class="total"' if row.get("total") else ""
        body_rows.append(f"<tr{row_cls}>{''.join(cells)}</tr>")
    return f"""
<section class="page">
  {page_head("核心数据")}
  <h1 class="title">{esc(data["title"])}</h1>
  <div class="table-wrap">
    <table>
      <thead><tr>{''.join(head_cells)}</tr></thead>
      <tbody>{''.join(body_rows)}</tbody>
    </table>
  </div>
  <div class="table-note">{esc(data["note"])}</div>
  {page_foot(3)}
</section>"""


def analysis_page() -> str:
    data = DATA["analysis"]
    blocks = []
    for section in data["sections"]:
        bullets = "".join(f"<li>{esc(item)}</li>" for item in section["bullets"])
        blocks.append(
            '<div class="analysis-block">'
            f'<h2>{esc(section["heading"])}</h2>'
            f'<p>{esc(section["body"])}</p>'
            f"<ul>{bullets}</ul>"
            "</div>"
        )
    risk = data["risk"]
    metrics = "".join(
        f'<div class="risk-metric"><span>{esc(item["label"])}</span><strong>{esc(item["value"])}</strong></div>'
        for item in risk["metrics"]
    )
    return f"""
<section class="page">
  {page_head("问题分析")}
  <h1 class="title">{esc(data["title"])}</h1>
  <div class="analysis-grid">
    <div>{"".join(blocks)}</div>
    <aside class="risk-card">
      <h2>{esc(risk["title"])}</h2>
      <p>{esc(risk["body"])}</p>
      <div class="risk-metrics">{metrics}</div>
    </aside>
  </div>
  {page_foot(4)}
</section>"""


def plan_page() -> str:
    data = DATA["plan"]
    rows = [
        '<div class="plan-row plan-head">'
        "<div>行动项</div><div>负责人</div><div>截止</div><div>优先级</div>"
        "</div>"
    ]
    for item in data["items"]:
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
  <h1 class="title">{esc(data["title"])}</h1>
  <div class="plan">{"".join(rows)}</div>
  <div class="plan-note">{esc(data["note"])}</div>
  {page_foot(5)}
</section>"""


def theme_vars_css(theme: dict) -> str:
    body = "\n".join(f"  --{key}: {value};" for key, value in theme["vars"].items())
    return f"body.{theme['id']} {{\n{body}\n}}"


def build_html(theme: dict) -> str:
    pages = "".join(
        [cover_page(), overview_page(), table_page(), analysis_page(), plan_page()]
    )
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>{esc(DATA["meta"]["title"])} · {esc(theme["name"])}</title>
<style>
{BASE_CSS}
{theme_vars_css(theme)}
{theme["css"]}
</style>
</head>
<body class="{theme['id']}">
{pages}
</body>
</html>"""


def render_theme(theme: dict) -> dict:
    theme_dir = OUT / theme["id"]
    pages_dir = theme_dir / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)
    html_path = theme_dir / "index.html"
    html_path.write_text(build_html(theme), encoding="utf-8")

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(
            viewport={"width": 1920, "height": 1080}, device_scale_factor=1
        )
        page.goto(html_path.as_uri())
        page.evaluate("document.fonts.ready")
        page.wait_for_timeout(400)
        for index, element in enumerate(page.query_selector_all(".page"), start=1):
            element.screenshot(path=str(pages_dir / f"{index:02d}.png"))
        page.pdf(
            path=str(theme_dir / "deck.pdf"),
            width="1920px",
            height="1080px",
            print_background=True,
            margin={"top": "0", "bottom": "0", "left": "0", "right": "0"},
            prefer_css_page_size=True,
        )
        browser.close()

    return {"id": theme["id"], "html": html_path, "pdf": theme_dir / "deck.pdf"}


def load_font(size: int) -> ImageFont.FreeTypeFont:
    for candidate in (
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/arial.ttf",
    ):
        path = Path(candidate)
        if path.exists():
            return ImageFont.truetype(str(path), size)
    return ImageFont.load_default()


def paste_thumb(canvas: Image.Image, path: Path, box: tuple[int, int], size: tuple[int, int]) -> None:
    image = Image.open(path).convert("RGB").resize(size, Image.LANCZOS)
    canvas.paste(image, box)
    draw = ImageDraw.Draw(canvas)
    draw.rectangle(
        [box[0], box[1], box[0] + size[0] - 1, box[1] + size[1] - 1],
        outline="#DDDDDD",
        width=1,
    )


def make_theme_overview(theme: dict, theme_dir: Path) -> Path:
    thumb_w, thumb_h = 520, 293
    gap, margin = 20, 24
    width = margin * 2 + thumb_w * 2 + gap
    height = 92 + thumb_h * 3 + 16 * 2 + margin
    canvas = Image.new("RGB", (width, height), "#FFFFFF")
    draw = ImageDraw.Draw(canvas)
    draw.text((margin, 22), f"{theme['name']} · 五页样张", fill="#1F2328", font=load_font(28))
    draw.text((margin, 58), theme["desc"], fill="#6B7280", font=load_font(17))

    pages = sorted((theme_dir / "pages").glob("*.png"))
    for index, path in enumerate(pages):
        col, row = index % 2, index // 2
        x = margin + col * (thumb_w + gap)
        y = 92 + row * (thumb_h + 16)
        paste_thumb(canvas, path, (x, y), (thumb_w, thumb_h))

    out_path = theme_dir / "overview.png"
    canvas.save(out_path)
    return out_path


def make_compare_covers() -> Path:
    thumb_w, thumb_h = 560, 315
    gap, margin, top = 20, 24, 84
    width = margin * 2 + thumb_w * 3 + gap * 2
    height = top + thumb_h + margin
    canvas = Image.new("RGB", (width, height), "#FFFFFF")
    draw = ImageDraw.Draw(canvas)
    draw.text((margin, 24), "三套风格封面对比", fill="#1F2328", font=load_font(28))

    for index, theme in enumerate(THEMES):
        x = margin + index * (thumb_w + gap)
        draw.text((x, 58), theme["name"], fill="#374151", font=load_font(18))
        path = OUT / theme["id"] / "pages" / "01.png"
        paste_thumb(canvas, path, (x, top), (thumb_w, thumb_h))

    out_path = OUT / "compare-covers.png"
    canvas.save(out_path)
    return out_path


def make_compare_grid() -> Path:
    thumb_w, thumb_h = 360, 203
    gap, margin = 20, 24
    width = margin * 2 + thumb_w * 3 + gap * 2
    height = 104 + (thumb_h + 12) * 5 + margin
    canvas = Image.new("RGB", (width, height), "#FFFFFF")
    draw = ImageDraw.Draw(canvas)
    draw.text((margin, 24), "三套风格全页对比 · 同一份示例数据", fill="#1F2328", font=load_font(26))

    for index, theme in enumerate(THEMES):
        x = margin + index * (thumb_w + gap)
        draw.text((x + 4, 68), theme["name"], fill="#374151", font=load_font(18))
        for page_index in range(1, TOTAL_PAGES + 1):
            path = OUT / theme["id"] / "pages" / f"{page_index:02d}.png"
            y = 104 + (page_index - 1) * (thumb_h + 12)
            paste_thumb(canvas, path, (x, y), (thumb_w, thumb_h))

    out_path = OUT / "compare-grid.png"
    canvas.save(out_path)
    return out_path


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    results = []
    for theme in THEMES:
        results.append(render_theme(theme))
        print(f"rendered {theme['id']}")

    for theme in THEMES:
        overview = make_theme_overview(theme, OUT / theme["id"])
        print(f"overview {overview}")

    print(f"covers {make_compare_covers()}")
    print(f"grid {make_compare_grid()}")

    for item in results:
        print(f"{item['id']}: {item['html']} | {item['pdf']}")


if __name__ == "__main__":
    main()
