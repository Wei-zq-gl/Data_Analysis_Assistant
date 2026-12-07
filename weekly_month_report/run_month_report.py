# -*- coding: utf-8 -*-
"""月报一键生成：快照 -> 分析 JSON -> 紧凑版面 JSON -> PPTX -> HTML/PDF -> 校验。

- 复用 pipeline 与 style-v1 的既有脚本，只做顺序编排，不复制计算与渲染逻辑；
- 只生成紧凑版（4 页），不生成分页版；
- 所有产物统一写到 --out-dir，便于调用方使用独立工作目录，避免并发覆盖；
- 任一步失败立即停止，退出码沿用该步结果。
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from page_plan import PlanError, apply_plan, load_plan

ROOT = Path(__file__).resolve().parent
PIPELINE_DIR = ROOT / "pipeline"
STYLE_DIR = ROOT / "style-v1"
PIPELINE_OUT = PIPELINE_DIR / "out"


def run(step: str, script: Path, *args: str) -> None:
    command = [sys.executable, str(script), *args]
    print(f"\n[{step}] {script.name} {' '.join(args)}", flush=True)
    result = subprocess.run(command, cwd=ROOT)
    if result.returncode != 0:
        raise SystemExit(f"{step}失败，退出码 {result.returncode}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="月报一键生成")
    parser.add_argument("--snapshot", type=Path, required=True, help="月快照 JSON")
    parser.add_argument("--out-dir", type=Path, default=PIPELINE_OUT, help="产物输出目录")
    parser.add_argument("--page-plan", type=Path, default=None, help="页面修改计划 JSON")
    args = parser.parse_args(argv)

    snapshot_path = args.snapshot.resolve()
    if not snapshot_path.exists():
        raise SystemExit(f"快照不存在：{snapshot_path}")
    period = json.loads(snapshot_path.read_text(encoding="utf-8"))["period"]
    start, end = period["start"], period["end"]

    out_dir = args.out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    report_path = out_dir / f"month_report_{start}_{end}.json"
    deck_path = out_dir / f"month_deck_compact_{start}_{end}.json"
    pptx_path = out_dir / "month_pptx_compact" / "deck.pptx"
    deck_out = out_dir / "month_compact"

    run(
        "生成分析数据",
        PIPELINE_DIR / "build_month_report.py",
        "--snapshot",
        str(snapshot_path),
        "--out",
        str(report_path),
    )
    run("生成版面数据", PIPELINE_DIR / "compose_month.py", "--report", str(report_path), "--out-dir", str(out_dir))
    if args.page_plan is not None:
        try:
            deck = apply_plan(
                json.loads(deck_path.read_text(encoding="utf-8")),
                load_plan(args.page_plan),
            )
        except (PlanError, json.JSONDecodeError) as error:
            raise SystemExit(f"页面修改计划不合法：{error}")
        deck_path.write_text(json.dumps(deck, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n[应用页面修改] {args.page_plan}", flush=True)
    run("生成 PPTX", STYLE_DIR / "build_month_pptx.py", "--data", str(deck_path), "--out", str(pptx_path))
    run("生成 HTML/PDF", STYLE_DIR / "build_month_deck.py", "--data", str(deck_path), "--out", str(deck_out))
    run(
        "校验 PPTX",
        STYLE_DIR / "validate_month_pptx.py",
        "--deck",
        str(deck_path),
        "--pptx",
        str(pptx_path),
        "--pdf",
        str(deck_out / "deck.pdf"),
    )

    print("\n完成：")
    print(f"  版面 JSON  {deck_path}")
    print(f"  PPTX       {pptx_path}")
    print(f"  HTML       {deck_out / 'index.html'}")
    print(f"  PDF        {deck_out / 'deck.pdf'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
