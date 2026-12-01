import argparse
import json
from pathlib import Path
from zipfile import BadZipFile

from openai import APIError

from .agent.llm import model_from_env
from.sandbox.build_case import build_case
from.testcase.workflow import run_case
from .ingest.excel import import_cases


def main() -> int:
    parser = argparse.ArgumentParser(prog="testcase-agent")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("llm-smoke", help="测试模型 API 连通性")

    ## 构建项目
    build = commands.add_parser("build-case", help="在 Docker 中构建一条 C 用例")
    build.add_argument("--target", required=True)
    build.add_argument("--sdk-prefix", type=Path, required=True)
    build.add_argument("--source", type=Path, required=True)

    ## 调用模型生成代码
    run = commands.add_parser("run-case", help="生成并构建一条 C 用例")
    run.add_argument("--target", required=True)
    run.add_argument("--sdk-prefix", type=Path, required=True)
    run.add_argument("--case", dest="case_path", type=Path, required=True)

    ## Excel导入
    ingest = commands.add_parser("import-cases", help="导入 Excel 用例表")
    ingest.add_argument("--workbook", type=Path, required=True)
    ingest.add_argument("--sheet", default="cases")
    ingest.add_argument("--output-dir", type=Path, required=True)

    args = parser.parse_args()

    if args.command == "build-case":
        try:
            result = build_case(
                Path.cwd(), args.target, args.sdk_prefix, args.source
            )
        except (KeyError, OSError, ValueError) as exc:
            parser.exit(2, f"构建入口错误：{exc}\n")

        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["status"] == "built" else 1
    
    if args.command == "run-case":
        try:
            result = run_case(
                Path.cwd(), args.target, args.sdk_prefix,
                args.case_path, model_from_env(),
            )
        except APIError as exc:
            parser.exit(1, f"模型请求失败：{type(exc).__name__}\n")
        except (KeyError, OSError, ValueError, RuntimeError) as exc:
            parser.exit(1, f"用例执行失败：{exc}\n")

        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["status"] == "built" else 1

    if args.command == "import-cases":
        try:
            report = import_cases(args.workbook, args.sheet, args.output_dir)
        except (BadZipFile, OSError, ValueError) as exc:
            parser.exit(2, f"用例表导入失败：{exc}\n")

        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["ready_count"] else 1    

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