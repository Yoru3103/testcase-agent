"""Conservative two-way unified diff parsing; no patch is applied to the source."""
from __future__ import annotations

import json
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from .snapshot import Snapshot


@dataclass
class Change:
    old_path: str | None
    new_path: str | None
    ranges: list[tuple[int, int]] = field(default_factory=list)
    old_ranges: list[tuple[int, int]] = field(default_factory=list)
    hunks: list[str] = field(default_factory=list)


def _path(line: str, git: bool) -> str | None:
    value = line[4:].split("\t", 1)[0]
    value = re.sub(r"\s+\((?:revision .*|working copy|nonexistent)\)$", "", value)
    if value == "/dev/null":
        return None
    if value.startswith('"'):
        # Git's C-style octal escaping is intentionally not guessed.
        if re.search(r"\\[0-7]", value):
            raise ValueError("不支持 Git 八进制转义路径，请导出 UTF-8 文本补丁")
        try:
            value = json.loads(value)
        except ValueError as exc:
            raise ValueError("无法解析补丁中的引号路径") from exc
    if git and value.startswith(("a/", "b/")):
        value = value[2:]
    path = PurePosixPath(value)
    if not value or path.is_absolute() or ".." in path.parts or "\\" in value:
        raise ValueError(f"补丁路径不安全或不支持：{value}")
    return path.as_posix()


def parse_patch(text: str, snapshot: Snapshot) -> list[Change]:
    lines = text.splitlines()
    changes: list[Change] = []
    index = 0
    git = False
    seen_git_sections = 0
    seen_headers = 0
    current: Change | None = None
    while index < len(lines):
        line = lines[index]
        if line.startswith(("diff --cc", "diff --combined", "@@@", "GIT binary patch", "Binary files", "Cannot display:", "Property changes on:", "rename from ", "rename to ", "copy from ", "copy to ", "old mode ", "new mode ", "new file mode 120", "new file mode 160", "deleted file mode 120", "deleted file mode 160")):
            raise ValueError(f"暂不支持的补丁扩展：{line[:160]}")
        if line.startswith("diff --git "):
            git = True
            seen_git_sections += 1
            current = None
            if len(shlex.split(line)) != 4:
                raise ValueError("Git 补丁文件头无效")
        elif line.startswith("Index: "):
            git = False
            current = None
        elif line.startswith("--- "):
            if index + 1 >= len(lines) or not lines[index + 1].startswith("+++ "):
                raise ValueError("补丁缺少 +++ 文件头")
            current = Change(_path(line, git), _path(lines[index + 1], git))
            if current.old_path is None and current.new_path is None:
                raise ValueError("补丁的新旧路径不能都为空")
            if current.old_path and current.new_path and current.old_path != current.new_path:
                raise ValueError("暂不支持重命名／复制补丁，请分别审查完整文件")
            changes.append(current)
            seen_headers += 1
            index += 1
        elif line.startswith("@@ "):
            match = re.match(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", line)
            if not current or not match:
                raise ValueError("补丁 hunk 文件头无效")
            old_start, old_count, new_start, new_count = (
                int(match[1]), int(match[2] or 1), int(match[3]), int(match[4] or 1)
            )
            old_lines: list[str] = []
            new_lines: list[str] = []
            hunk_lines = [line]
            index += 1
            while index < len(lines):
                body = lines[index]
                if body.startswith("\\ No newline at end of file"):
                    hunk_lines.append(body)
                    index += 1
                    continue
                if len(old_lines) == old_count and len(new_lines) == new_count:
                    break
                if not body or body[0] not in " +-":
                    raise ValueError("补丁 hunk 被截断或计数不匹配")
                hunk_lines.append(body)
                if body[0] in " -":
                    old_lines.append(body[1:])
                if body[0] in " +":
                    new_lines.append(body[1:])
                if len(old_lines) > old_count or len(new_lines) > new_count:
                    raise ValueError("补丁 hunk 行数超出声明")
                index += 1
            if len(old_lines) != old_count or len(new_lines) != new_count:
                raise ValueError("补丁 hunk 行数不匹配")
            if current.new_path is None:
                # Deleted bodies are in the patch but are not a complete base snapshot.
                raise ValueError("删除文件需要旧版源码上下文；当前仅支持修改后快照")
            if (new_count and new_start < 1) or (old_count and old_start < 1):
                raise ValueError("补丁行号无效")
            item = next((item for item in snapshot.files if item.path == current.new_path and item.role == "target"), None)
            if item is None:
                raise ValueError(f"补丁文件不在受审快照中：{current.new_path}")
            actual = snapshot.text(current.new_path).splitlines()
            offset = new_start - 1 if new_count else new_start
            if offset > len(actual) or actual[offset:offset + new_count] != new_lines:
                raise ValueError(f"补丁与修改后源码不匹配：{current.new_path}:{new_start}")
            if current.ranges and new_start <= current.ranges[-1][1]:
                raise ValueError("补丁 hunk 重叠或顺序无效")
            current.ranges.append((max(1, new_start), max(1, new_start + new_count - 1)))
            current.old_ranges.append((old_start, old_start + old_count - 1))
            current.hunks.append("\n".join(hunk_lines))
            continue
        elif line.startswith(("+", "-", " ")) and current:
            raise ValueError("补丁 hunk 外出现未消费的内容")
        elif line and not line.startswith(("index ", "new file mode ", "deleted file mode ", "similarity index ", "dissimilarity index ", "===", "\\ No newline")):
            raise ValueError(f"无法识别的补丁内容：{line[:100]}")
        index += 1
    if not changes or any(not change.ranges for change in changes):
        raise ValueError("补丁没有可审查的文本 hunk")
    if seen_git_sections and seen_git_sections != seen_headers:
        raise ValueError("补丁包含没有文本 hunk 的文件变更")
    return changes
