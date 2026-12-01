from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from ..review.models import ReviewRequest, SnapshotFile

EXCLUDED = {".git", ".svn", ".aws", ".codex", ".agents", ".venv", "venv", "node_modules", "__pycache__", "output", "workspace", "build"}


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def confined(root: Path, value: str) -> Path:
    path = Path(value)
    candidate = (root / path).resolve(strict=True)
    if not candidate.is_relative_to(root):
        raise ValueError(f"路径超出源码根目录：{value}")
    return candidate


@dataclass
class Snapshot:
    root: Path
    files: list[SnapshotFile] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)
    omissions: list[str] = field(default_factory=list)
    snapshot_id: str = ""
    _context_cache: dict[str, str] = field(default_factory=dict, repr=False)

    def text(self, path: str) -> str:
        item = next(item for item in self.files if item.path == path)
        data = (self.root / path).read_bytes()
        if digest(data) != item.sha256:
            raise ValueError(f"受审快照发生变化：{path}")
        return data.decode("utf-8-sig")

    def verify(self) -> None:
        for item in self.files:
            self.text(item.path)

    def context_text(self, path: str) -> str:
        # Context assembly reuses captured text; verify() still rereads and hashes disk.
        if path not in self._context_cache:
            self._context_cache[path] = self.text(path)
        return self._context_cache[path]


def create_snapshot(request: ReviewRequest, destination: Path, include_dirs: list[str] = (),
                    exclude_root: Path | None = None) -> Snapshot:
    source_root = Path(request.source_root).resolve(strict=True)
    if not source_root.is_dir():
        raise ValueError("source_root 必须是目录")
    destination.mkdir(parents=True, exist_ok=False)
    snapshot = Snapshot(destination)
    queued: dict[str, tuple[Path, str]] = {}

    def select(path: Path, role: str):
        relative = path.relative_to(source_root).as_posix()
        if relative.startswith("__review_docs__/"):
            raise ValueError("__review_docs__ 是保留目录")
        if any(part in EXCLUDED or part.startswith(".env") for part in Path(relative).parts):
            snapshot.skipped.append({"path": relative, "reason": "excluded", "required": role == "target"})
        elif path.suffix.lower() not in {".c", ".h"}:
            snapshot.skipped.append({"path": relative, "reason": "not_c_or_header", "required": False})
        elif relative not in queued or role == "target":
            queued[relative] = (path, role)

    for selected in request.paths:
        if (source_root / selected).is_symlink():
            raise ValueError("不接受符号链接作为受审入口")
        path = confined(source_root, selected)
        if path.is_dir():
            def walk_error(error):
                raise error
            for directory, directories, filenames in os.walk(path, followlinks=False, onerror=walk_error):
                kept = []
                for name in sorted(directories):
                    child = Path(directory) / name
                    excluded = name in EXCLUDED or name.startswith(".env") or bool(exclude_root and child.resolve().is_relative_to(exclude_root))
                    if excluded or child.is_symlink():
                        snapshot.skipped.append({"path": child.relative_to(source_root).as_posix(),
                                                 "reason": "excluded_directory" if excluded else "symlink_directory",
                                                 "required": not excluded})
                    else:
                        kept.append(name)
                directories[:] = kept
                for name in sorted(filenames):
                    child = Path(directory) / name
                    resolved = confined(source_root, str(child))
                    # Do not silently follow aliases, even when the destination is in root.
                    if resolved != child:
                        raise ValueError(f"受审路径包含符号链接：{child.relative_to(source_root)}")
                    select(child, "target")
        elif path.is_file():
            select(path, "target")

    for value in include_dirs:
        directory = confined(source_root, value)
        if not directory.is_dir():
            raise ValueError(f"include_dirs 不是目录：{value}")
        for path in sorted(directory.rglob("*.h")):
            resolved = confined(source_root, str(path))
            if resolved != path:
                raise ValueError("include_dirs 包含符号链接")
            select(path, "context")

    for index, value in enumerate(request.docs, 1):
        original = Path(value)
        original = (source_root / original).resolve(strict=True)
        if not original.is_file():
            raise ValueError(f"资料必须是 UTF-8 文本文件：{value}")
        if original.is_relative_to(source_root) and original.suffix == ".h":
            select(original, "context")
        else:
            queued[f"__review_docs__/{index:03d}_{original.name}"] = (original, "document")

    # Resolve quoted includes only inside the authorized source root.
    scanned: set[str] = set()
    while pending := [name for name in queued if name not in scanned]:
        for name in pending:
            scanned.add(name)
            original, role = queued[name]
            if role == "document" or original.stat().st_size > request.max_file_bytes:
                continue
            text = original.read_text(encoding="utf-8-sig", errors="replace")
            for header in re.findall(r'^\s*#\s*include\s*"([^"\n]+)"', text, re.M):
                choices = [original.parent / header, source_root / header]
                choices.extend(source_root / item / header for item in include_dirs)
                found = False
                for candidate in choices:
                    resolved = candidate.resolve()
                    if resolved.is_relative_to(source_root) and resolved.is_file():
                        select(resolved, "context")
                        found = True
                        break
                if not found:
                    snapshot.omissions.append(f"{name}: 未找到本地头文件 {header}")
        if len(queued) > 10_000:
            raise ValueError("快照文件数量超过 10000")

    total = 0
    for name, (original, role) in sorted(queued.items()):
        # Read at most the allowed size; keep the exact bytes used by all consumers.
        with original.open("rb") as source:
            data = source.read(request.max_file_bytes + 1)
        reason = None
        if len(data) > request.max_file_bytes:
            reason = "file_size_limit"
        elif total + len(data) > request.max_total_bytes:
            reason = "snapshot_size_limit"
        elif b"\x00" in data:
            reason = "binary_content"
        else:
            try:
                text = data.decode("utf-8-sig")
            except UnicodeDecodeError:
                reason = "not_utf8"
        if reason:
            snapshot.skipped.append({"path": name, "reason": reason, "required": True})
            continue
        copied = destination / name
        copied.parent.mkdir(parents=True, exist_ok=True)
        copied.write_bytes(data)
        copied.chmod(0o444)
        total += len(data)
        snapshot.files.append(SnapshotFile(
            path=name, sha256=digest(data), role=role,
            line_count=len(text.splitlines()), byte_count=len(data),
            evidence_id=("DOC:" if role == "document" else "SRC:") + name,
        ))
    if not any(item.role == "target" for item in snapshot.files):
        raise ValueError("所选范围没有可审查的 C 源码或头文件")
    manifest = [item.model_dump() for item in snapshot.files]
    snapshot.snapshot_id = digest(json.dumps(manifest, sort_keys=True).encode())
    (destination.parent / "snapshot-manifest.json").write_text(json.dumps({
        "snapshot_id": snapshot.snapshot_id, "files": manifest,
        "skipped_files": snapshot.skipped, "omitted_context": snapshot.omissions,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return snapshot
