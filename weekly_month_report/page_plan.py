# -*- coding: utf-8 -*-
"""报告页面修改计划：校验模型给出的计划，并应用到周报/月报版面 JSON。

- 模型只决定改哪些页面、写什么文案，页面结构与字段白名单由这里统一约束；
- 新增页面统一使用 custom 类型，追加在报告末尾；
- 修改页面只允许改动既有页面的标题、摘要、分析与说明文字。
"""

from __future__ import annotations

import json
from pathlib import Path

MAX_ADD_PAGES = 2
MAX_UPDATE_PAGES = 3
MAX_SECTIONS = 3
MAX_BULLETS = 5
MAX_TABLE_COLUMNS = 5
MAX_TABLE_ROWS = 5
BULLET_CHARS = 60
CELL_CHARS = 30
TITLE_CHARS = 60
PARAGRAPH_CHARS = 200
NOTE_CHARS = 300

PAGE_LABELS = {
    "cover": "封面",
    "compact": "同页紧凑页",
    "daily_plan": "逐日追赶页",
    "training": "培训计划页",
    "analysis": "月度收官页",
    "table": "业绩表格页",
    "custom": "自定义页面",
}

# 允许模型修改的字段：字段名 -> (页面内路径, 中文名)
FIELD_PATHS = {
    "compact": {
        "title": (("title",), "标题"),
        "summary": (("summary",), "摘要"),
        "analysis": (("analysis",), "分析"),
    },
    "daily_plan": {
        "title": (("plan", "title"), "标题"),
        "summary": (("plan", "summary"), "摘要"),
        "note": (("plan", "note"), "说明"),
    },
    "training": {
        "title": (("training", "title"), "标题"),
        "summary": (("training", "summary"), "摘要"),
        "note": (("training", "note"), "说明"),
    },
    "analysis": {
        "title": (("title",), "标题"),
    },
}


class PlanError(RuntimeError):
    """页面修改计划不合法。"""


def _as_text(value: object, where: str, limit: int) -> str:
    text = value.strip() if isinstance(value, str) else str(value).strip()
    if not text:
        raise PlanError(f"{where} 不能为空")
    if len(text) > limit:
        raise PlanError(f"{where} 超过 {limit} 字")
    return text


def _as_paragraphs(value: object, where: str, limit: int) -> list[str]:
    if not isinstance(value, list) or not value:
        raise PlanError(f"{where} 必须是非空数组")
    if len(value) > 4:
        raise PlanError(f"{where} 最多 4 段")
    return [
        _as_text(item, f"{where}[{index}]", limit) for index, item in enumerate(value)
    ]


def _check_table(table: object, where: str) -> dict:
    if not isinstance(table, dict):
        raise PlanError(f"{where} 应为对象")
    columns = table.get("columns")
    if not isinstance(columns, list) or not 2 <= len(columns) <= MAX_TABLE_COLUMNS:
        raise PlanError(f"{where}.columns 需要 2 到 {MAX_TABLE_COLUMNS} 列")
    headers = [
        _as_text(column, f"{where}.columns[{index}]", 20)
        for index, column in enumerate(columns)
    ]
    rows = table.get("rows")
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_TABLE_ROWS:
        raise PlanError(f"{where}.rows 需要 1 到 {MAX_TABLE_ROWS} 行")
    body = []
    for row_index, row in enumerate(rows):
        if not isinstance(row, list) or len(row) != len(headers):
            raise PlanError(f"{where}.rows[{row_index}] 列数与表头不一致")
        body.append(
            [
                _as_text(cell, f"{where}.rows[{row_index}][{col_index}]", CELL_CHARS)
                for col_index, cell in enumerate(row)
            ]
        )
    return {"columns": headers, "rows": body}


def _check_sections(sections: object, where: str) -> list[dict]:
    if not isinstance(sections, list) or not 1 <= len(sections) <= MAX_SECTIONS:
        raise PlanError(f"{where} 需要 1 到 {MAX_SECTIONS} 个章节")
    result = []
    for index, section in enumerate(sections):
        if not isinstance(section, dict):
            raise PlanError(f"{where}[{index}] 应为对象")
        heading = _as_text(section.get("heading"), f"{where}[{index}].heading", TITLE_CHARS)
        has_bullets = "bullets" in section
        has_table = "table" in section
        if has_bullets == has_table:
            raise PlanError(f"{where}[{index}] 只能包含 bullets 或 table 之一")
        if has_table:
            result.append(
                {
                    "heading": heading,
                    "table": _check_table(section["table"], f"{where}[{index}].table"),
                }
            )
            continue
        bullets = section["bullets"]
        if not isinstance(bullets, list) or not 1 <= len(bullets) <= MAX_BULLETS:
            raise PlanError(f"{where}[{index}].bullets 需要 1 到 {MAX_BULLETS} 条")
        result.append(
            {
                "heading": heading,
                "bullets": [
                    _as_text(item, f"{where}[{index}].bullets[{item_index}]", BULLET_CHARS)
                    for item_index, item in enumerate(bullets)
                ],
            }
        )
    return result


