import json
import tempfile
from pathlib import Path

from ..agent.llm import TextModel
from ..sandbox.build_case import build_case


def _extract_c_source(reply: str) -> str:
    lines = reply.strip().splitlines()
    if lines and lines[0].lower() in {"```", "```c"} and lines[-1] == "```":
        lines = lines[1:-1]

    source = "\n".join(lines).strip()
    if not source or "```" in source:
        raise ValueError("模型输出必须是一份完整的 C 源码")
    return source + "\n"


def run_case(
    repo: Path,
    target: str,
    sdk_prefix: Path,
    case_path: Path,
    model: TextModel,
) -> dict[str, object]:
    case = json.loads(case_path.read_text(encoding="utf-8"))
    required = ("case_id", "steps", "expected", "sdk_context")
    if not isinstance(case, dict) or any(not case.get(key) for key in required):
        raise ValueError("用例必须提供 case_id、steps、expected 和 sdk_context")

    output_root = repo / "output"
    output_root.mkdir(exist_ok=True)
    run_dir = Path(tempfile.mkdtemp(prefix="run-case.", dir=output_root))
    case_text = json.dumps(case, ensure_ascii=False, indent=2)
    (run_dir / "case.json").write_text(case_text + "\n", encoding="utf-8")

    reply = model.complete(
        "你编写适用于指定嵌入式 SDK 的 C11 测试。"
        "依据输入提供的 API 和判据实现完整 main 函数。"
        "根据实际观测计算测试结果，只输出一份可编译的 C 源码。",
        case_text,
        max_tokens=1000,
    )
    generated = run_dir / "generated.c"
    generated.write_text(_extract_c_source(reply), encoding="utf-8")

    build = build_case(repo, target, sdk_prefix, generated)
    result = {
        "case_id": case["case_id"],
        "status": build["status"],
        "generated_source": str(generated),
        "build": build,
    }
    (run_dir / "result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return result