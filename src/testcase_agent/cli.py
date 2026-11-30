import argparse

from openai import APIError

from .agent.llm import model_from_env


def main() -> int:
    parser = argparse.ArgumentParser(prog="testcase-agent")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("llm-smoke", help="测试模型 API 连通性")
    parser.parse_args()

    expected = "TESTCASE_AGENT_OK"
    try:
        reply = model_from_env().complete(
            "这是 API 联通测试。只输出要求的标记。",
            f"输出 {expected}",
            max_tokens=128,
        )
    except (KeyError, ValueError, RuntimeError) as exc:
        parser.exit(1, f"模型联通测试失败：{exc}\n")
    except APIError as exc:
        status = getattr(exc, "status_code", None)
        detail = f"（HTTP {status}）" if status is not None else ""
        parser.exit(1, f"模型请求失败：{type(exc).__name__}{detail}\n")

    if reply != expected:
        parser.exit(1, "模型已返回响应，但内容与联通测试标记不一致。\n")

    print(reply)
    return 0