# -*- coding: utf-8 -*-
"""周报 4 页 PPTX 校验：版面容、表格结构、关键文本、负数颜色。

- 页数与页面类型必须与 week_deck_compact JSON 一致；
- 表格行列、表头、单元格内容必须与版面 JSON 完全一致；
- 表头必须黑底白字，负数必须使用 C 主题下跌色；
- 不依赖 HTML/PDF，直接校验 PPTX 与版面数据。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from pptx import Presentation

ROOT = Path(__file__).resolve().parent
OUT_ROOT = ROOT / "out"
DOWN_HEX = "C0281F"
INK_HEX = "0C0C0C"
WHITE_HEX = "FFFFFF"


class VerifyError(RuntimeError):
    """周报 PPTX 校验失败。"""


def require(obj: object, key: str, where: str):
    if not isinstance(obj, dict) or key not in obj:
        raise VerifyError(f"{where} 缺少字段 {key}")
    return obj[key]


def require_list(obj: object, key: str, where: str) -> list:
    value = require(obj, key, where)
    if not isinstance(value, list) or not value:
        raise VerifyError(f"{where}.{key} 必须是非空数组")
    return value


def slide_texts(slide) -> list[str]:
    texts = []
    for shape in slide.shapes:
        if shape.has_text_frame:
            text = shape.text_frame.text.strip()
            if text:
                texts.append(text)
        if shape.has_table:
            for row in shape.table.rows:
                for cell in row.cells:
                    text = cell.text.strip()
                    if text:
                        texts.append(text)
    return texts


def require_texts(texts: list[str], required: list[str], page_label: str) -> list[str]:
    missing = []
    for item in required:
        if not any(item == text or item in text for text in texts):
            missing.append(item)
    return [f"{page_label}: 缺少文本 {item}" for item in missing]


def cell_color(cell) -> str | None:
    try:
        value = cell.text_frame.paragraphs[0].runs[0].font.color.rgb
    except IndexError:
        return None
    return str(value) if value is not None else None


def cell_fill(cell) -> str | None:
    try:
        value = cell.fill.fore_color.rgb
    except Exception:
        return None
    return str(value) if value is not None else None


def check_table(table, header: list[str], rows: list[list[str]], label: str) -> list[str]:
    errors = []
    if len(table.columns) != len(header):
        errors.append(f"{label}: 列数 {len(table.columns)}，期望 {len(header)}")
    if len(table.rows) != len(rows) + 1:
        errors.append(f"{label}: 行数 {len(table.rows)}，期望 {len(rows) + 1}")
    if errors:
        return errors

    for column_index, expected in enumerate(header):
        cell = table.cell(0, column_index)
        if cell.text.strip() != expected:
            errors.append(f"{label}: 表头第 {column_index + 1} 列为 {cell.text.strip()}，期望 {expected}")
        if cell_fill(cell) != INK_HEX:
            errors.append(f"{label}: 表头第 {column_index + 1} 列底色为 {cell_fill(cell)}，期望 {INK_HEX}")
        if cell_color(cell) != WHITE_HEX:
            errors.append(f"{label}: 表头第 {column_index + 1} 列字色为 {cell_color(cell)}，期望 {WHITE_HEX}")

    for row_index, row in enumerate(rows, start=1):
        for column_index, expected in enumerate(row):
            cell = table.cell(row_index, column_index)
            if cell.text.strip() != expected:
                errors.append(
                    f"{label}: 第 {row_index + 1} 行第 {column_index + 1} 列为 {cell.text.strip()}，期望 {expected}"
                )
            if str(expected).startswith("-") and cell_color(cell) != DOWN_HEX:
                errors.append(f"{label}: 负数 {expected} 颜色为 {cell_color(cell)}，期望 {DOWN_HEX}")
    return errors


def expected_compact(page: dict) -> tuple[list[str], list[list[str]]]:
    table = require(page, "table", "compact")
    columns = require_list(table, "columns", "compact.table")
    rows = require_list(table, "rows", "compact.table")
    header = [column["label"] for column in columns]
    body = [[row[column["key"]] for column in columns] for row in rows]
    return header, body


def expected_daily_plan(page: dict) -> tuple[list[str], list[list[str]]]:
    plan = require(page, "plan", "daily_plan")
    columns = require_list(plan, "columns", "daily_plan.plan")
    rows = require_list(plan, "rows", "daily_plan.plan")
    total = require(plan, "total", "daily_plan.plan")
    keys = ("date", "kind", "weight", "need", "cumulative", "rate", "remaining")
    body = [[row[key] for key in keys] for row in rows]
    body.append([total[key] for key in keys])
    return columns, body


def expected_training(page: dict) -> tuple[list[str], list[list[str]]]:
    training = require(page, "training", "training")
    columns = require_list(training, "columns", "training.training")
    rows = require_list(training, "rows", "training.training")
    keys = ("employee_id", "recovery_rate", "wow_pp", "large_rate", "large_share", "mid_rate", "small_rate", "focus")
    body = [[row[key] for key in keys] for row in rows]
    return columns, body


def validate(data: dict, pptx_path: Path) -> dict:
    errors = []
    if require(data, "kind", "data") != "week_deck_data":
        raise VerifyError("版面数据不是 week_deck_data")
    pages = require_list(data, "pages", "data")
    presentation = Presentation(pptx_path)
    slides = list(presentation.slides)
    if len(slides) != len(pages):
        errors.append(f"页数：PPTX 为 {len(slides)} 页，期望 {len(pages)} 页")

    expected_types = [require(page, "type", "data.pages[]") for page in pages]
    standard_tables = sum(
        1 for page in pages if page["type"] in ("compact", "daily_plan", "training")
    )

    if len(slides) >= 1:
        errors.extend(
            require_texts(
                slide_texts(slides[0]),
                [
                    data["meta"]["title"],
                    data["meta"]["subtitle"],
                    data["meta"]["week"],
                    data["meta"]["period"],
                    data["meta"]["kicker"],
                    data["meta"]["year_week"],
                ],
                "封面",
            )
        )

    table_index = 0
    for page_index, page in enumerate(pages):
        page_type = page["type"]
        if page_index >= len(slides):
            continue
        slide = slides[page_index]
        label = f"第 {page_index + 1} 页 {page_type}"
        if page_type == "cover":
            continue
        if page_type == "custom":
            tables = [shape.table for shape in slide.shapes if shape.has_table]
            expected_tables = [
                (section["table"]["columns"], section["table"]["rows"])
                for section in page["sections"]
                if "table" in section
            ]
            required = [page["title"]]
            if page.get("subtitle"):
                required.append(page["subtitle"])
            for section in page["sections"]:
                required.append(section["heading"])
                if "table" in section:
                    for row in section["table"]["rows"]:
                        required.extend(row)
                else:
                    required.extend(section["bullets"])
            errors.extend(require_texts(slide_texts(slide), required, label))
            if len(tables) != len(expected_tables):
                errors.append(
                    f"{label}: 表格数量为 {len(tables)}，期望 {len(expected_tables)}"
                )
                continue
            for table, (header, rows) in zip(tables, expected_tables):
                errors.extend(check_table(table, header, rows, label))
            continue
        tables = [shape.table for shape in slide.shapes if shape.has_table]
        if len(tables) != 1:
            errors.append(f"{label}: 表格数量为 {len(tables)}，期望 1")
            continue
        table = tables[0]
        table_index += 1
        if page_type == "compact":
            header, body = expected_compact(page)
            texts = require_texts(
                slide_texts(slide),
                [page["title"], *page["summary"], *page["analysis"], page["table"]["note"]],
                label,
            )
        elif page_type == "daily_plan":
            header, body = expected_daily_plan(page)
            plan = page["plan"]
            required = [plan["title"], *plan["summary"], plan["note"]]
            for item in plan["highlights"]:
                required.extend([item["label"], item["value"], item["note"]])
            texts = require_texts(slide_texts(slide), required, label)
        elif page_type == "training":
            header, body = expected_training(page)
            training = page["training"]
            required = [training["title"], *training["summary"], training["note"], training["acceptance"]["title"]]
            for module in training["modules"]:
                required.extend([module["title"], module["body"]])
            for item in training["acceptance"]["items"]:
                required.extend([item["label"], item["value"], item["note"]])
            texts = require_texts(slide_texts(slide), required, label)
        else:
            errors.append(f"{label}: 未知页面类型")
            continue
        errors.extend(texts)
        errors.extend(check_table(table, header, body, label))

    if table_index != standard_tables:
        errors.append(f"表格页数量为 {table_index}，期望 {standard_tables}")

    return {
        "pass": not errors,
        "errors": errors,
        "stats": {
            "slides": len(slides),
            "expected_slides": len(pages),
            "table_pages": table_index,
            "page_types": expected_types,
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="周报 4 页 PPTX 校验")
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--pptx", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

    try:
        data = json.loads(args.data.read_text(encoding="utf-8"))
        result = validate(data, args.pptx)
    except (VerifyError, json.JSONDecodeError, FileNotFoundError) as error:
        print(f"失败：{error}", file=sys.stderr)
        return 1

    out_path = args.out or (args.pptx.parent / "validation.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    if not result["pass"]:
        print(f"失败：{len(result['errors'])} 项", file=sys.stderr)
        for item in result["errors"]:
            print(f"- {item}", file=sys.stderr)
        return 1
    stats = result["stats"]
    print(f"通过：{stats['slides']} 页，表格页 {stats['table_pages']} 页")
    print(f"校验：{out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
