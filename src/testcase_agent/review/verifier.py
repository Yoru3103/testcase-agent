from __future__ import annotations

from ..codebase.snapshot import Snapshot
from .models import Candidate, Diagnostic, Finding, ReviewUnit


def verify_candidate(candidate: Candidate, unit: ReviewUnit, snapshot: Snapshot,
                     diagnostics: list[Diagnostic], number: int) -> Finding:
    if candidate.file_path != unit.file_path:
        raise ValueError("候选未定位到本 ReviewUnit 的主文件")
    if not unit.line_start <= candidate.line_start <= candidate.line_end <= unit.line_end:
        raise ValueError("候选行号超出本 ReviewUnit 的范围")
    text = snapshot.text(candidate.file_path)
    lines = text.splitlines()
    actual = "\n".join(lines[candidate.line_start - 1:candidate.line_end])
    if not actual.strip():
        raise ValueError("候选不能仅定位到空白行")
    if actual.strip() != candidate.code_quote.strip():
        raise ValueError("code_quote 与指定行范围源码不一致")
    allowed = set(unit.evidence_ids) | {item.diagnostic_id for item in diagnostics}
    if set(candidate.evidence_refs) - allowed:
        raise ValueError("候选引用了未提供的证据 ID")
    source_id = "SRC:" + candidate.file_path
    if source_id not in candidate.evidence_refs:
        raise ValueError("候选缺少主源码证据引用")
    supported = []
    for item in diagnostics:
        if item.diagnostic_id in candidate.evidence_refs:
            if item.file_path != candidate.file_path or item.line is None or not candidate.line_start <= item.line <= candidate.line_end:
                raise ValueError("工具诊断位置与候选位置不匹配")
            supported.append(item)
    types = ["source"]
    if any(ref.startswith("DOC:") for ref in candidate.evidence_refs):
        types.append("document")
    if "PATCH:input" in candidate.evidence_refs:
        types.append("patch_fragment")
    if supported:
        types.append("static_diagnostic")
    return Finding(**candidate.model_dump(), finding_id=f"F{number:04d}",
                   file_sha256=unit.file_sha256, evidence_types=types,
                   evidence_status="tool_supported" if supported else "source_referenced",
                   verification_notes="已核对快照、行号、完整引用片段和证据 ID；未自动证明推理或运行复现。")
