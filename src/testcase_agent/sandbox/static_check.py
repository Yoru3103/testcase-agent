from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path, PurePosixPath

from pydantic import Field, model_validator

from ..codebase.snapshot import Snapshot, digest
from ..review.models import Diagnostic, Record, ToolResult


class AnalysisTarget(Record):
    target_id: str = Field(min_length=1, max_length=128)
    image: str = "testcase-agent/code-review:1"
    platform: str
    c_standard: str = "c11"
    defines: dict[str, str] = Field(default_factory=dict)
    include_dirs: list[str] = Field(default_factory=list)
    timeout_sec: float = Field(default=90, gt=0, le=3600)
    memory_mb: int = Field(default=512, ge=64, le=8192)
    cpus: float = Field(default=1, gt=0, le=8)

    @model_validator(mode="after")
    def validate_options(self):
        if self.platform not in {"unix32", "unix64", "win32A", "win32W", "win64"}:
            raise ValueError("platform 必须是显式的 Cppcheck 平台")
        if self.c_standard not in {"c89", "c99", "c11"}:
            raise ValueError("当前检查器支持 c89/c99/c11")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/:@-]*", self.image):
            raise ValueError("无效镜像名称")
        for key, value in self.defines.items():
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key) or len(value) > 128 or "\n" in value:
                raise ValueError("无效预处理宏配置")
        for value in self.include_dirs:
            path = PurePosixPath(value)
            if path.is_absolute() or ".." in path.parts or "\\" in value:
                raise ValueError("include_dirs 必须为源码根目录内的相对路径")
        return self


def load_target(path: str | None) -> AnalysisTarget | None:
    return AnalysisTarget.model_validate(json.loads(Path(path).read_text(encoding="utf-8"))) if path else None


def _capture(command: list[str], directory: Path, prefix: str, timeout: float) -> tuple[int, str, str]:
    """Bound both streams and terminate the CLI process group on timeout."""
    paths = [directory / f"{prefix}.stdout.log", directory / f"{prefix}.stderr.log"]
    overflow = threading.Event()
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)

    def drain(stream, path):
        total = 0
        with path.open("wb") as log:
            while chunk := stream.read(8192):
                log.write(chunk[:max(0, 2_000_000 - total)])
                total += len(chunk)
                if total > 2_000_000:
                    overflow.set()
                    process.kill()
                    break

    threads = [threading.Thread(target=drain, args=(stream, path), daemon=True)
               for stream, path in zip((process.stdout, process.stderr), paths)]
    for thread in threads:
        thread.start()
    try:
        code = process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        import signal
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()
        raise
    finally:
        for thread in threads:
            thread.join(timeout=2)
    if overflow.is_set():
        raise ValueError("工具日志超过每个输出流 2 MB 上限")
    return code, paths[0].read_text(encoding="utf-8", errors="replace"), paths[1].read_text(encoding="utf-8", errors="replace")


def parse_cppcheck(xml: str, snapshot: Snapshot) -> tuple[list[Diagnostic], list[str]]:
    if "<!DOCTYPE" in xml or "<!ENTITY" in xml:
        raise ValueError("不接受带实体声明的工具 XML")
    root = ET.fromstring(xml)
    if root.tag != "results" or root.find("errors") is None:
        raise ValueError("Cppcheck 未返回有效的 results/errors XML")
    diagnostics = []
    limitations = []
    paths = {item.path: item for item in snapshot.files}
    for error in root.findall("./errors/error"):
        identifier = error.get("id", "unknown")
        if identifier in {"missingInclude", "missingIncludeSystem", "syntaxError", "internalAstError", "preprocessorErrorDirective", "unknownMacro", "toomanyconfigs"}:
            limitations.append(f"{identifier}: {error.get('msg', '')}")
        location = error.find("location")
        path = line = None
        if location is not None:
            raw_path = location.get("file", "").removeprefix("/src/").removeprefix("./")
            if raw_path not in paths:
                limitations.append(f"工具诊断引用了快照外位置：{raw_path}")
            else:
                path = raw_path
                number = int(location.get("line", "0"))
                if not 1 <= number <= paths[path].line_count:
                    limitations.append(f"工具诊断行号无效：{path}:{number}")
                    path = None
                else:
                    line = number
        diagnostics.append(Diagnostic(
            diagnostic_id=f"DIAG:{len(diagnostics) + 1:04d}", tool="cppcheck", rule_id=identifier,
            severity=error.get("severity", "information"), message=error.get("verbose", error.get("msg", "")),
            file_path=path, line=line,
        ))
    return diagnostics, limitations


