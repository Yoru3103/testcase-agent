from __future__ import annotations

import posixpath
import re

from ..codebase.patch import Change
from ..codebase.snapshot import Snapshot
from .models import ReviewUnit


def _segments(text: str) -> tuple[list[tuple[int, int, bool]], str, str | None]:
    lines = text.splitlines()
    try:
        from tree_sitter import Language, Parser
        import tree_sitter_c

        tree = Parser(Language(tree_sitter_c.language())).parse(text.encode("utf-8"))
        if tree.root_node.has_error:
            raise ValueError("语法树包含 ERROR／缺失节点")
        functions = []
        stack = [tree.root_node]
        while stack:
            node = stack.pop()
            if node.type == "function_definition":
                end = node.end_point.row + (1 if node.end_point.column else 0)
                functions.append((node.start_point.row + 1, end))
            else:
                stack.extend(reversed(node.children))
        spans: list[tuple[int, int, bool]] = []
        cursor = 1
        for start, end in sorted(functions):
            if start > cursor:
                spans.append((cursor, start - 1, False))
            spans.append((start, end, True))
            cursor = end + 1
        if cursor <= len(lines):
            spans.append((cursor, len(lines), False))
        return spans, "tree-sitter-c", None
    except (ImportError, ValueError, TypeError) as exc:
        return [(1, len(lines), False)] if lines else [], "line-window", str(exc)


def _span_bytes(lines: list[str], low: int, high: int) -> int:
    return sum(len(lines[index - 1].encode("utf-8")) + 16 for index in range(low, high + 1))


def _merge_spans(
    spans: list[tuple[int, int, bool]],
    lines: list[str],
    max_unit_bytes: int,
    max_unit_lines: int = 100,
) -> list[tuple[int, int]]:
    items = list(spans)
    absorbed: list[tuple[int, int, bool]] = []
    index = 0
    while index < len(items):
        low, high, is_func = items[index]
        small_non_func = (
            not is_func
            and (high - low + 1) <= 30
            and _span_bytes(lines, low, high) <= max_unit_bytes // 2
        )
        if small_non_func and index + 1 < len(items):
            _, next_high, next_func = items[index + 1]
            items[index + 1] = (low, next_high, next_func)
            index += 1
            continue
        if small_non_func and absorbed:
            prev_low, _, prev_func = absorbed[-1]
            absorbed[-1] = (prev_low, high, prev_func)
            index += 1
            continue
        absorbed.append((low, high, is_func))
        index += 1

    merged: list[tuple[int, int]] = []
    for low, high, _ in absorbed:
        if merged:
            prev_low, _ = merged[-1]
            if (
                (high - prev_low + 1) <= max_unit_lines
                and _span_bytes(lines, prev_low, high) <= max_unit_bytes
            ):
                merged[-1] = (prev_low, high)
                continue
        merged.append((low, high))
    return merged


def _direct_included_headers(text: str, file_path: str, header_paths: list[str]) -> list[str]:
    header_set = set(header_paths)
    parent = posixpath.dirname(file_path)
    ordered: list[str] = []
    seen: set[str] = set()
    for include in re.findall(r'^\s*#\s*include\s*"([^"\n]+)"', text, re.M):
        matched: str | None = None
        rel = posixpath.normpath(posixpath.join(parent, include) if parent else include)
        if not rel.startswith(("..", "/")) and rel in header_set:
            matched = rel
        else:
            root_rel = posixpath.normpath(include)
            if not root_rel.startswith(("..", "/")) and root_rel in header_set:
                matched = root_rel
            else:
                suffix = "/" + root_rel.lstrip("./")
                hits = [path for path in header_paths if path.endswith(suffix)]
                if len(hits) == 1:
                    matched = hits[0]
        if matched and matched not in seen:
            seen.add(matched)
            ordered.append(matched)
    return ordered


