import argparse
import json
from pathlib import Path

from openai import APIError

from .agent.llm import model_from_env
from .sandbox.build_case import build_case


def main() -> int:
    parser = argparse.ArgumentParser(prog="testcase-agent")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("llm-smoke", help="测试模型 API 连通性")
    build = commands.add_parser("build-case", help="在 Docker 中构建一条 C 用例")
    build.add_argument("--target", required=True)
    build.add_argument("--sdk-prefix", type=Path, required=True)
    build.add_argument("--source", type=Path, required=True)
    review = commands.add_parser("review", help="审查 C 源码／文本补丁并归档证据")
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
    args = parser.parse_args()

    if args.command == "review":
        from .review.models import ReviewRequest
        from .review.runner import run_review, safe_error

        options = vars(args).copy()
        options.pop("command")
        output_root = options.pop("output_root")
        try:
            request = ReviewRequest.model_validate(options)
            report, directory = run_review(request, output_root)
        except (OSError, ValueError) as exc:
            parser.exit(1, f"审查入口错误：{safe_error(exc)}\n")
        print(json.dumps({"run_status": report.run_status, "mode": report.mode,
                          "findings": len(report.findings),
                          "diagnostics": sum(len(tool.diagnostics) for tool in report.coverage.tools_executed),
                          "report": str(directory / "report.json"),
                          "readable_report": str(directory / "report.md")}, ensure_ascii=False, indent=2))
        return {"completed": 0, "partial": 2, "failed": 1}[report.run_status]

    if args.command == "build-case":
        try:
            result = build_case(
                Path.cwd(), args.target, args.sdk_prefix, args.source
            )
        except (KeyError, OSError, ValueError) as exc:
            parser.exit(2, f"构建入口错误：{exc}\n")

        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["status"] == "built" else 1

    try:
        reply = model_from_env().complete(
            "这是一条模型 API 联通测试。",
            "请用一句话确认你已收到请求。",
            max_tokens=128,
        )
    except (KeyError, ValueError, RuntimeError) as exc:
        parser.exit(1, f"模型联通测试失败：{exc}\n")
    except APIError as exc:
        status = getattr(exc, "status_code", None)
        detail = f"（HTTP {status}）" if status is not None else ""
        parser.exit(1, f"模型请求失败：{type(exc).__name__}{detail}\n")

    print("TESTCASE_AGENT_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
