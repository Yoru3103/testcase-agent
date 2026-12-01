import json
import os
import re
import subprocess
import tempfile
from pathlib import Path


ADAPTERS = {
    "mc-sdk-fvp": "scripts/build_mc_sdk_case.sh",
}


def build_case(
    repo: Path, target: str, sdk_prefix: Path, source: Path
) -> dict[str, object]:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", target):
        raise ValueError(f"无效的目标名称：{target}")

    config_path = repo / "config" / "targets" / f"{target}.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))

    script = repo / ADAPTERS[config["adapter"]]
    sdk_prefix = sdk_prefix.resolve(strict=True)
    source = source.resolve(strict=True)
    if not sdk_prefix.is_dir() or not source.is_file() or source.suffix != ".c":
        raise ValueError("请提供 SDK 安装目录和一个 C 源文件")

    output_root = repo / "output"
    output_root.mkdir(exist_ok=True)
    run_dir = Path(tempfile.mkdtemp(prefix="build-case.", dir=output_root))
    case_dir = run_dir / "firmware"
    runner_log = run_dir / "runner.log"
    result_path = run_dir / "result.json"

    env = os.environ.copy()
    env["MC_SDK_FVP_IMAGE"] = config["builder_image"]

    with runner_log.open("w", encoding="utf-8") as log:
        process = subprocess.run(
            ["bash", str(script), str(sdk_prefix), str(source), str(case_dir)],
            cwd=repo,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            check=False,
        )

    expected = {
        "axf": case_dir / "testcase.axf",
        "map": case_dir / "testcase.map",
        "sha256": case_dir / "firmware.sha256",
    }
    missing = [name for name, path in expected.items() if not path.is_file()]
    built = process.returncode == 0 and not missing

    build_log = case_dir / "build.log"
    result = {
        "target": target,
        "status": "built" if built else "build_failed",
        "runner_exit_code": process.returncode,
        "runner_log": str(runner_log),
        "build_log": str(build_log) if build_log.is_file() else None,
        "result_file": str(result_path),
        "artifacts": {name: str(path) for name, path in expected.items()} if built else {},
        "missing_artifacts": missing,
    }
    result_path.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return result