def run_static_check(snapshot: Snapshot, target: AnalysisTarget | None, directory: Path,
                     mode: str, deadline: float, target_paths: list[str] | None = None) -> ToolResult:
    directory.mkdir(parents=True, exist_ok=True)
    result = ToolResult(status="skipped", snapshot_id=snapshot.snapshot_id)
    if mode == "off":
        result.reason = "调用方未请求静态工具"
        return result
    if target is None:
        result.reason = "缺少 --analysis-config；不隐式采用宿主平台"
        return result
    result.target_id = target.target_id
    result.config_sha256 = digest(target.model_dump_json().encode())
    result.image = target.image
    (directory / "analysis-target.json").write_text(target.model_dump_json(indent=2) + "\n", encoding="utf-8")
    start = time.monotonic()
    container = "testcase-review-" + uuid.uuid4().hex[:16]
    attempted_container = False
    try:
        def budget():
            remaining = min(target.timeout_sec - (time.monotonic() - start), deadline - time.monotonic())
            if remaining <= 0:
                raise TimeoutError("静态检查或任务时间预算耗尽")
            return remaining

        code, image_id, detail = _capture(["docker", "image", "inspect", "--format", "{{.Id}}", target.image], directory, "image", budget())
        if code:
            result.reason = "Docker 不可用或镜像未就绪；查看 tools/image.stderr.log"
            result.logs = {"image_stderr": "tools/image.stderr.log"}
            return result
        result.image_id = image_id.strip()
        common = ["docker", "run", "--rm", "--pull=never", "--network=none", "--read-only",
                  "--cap-drop=ALL", "--security-opt=no-new-privileges", "--pids-limit=64",
                  f"--memory={target.memory_mb}m", f"--cpus={target.cpus}",
                  "--user", f"{os.getuid() or 65534}:{os.getgid() if os.getuid() else 65534}",
                  "--tmpfs", "/tmp:rw,noexec,nosuid,size=64m"]
        attempted_container = True
        code, version, detail = _capture(common + ["--name", container, result.image_id, "--version"], directory, "version", budget())
        if code:
            raise ValueError("检查器版本探测失败")
        result.version = version.strip()
        args = ["--xml", "--xml-version=2", "--enable=warning,performance,portability,information",
                f"--std={target.c_standard}", f"--platform={target.platform}", "--error-exitcode=0"]
        args += [f"-D{key}={value}" for key, value in sorted(target.defines.items())]
        args += [f"-I/src/{path}" for path in target.include_dirs]
        targets = [f"/src/{item.path}" for item in snapshot.files if item.role == "target" and item.path.endswith(".c")
                   and (target_paths is None or item.path in target_paths)]
        if not targets:
            result.reason = "当前检查器需要 C 翻译单元；头文件仍可用于模型审查"
            return result
        result.input_files = [value.removeprefix("/src/") for value in targets]
        result.command = common + ["--name", container, "--mount",
                                   f"type=bind,source={snapshot.root.resolve()},target=/src,readonly",
                                   "--workdir=/src", result.image_id] + args + targets
        snapshot.verify()
        code, stdout, stderr = _capture(result.command, directory, "cppcheck", budget())
        result.exit_code = code
        result.logs = {"stdout": "tools/cppcheck.stdout.log", "stderr": "tools/cppcheck.stderr.log"}
        if code:
            raise ValueError(f"Cppcheck 执行错误，退出码 {code}")
        result.diagnostics, result.limitations = parse_cppcheck(stderr, snapshot)
        result.status = "completed"
        snapshot.verify()
    except (subprocess.TimeoutExpired, TimeoutError):
        result.status = "timeout"
        result.reason = "静态检查超时，已请求清理本次容器"
    except (OSError, ValueError, ET.ParseError) as exc:
        result.status = "error"
        result.reason = f"{type(exc).__name__}: {exc}"
    finally:
        if attempted_container:
            try:
                subprocess.run(["docker", "rm", "-f", container], capture_output=True, timeout=10, check=False)
            except (OSError, subprocess.TimeoutExpired):
                result.limitations.append(f"容器清理未确认：{container}")
        result.duration_sec = round(time.monotonic() - start, 3)
    return result