def make_units(snapshot: Snapshot, max_bytes: int, changes: list[Change] | None = None,
               max_units: int | None = None):
    units: list[ReviewUnit] = []
    degraded: list[dict] = []
    omissions = list(snapshot.omissions)
    changed = {change.new_path: change.ranges for change in changes or []}
    patch_by_file = {change.new_path: "\n".join(change.hunks) for change in changes or []}
    for item in snapshot.files:
        if item.role != "target":
            continue
        if changes is not None and item.path not in changed:
            continue
        text = snapshot.context_text(item.path)
        lines = text.splitlines()
        spans, parser, reason = _segments(text)
        if reason:
            degraded.append({"path": item.path, "reason": reason, "strategy": "overlapping_line_windows"})
        # Review the entire touched file, not just changed lines: effects may be elsewhere.
        for low, high in _merge_spans(spans, lines, max_bytes // 2):
            start = low
            while start <= high:
                end = start
                size = 0
                while end <= high and end - start < 100:
                    cost = len(lines[end - 1].encode("utf-8")) + 16
                    if end > start and size + cost > max_bytes // 2:
                        break
                    size += cost
                    end += 1
                end -= 1
                code = "\n".join(lines[start - 1:end])
                context_parts = []
                evidence_ids = [item.evidence_id]
                omitted = []
                remaining = max_bytes - len(numbered(code, start).encode("utf-8")) - 256
                assemble = max_units is None or len(units) < max_units
                patch_context = patch_by_file.get(item.path, "") if assemble else ""
                if patch_context and len(patch_context.encode("utf-8")) <= remaining // 2:
                    evidence_ids.append("PATCH:input")
                    remaining -= len(patch_context.encode("utf-8")) + 32
                elif patch_context:
                    patch_context = ""
                    omitted.append(f"{item.path}: 补丁片段未纳入本单元（上下文预算）")
                # Explicit docs and headers first. Other functions get file-local context.
                candidates = [entry for entry in snapshot.files if entry.role == "document"] if assemble else []
                if assemble:
                    all_headers = [entry for entry in snapshot.files if entry.path.endswith(".h") and entry.path != item.path]
                    by_path = {entry.path: entry for entry in all_headers}
                    direct_paths = _direct_included_headers(text, item.path, [entry.path for entry in all_headers])
                    direct_set = set(direct_paths)
                    candidates += [by_path[path] for path in direct_paths]
                    candidates += [entry for entry in all_headers if entry.path not in direct_set]
                for context_index, other in enumerate(candidates):
                    if len(omitted) >= 128:
                        omitted.append(f"另有 {len(candidates) - context_index} 项上下文未附带；精确差集见 manifest 与本单元 evidence_ids")
                        break
                    estimated = other.byte_count + other.line_count * 16 + len(other.path.encode()) + 32
                    if estimated > remaining:
                        omitted.append(f"{other.path}: 未纳入本单元的资料／头文件（上下文预算）")
                        continue
                    other_lines = snapshot.context_text(other.path).splitlines()
                    rendered = f"[{other.evidence_id}] {other.path}\n" + numbered("\n".join(other_lines), 1)
                    encoded = rendered.encode("utf-8")
                    if len(encoded) <= remaining:
                        context_parts.append(rendered)
                        evidence_ids.append(other.evidence_id)
                        remaining -= len(encoded) + 2
                    else:
                        omitted.append(f"{other.path}: 未纳入本单元的资料／头文件（上下文预算）")
                # Preserve surrounding declarations, callers and other functions when they fit.
                for a, b in ((1, start - 1), (end + 1, len(lines))):
                    if a > b or not assemble:
                        continue
                    nearby = numbered("\n".join(lines[a - 1:b]), a)
                    if len(nearby.encode("utf-8")) <= remaining:
                        context_parts.append(f"[{item.evidence_id}] {item.path}\n{nearby}")
                        remaining -= len(nearby.encode("utf-8")) + len(item.path.encode()) + 32
                    else:
                        omitted.append(f"{item.path}:{a}-{b}: 未纳入本单元（上下文预算）")
                if size > max_bytes // 2:
                    omitted.append(f"{item.path}:{start}: 单行过长，将由输入预算检查拒绝而不截断")
                units.append(ReviewUnit(
                    unit_id=f"U{len(units) + 1:05d}", file_path=item.path,
                    file_sha256=item.sha256, line_start=start, line_end=end,
                    code=code, context="\n\n".join(context_parts),
                    patch_context=patch_context,
                    evidence_ids=evidence_ids, omitted_context=omitted, parser=parser,
                ))
                if end >= high:
                    break
                # Degraded parsing retains overlapping windows, ordinary large functions too.
                start = max(start + 1, end - 9)
    return units, degraded, omissions


def numbered(text: str, start: int) -> str:
    return "\n".join(f"L{index}: {line}" for index, line in enumerate(text.splitlines(), start))
