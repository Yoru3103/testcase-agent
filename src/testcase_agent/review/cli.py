from __future__ import annotations

import argparse
import json
from pathlib import Path


def register_review_command(subparsers: argparse._SubParsersAction) -> argparse.ArgumentParser:
    review = subparsers.add_parser("review", help="审查 C 源码／文本补丁并归档证据")
    review.add_argument("--source-root", required=True)
    review.add_argument("--paths", nargs="+", default=["."])
    review.add_argument("--docs", nargs="*", default=[])
    review.add_argument("--diff-file")
    review.add_argument("--head-manifest", help="修改后路径到 SHA-256 的 JSON 对象")
    review.add_argument("--model-profile")
    review.add_argument("--guides")
    review.add_argument("--suppressions")
    review.add_argument("--analysis-config")
    review.add_argument("--static-check", choices=["off", "auto", "required"], default="off")
    review.add_argument("--static-only", action="store_true")
    review.add_argument("--output-root", type=Path, default=Path("output"))
    review.add_argument("--max-units", type=int, default=100)
    review.add_argument("--max-context-bytes", type=int, default=24000)
    review.add_argument("--max-output-tokens", type=int, default=2048)
    review.add_argument("--format-retries", type=int, default=1)
    review.add_argument("--task-budget-sec", type=float, default=600)
    review.add_argument("--task-token-budget", type=int, default=200000)
    review.set_defaults(_handler=run_review_command)
    return review


def run_review_command(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    from .models import ReviewRequest
    from .runner import run_review, safe_error

    options = vars(args).copy()
    options.pop("command", None)
    options.pop("_handler", None)
    output_root = options.pop("output_root")
    try:
        request = ReviewRequest.model_validate(options)
        report, directory = run_review(request, output_root)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"审查入口错误：{safe_error(exc)}\n")
    print(
        json.dumps(
            {
                "run_status": report.run_status,
                "mode": report.mode,
                "findings": len(report.findings),
                "diagnostics": sum(
                    len(tool.diagnostics) for tool in report.coverage.tools_executed
                ),
                "report": str(directory / "report.json"),
                "readable_report": str(directory / "report.md"),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return {"completed": 0, "partial": 2, "failed": 1}[report.run_status]