def _check_add(items: object) -> list[dict]:
    if not isinstance(items, list):
        raise PlanError("add 必须是数组")
    if len(items) > MAX_ADD_PAGES:
        raise PlanError(f"add 最多 {MAX_ADD_PAGES} 页")
    pages = []
    for index, item in enumerate(items):
        where = f"add[{index}]"
        if not isinstance(item, dict):
            raise PlanError(f"{where} 应为对象")
        page = {
            "title": _as_text(item.get("title"), f"{where}.title", TITLE_CHARS),
            "sections": _check_sections(item.get("sections"), f"{where}.sections"),
        }
        subtitle = item.get("subtitle")
        if subtitle:
            page["subtitle"] = _as_text(subtitle, f"{where}.subtitle", TITLE_CHARS)
        pages.append(page)
    return pages


def _check_update(items: object, deck: dict) -> list[dict]:
    if not isinstance(items, list):
        raise PlanError("update 必须是数组")
    if len(items) > MAX_UPDATE_PAGES:
        raise PlanError(f"update 最多 {MAX_UPDATE_PAGES} 项")
    existing = {page.get("type") for page in deck.get("pages", [])}
    result = []
    for index, item in enumerate(items):
        where = f"update[{index}]"
        if not isinstance(item, dict):
            raise PlanError(f"{where} 应为对象")
        page_type = str(item.get("page") or "").strip()
        allowed = FIELD_PATHS.get(page_type)
        if allowed is None or page_type not in existing:
            raise PlanError(f"{where}.page 不是本报告可修改的页面：{page_type or '空'}")
        fields = item.get("fields")
        if not isinstance(fields, dict) or not fields:
            raise PlanError(f"{where}.fields 必须是非空对象")
        normalized = {}
        for field, value in fields.items():
            if field not in allowed:
                names = "、".join(allowed)
                raise PlanError(f"{where}.fields 不支持字段 {field}，可用：{names}")
            if field == "title":
                limit = TITLE_CHARS
            elif field == "note":
                limit = NOTE_CHARS
            else:
                limit = PARAGRAPH_CHARS
            if isinstance(value, list):
                normalized[field] = _as_paragraphs(value, f"{where}.fields.{field}", limit)
            else:
                normalized[field] = _as_text(value, f"{where}.fields.{field}", limit)
        result.append({"page": page_type, "fields": normalized})
    return result


def validate_plan(plan: object, deck: dict) -> dict:
    """校验并规范化页面修改计划，不合法时抛出 PlanError"""
    if not isinstance(plan, dict):
        raise PlanError("修改计划应为 JSON 对象")
    add = _check_add(plan.get("add") or [])
    update = _check_update(plan.get("update") or [], deck)
    if not add and not update:
        raise PlanError("没有识别到页面修改内容")
    return {"add": add, "update": update}


def apply_plan(deck: dict, plan: object) -> dict:
    """把计划应用到版面 JSON：替换既有页面字段，末尾追加 custom 页面"""
    normalized = validate_plan(plan, deck)
    pages = deck.setdefault("pages", [])
    for item in normalized["update"]:
        page = next(page for page in pages if page.get("type") == item["page"])
        for field, value in item["fields"].items():
            path, _ = FIELD_PATHS[item["page"]][field]
            node = page
            for key in path[:-1]:
                node = node[key]
            node[path[-1]] = value
    for spec in normalized["add"]:
        page = {"type": "custom", "title": spec["title"], "sections": spec["sections"]}
        if "subtitle" in spec:
            page["subtitle"] = spec["subtitle"]
        pages.append(page)
    return deck


def describe_plan(plan: dict) -> str:
    """生成给用户确认的方案预览"""
    lines = []
    if plan.get("update"):
        lines.append("将修改：")
        for item in plan["update"]:
            labels = "、".join(
                FIELD_PATHS[item["page"]][field][1] for field in item["fields"]
            )
            lines.append(f"- {PAGE_LABELS.get(item['page'], item['page'])}：{labels}")
    if plan.get("add"):
        lines.append("将新增（追加在报告末尾）：")
        for spec in plan["add"]:
            tables = sum(1 for section in spec["sections"] if "table" in section)
            detail = f"{len(spec['sections'])} 个章节"
            if tables:
                detail += f"，其中 {tables} 个表格"
            lines.append(f"- 《{spec['title']}》：{detail}")
    return "\n".join(lines)


def page_title(page: dict) -> str:
    page_type = page.get("type")
    if page_type == "cover":
        return (page.get("meta") or {}).get("title", "")
    if page_type == "daily_plan":
        return (page.get("plan") or {}).get("title", "")
    if page_type == "training":
        return (page.get("training") or {}).get("title", "")
    return page.get("title", "")


def deck_catalog(deck: dict) -> tuple[str, str]:
    """返回（现有页面说明, 可修改字段说明），供提示词使用"""
    pages = deck.get("pages", [])
    page_lines = [
        f"{index}. {page.get('type')}（{PAGE_LABELS.get(page.get('type'), page.get('type'))}）："
        f"{page_title(page)}"
        for index, page in enumerate(pages, start=1)
    ]
    field_lines = []
    for page in pages:
        page_type = page.get("type")
        allowed = FIELD_PATHS.get(page_type)
        if not allowed:
            continue
        names = "、".join(f"{field}（{label}）" for field, (_, label) in allowed.items())
        field_lines.append(
            f"- {PAGE_LABELS.get(page_type, page_type)}（{page_type}）：{names}"
        )
    return "\n".join(page_lines), "\n".join(field_lines) or "（没有可修改的既有页面）"


def load_plan(path: Path | str) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))
