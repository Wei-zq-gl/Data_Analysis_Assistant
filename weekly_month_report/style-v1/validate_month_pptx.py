# -*- coding: utf-8 -*-
"""PPTX 双端一致性校验：同一份 deck JSON、PPTX 与 PDF 逐项比对。

- 页数：PPTX 页数必须等于 deck JSON 页面数，也等于 PDF 页数；
- 结构：表格页的表格行列数必须匹配；
- 文本：标题、摘要、分析正文、计划说明、培训模块、关键单元格必须出现在 PPTX 中；
- 颜色：表格内的负数环比必须为下跌色。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from pypdf import PdfReader
from pptx import Presentation

ROOT = Path(__file__).resolve().parent
OUT_ROOT = ROOT / "out"
DOWN_HEX = "C0392B"


class VerifyError(RuntimeError):
    """双端校验失败。"""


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


def slide_tables(slide) -> list:
    return [shape.table for shape in slide.shapes if shape.has_table]


def require_texts(texts: list[str], required: list[str], page_label: str) -> list[str]:
    missing = []
    for item in required:
        if not any(item == text or item in text for text in texts):
            missing.append(item)
    return [f"{page_label}: {item}" for item in missing]


def table_values(table) -> list[str]:
    values = []
    for row in table.rows:
        for cell in row.cells:
            values.append(cell.text.strip())
    return values


def page_requirements(page: dict) -> list[str]:
    page_type = page["type"]
    if page_type == "cover":
        meta = require(page, "meta", "cover")
        return [meta["title"], meta["subtitle"], meta["week"], meta["period"]]
    if page_type == "compact":
        table = require(page, "table", "compact")
        required = [require(page, "title", "compact")]
        required.extend(require_list(page, "summary", "compact"))
        required.extend(require_list(page, "analysis", "compact"))
        required.extend(table_values_from_data(table))
        required.append(require(table, "note", "compact.table"))
        return required
    if page_type == "table":
        table = require(page, "table", "table")
        required = [require(page, "title", "table")]
        required.extend(require_list(page, "summary", "table"))
        required.extend(table_values_from_data(table))
        required.extend(require(table, "note", "table.table"))
        for item in require_list(page, "highlights", "table"):
            required.extend([item["label"], item["value"], item["note"]])
        return required
    if page_type == "analysis":
        required = [require(page, "title", "analysis")]
        for step in require_list(page, "steps", "analysis"):
            required.extend([step["heading"], step["body"]])
            required.extend(require_list(step, "bullets", "analysis.steps[]"))
        return required
    if page_type == "daily_plan":
        plan = require(page, "plan", "daily_plan")
        required = [require(plan, "title", "daily_plan.plan")]
        required.extend(require_list(plan, "summary", "daily_plan.plan"))
        required.extend(table_values_from_data(plan))
        required.append(require(plan, "note", "daily_plan.plan"))
        for item in require_list(plan, "highlights", "daily_plan.plan"):
            required.extend([item["label"], item["value"], item["note"]])
        return required
    if page_type == "training":
        training = require(page, "training", "training")
        required = [require(training, "title", "training.training")]
        required.extend(require_list(training, "summary", "training.training"))
        required.extend(table_values_from_data(training))
        required.append(require(training, "note", "training.training"))
        for module in require_list(training, "modules", "training.training"):
            required.extend([module["title"], module["body"]])
        acceptance = require(training, "acceptance", "training.training")
        required.append(acceptance["title"])
        for item in require_list(acceptance, "items", "training.acceptance"):
            required.extend([item["label"], item["value"], item["note"]])
        return required
    if page_type == "custom":
        required = [require(page, "title", "custom")]
        subtitle = page.get("subtitle")
        if subtitle:
            required.append(subtitle)
        for section in require_list(page, "sections", "custom"):
            required.append(require(section, "heading", "custom.sections[]"))
            if "table" in section:
                for row in require_list(section["table"], "rows", "custom.table"):
                    required.extend(row)
            else:
                required.extend(require_list(section, "bullets", "custom.sections[]"))
        return required
    raise VerifyError(f"未知页面类型：{page_type}")


def table_values_from_data(container: dict) -> list[str]:
    values = []
    for row in require_list(container, "rows", "table"):
        for value in row.values():
            if isinstance(value, str):
                values.append(value)
    total = container.get("total")
    if isinstance(total, dict):
        for value in total.values():
            if isinstance(value, str):
                values.append(value)
    return values


EXPECTED_TABLES = {
    "compact": (8, 8),
    "table": (8, 8),
    "daily_plan": (7, 7),
    "training": (4, 8),
}


def check_negative_colors(slide, page_label: str, require_negative: bool) -> list[str]:
    errors = []
    found = 0
    for table in slide_tables(slide):
        for row in table.rows:
            for cell in row.cells:
                for paragraph in cell.text_frame.paragraphs:
                    for run in paragraph.runs:
                        if not run.text.strip().startswith("-"):
                            continue
                        found += 1
                        try:
                            color = str(run.font.color.rgb)
                        except Exception:
                            color = ""
                        if color != DOWN_HEX:
                            errors.append(f"{page_label}: 负数 {run.text!r} 颜色为 {color or '未设置'}，应为 {DOWN_HEX}")
    if require_negative and found == 0:
        errors.append(f"{page_label}: 未找到表格负数环比")
    return errors


def verify(deck: dict, pptx_path: Path, pdf_path: Path) -> dict:
    pages = require_list(deck, "pages", "deck")
    presentation = Presentation(str(pptx_path))
    slides = list(presentation.slides)
    pdf_pages = len(PdfReader(str(pdf_path)).pages)

    errors = []
    if len(slides) != len(pages):
        errors.append(f"PPTX 页数 {len(slides)} 与版面 JSON 页数 {len(pages)} 不一致")
    if pdf_pages != len(slides):
        errors.append(f"PDF 页数 {pdf_pages} 与 PPTX 页数 {len(slides)} 不一致")

    missing = []
    table_checks = []
    negative_checks = []
    for index, page in enumerate(pages):
        page_label = f"第 {index + 1} 页 {page['type']}"
        texts = slide_texts(slides[index]) if index < len(slides) else []
        missing.extend(require_texts(texts, page_requirements(page), page_label))

        if page["type"] == "custom":
            expected_tables = [
                section["table"]
                for section in page["sections"]
                if "table" in section
            ]
            tables = slide_tables(slides[index]) if index < len(slides) else []
            if len(tables) != len(expected_tables):
                errors.append(
                    f"{page_label}: 期望 {len(expected_tables)} 个表格，实际 {len(tables)} 个"
                )
                continue
            for table, data in zip(tables, expected_tables):
                actual = (len(table.rows), len(table.columns))
                expected = (len(data["rows"]) + 1, len(data["columns"]))
                table_checks.append(
                    {"page": page_label, "expected": expected, "actual": actual}
                )
                if actual != expected:
                    errors.append(
                        f"{page_label}: 表格行列 {actual} 与预期 {expected} 不一致"
                    )
            continue

        expected = EXPECTED_TABLES.get(page["type"])
        if expected:
            tables = slide_tables(slides[index]) if index < len(slides) else []
            if len(tables) != 1:
                errors.append(f"{page_label}: 期望 1 个表格，实际 {len(tables)} 个")
                continue
            table = tables[0]
            actual = (len(table.rows), len(table.columns))
            table_checks.append({"page": page_label, "expected": expected, "actual": actual})
            if actual != expected:
                errors.append(f"{page_label}: 表格行列 {actual} 与预期 {expected} 不一致")
            negative_errors = check_negative_colors(
                slides[index],
                page_label,
                require_negative=page["type"] in ("compact", "table", "training"),
            )
            negative_checks.extend(negative_errors)
            errors.extend(negative_errors)

    return {
        "deck_pages": len(pages),
        "pptx_slides": len(slides),
        "pdf_pages": pdf_pages,
        "table_checks": table_checks,
        "negative_checks": negative_checks,
        "missing_texts": missing,
        "errors": errors,
        "pass": not missing and not errors,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PPTX 双端一致性校验")
    parser.add_argument("--deck", type=Path, required=True)
    parser.add_argument("--pptx", type=Path, required=True)
    parser.add_argument("--pdf", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

    try:
        deck = json.loads(args.deck.read_text(encoding="utf-8"))
        result = verify(deck, args.pptx, args.pdf)
    except (VerifyError, json.JSONDecodeError, OSError) as error:
        print(f"失败：{error}", file=sys.stderr)
        return 1

    out_path = args.out or (args.pptx.parent / "validation.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"校验：{out_path}")
    print(
        f"页数：JSON {result['deck_pages']} / PPTX {result['pptx_slides']} / PDF {result['pdf_pages']}"
    )
    print(f"表格检查：{len(result['table_checks'])} 项；负数颜色错误：{len(result['negative_checks'])} 项")
    if result["missing_texts"]:
        print(f"缺失文本 {len(result['missing_texts'])} 项，前 5 项：")
        for item in result["missing_texts"][:5]:
            print(f"  - {item}")
    if result["errors"]:
        print(f"错误 {len(result['errors'])} 项，前 5 项：")
        for item in result["errors"][:5]:
            print(f"  - {item}")
    if result["pass"]:
        print("结论：通过")
        return 0
    print("结论：未通过")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
