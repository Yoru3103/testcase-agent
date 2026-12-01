import argparse
import json
from pathlib import Path

from openai import APIError

from .agent.llm import model_from_env
from .review.cli import register_review_command
from .sandbox.build_case import build_case


def main() -> int:
    parser = argparse.ArgumentParser(prog="testcase-agent")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("llm-smoke", help="测试模型 API 连通性")
    build = commands.add_parser("build-case", help="在 Docker 中构建一条 C 用例")
    build.add_argument("--target", required=True)
    build.add_argument("--sdk-prefix", type=Path, required=True)
    build.add_argument("--source", type=Path, required=True)
    register_review_command(commands)
    args = parser.parse_args()

    handler = getattr(args, "_handler", None)
    if handler is not None:
        return handler(args, parser)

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
