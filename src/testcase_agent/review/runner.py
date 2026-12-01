from __future__ import annotations

import datetime as dt
import json
import tempfile
import time
from pathlib import Path

from openai import APIError
from pydantic import ValidationError

from ..agent.llm import TextModel
from ..codebase.patch import parse_patch
from ..codebase.snapshot import create_snapshot, digest
from ..sandbox.static_check import load_target, run_static_check
from .context import make_units
from .llm import review_model_from_env
from .models import ModelFindings, ReviewReport, ReviewRequest
from .prompts import SYSTEM, make_prompt, response_schema
from .report import write_report
from .rules import load_guides, load_suppressions, suppressed_by
from .verifier import verify_candidate


def timestamp():
    # Contemporary Asia/Shanghai time, including minimal containers without tzdata.
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).isoformat(timespec="seconds")


def safe_error(exc: Exception) -> str:
    if isinstance(exc, APIError):
        return f"{type(exc).__name__} (HTTP {getattr(exc, 'status_code', 'unavailable')})"
    if isinstance(exc, ValidationError):
        return json.dumps(exc.errors(include_input=False, include_context=False, include_url=False), ensure_ascii=False)
    return f"{type(exc).__name__}: {exc}"


def run_review(request: ReviewRequest, output_root: Path, *, model: TextModel | None = None):
    """Fixed state transitions; model outputs cannot choose tools or shell commands."""
    output_root = output_root.resolve()
    source_root = Path(request.source_root).resolve()
    if output_root == source_root:
        raise ValueError("输出根目录不能等于源码根目录，请使用独立 output 子目录")
    output_root.mkdir(parents=True, exist_ok=True)
    run_dir = Path(tempfile.mkdtemp(prefix="review-", dir=output_root))
    report = ReviewReport(run_id=run_dir.name, mode="static_only" if request.static_only else "model_review", started_at=timestamp())
    deadline = time.monotonic() + request.task_budget_sec
    report.usage = {"model_calls": 0, "network_retries": 0, "format_retries": 0,
                    "reserved_token_upper_bound": 0, "reported_usage": [],
                    "budget_method": "UTF-8 bytes as conservative input token bound; reserve max output and configured network attempts"}
    (run_dir / "request.json").write_text(request.model_dump_json(indent=2) + "\n", encoding="utf-8")
    (run_dir / "finding-schema.json").write_text(json.dumps(ModelFindings.model_json_schema(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    stage = "prepare"
    try:
        guides = load_guides(request.guides)
        suppressions = load_suppressions(request.suppressions)
        (run_dir / "effective-rules.json").write_text(json.dumps({
            "guides": [item.model_dump() for item in guides],
            "suppressions": [item.model_dump() for item in suppressions],
        }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        target = load_target(request.analysis_config)
        snapshot = create_snapshot(request, run_dir / "snapshot", target.include_dirs if target else [], output_root)
        report.snapshot_id = snapshot.snapshot_id
        report.snapshot_files = snapshot.files
        report.coverage.skipped_files = snapshot.skipped
        changes = None
        if request.diff_file:
            patch_path = Path(request.diff_file)
            if patch_path.stat().st_size > 2_000_000:
                raise ValueError("补丁超过 2 MB 上限")
            patch_text = patch_path.read_text(encoding="utf-8-sig")
            (run_dir / "input.patch").write_text(patch_text, encoding="utf-8")
            changes = parse_patch(patch_text, snapshot)
            (run_dir / "changes.json").write_text(json.dumps([
                {"old_path": item.old_path, "new_path": item.new_path,
                 "old_hunk_ranges": item.old_ranges, "new_hunk_ranges": item.ranges}
                for item in changes
            ], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            report.notes.append("增量模式审查整个被修改文件。旧版只有补丁片段，不宣称已审查完整 base 版本或传递影响。")
            if request.head_manifest:
                expected = json.loads(Path(request.head_manifest).read_text(encoding="utf-8"))
                if not isinstance(expected, dict):
                    raise ValueError("head-manifest 必须为相对路径到 SHA-256 的对象")
                actual = {item.path: item.sha256 for item in snapshot.files}
                for change in changes:
                    if expected.get(change.new_path) != actual.get(change.new_path):
                        raise ValueError(f"修改后文件完整哈希不匹配或缺失：{change.new_path}")
                (run_dir / "head-manifest.json").write_text(json.dumps(expected, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            else:
                report.coverage.omitted_context.append("未提供 head-manifest：仅核对修改后 hunk 内容，无法证明整个文件对应补丁的目标版本")
        report.stages.append({"stage": stage, "status": "completed"})
        stage = "context"
        context_limit = request.max_context_bytes
        if not request.static_only:
            if model is None:
                model = review_model_from_env(request.model_profile)
            profile = getattr(model, "profile", None)
            if profile:
                if profile.max_output_tokens is not None and request.max_output_tokens > profile.max_output_tokens:
                    raise ValueError("请求输出预算超过 ReviewModelProfile.max_output_tokens")
                report.model_profile = profile.model_dump()
                context_limit = min(context_limit, max(1024, profile.context_window - request.max_output_tokens - 6000))
            else:
                report.model_profile = {"adapter": type(model).__name__, "profile": "injected adapter; not a live provider benchmark"}
            if hasattr(model, "deadline"):
                model.deadline = deadline
        units, degraded, omissions = make_units(snapshot, context_limit, changes,
                                               0 if request.static_only else request.max_units)
        report.coverage.degraded_files = degraded
        report.coverage.omitted_context += omissions
        report.coverage.planned_units = 0 if request.static_only else len(units)
        if not request.static_only and not units:
            raise ValueError("没有可分析的源码单元")
        (run_dir / "units.json").write_text(json.dumps([item.model_dump() for item in units], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        report.stages.append({"stage": stage, "status": "completed"})
        stage = "static_check"
        (run_dir / "tools").mkdir(exist_ok=True)
        tool = run_static_check(snapshot, target, run_dir / "tools", request.static_check, deadline,
                                [item.new_path for item in changes] if changes else None)
        report.coverage.tools_executed.append(tool)
        (run_dir / "tools" / "result.json").write_text(tool.model_dump_json(indent=2) + "\n", encoding="utf-8")
        report.stages.append({"stage": stage, "status": tool.status})
        if request.static_check == "required" and tool.status != "completed":
            raise RuntimeError("必需静态工具未完成：" + (tool.reason or tool.status))
        if request.static_only:
            if tool.status != "completed":
                raise RuntimeError("静态模式没有完成可用的检查")
            report.notes.append("本次仅执行静态工具；模型未调用。原始诊断见 coverage.tools_executed，不伪装成模型发现。")
            report.run_status = "partial" if tool.limitations or report.coverage.omitted_context or any(item["required"] for item in snapshot.skipped) else "completed"
        else:
            stage = "analyse_and_verify"
            calls_dir = run_dir / "model-calls"
            calls_dir.mkdir()
            seen = set()
            reviewed: dict[str, dict] = {}
            for index, unit in enumerate(units):
                if index >= request.max_units:
                    report.coverage.failed_units.append({"unit_id": unit.unit_id, "reason": "max_units"})
                    continue
                unit_diagnostics = [item for item in tool.diagnostics if item.file_path == unit.file_path
                                    and item.line is not None and unit.line_start <= item.line <= unit.line_end]
                prompt = make_prompt(unit, guides, unit_diagnostics)
                try:
                    parsed = None
                    for attempt in range(request.format_retries + 1):
                        if time.monotonic() >= deadline:
                            raise TimeoutError("任务时间预算耗尽")
                        input_bound = len((SYSTEM + prompt).encode("utf-8"))
                        profile = getattr(model, "profile", None)
                        if input_bound + request.max_output_tokens > (profile.context_window if profile else request.max_context_bytes + 10000):
                            raise ValueError("完整 Prompt 超过保守输入预算；未截断源码")
                        reserved = (input_bound + request.max_output_tokens) * (1 + (profile.network_retries if profile else 0))
                        if report.usage["reserved_token_upper_bound"] + reserved > request.task_token_budget:
                            raise ValueError("任务 Token 预留预算耗尽")
                        report.usage["reserved_token_upper_bound"] += reserved
                        report.usage["model_calls"] += 1
                        receipt = {"unit_id": unit.unit_id, "attempt": attempt, "prompt_sha256": digest(prompt.encode()), "reserved_token_upper_bound": reserved}
                        call_name = f"{unit.unit_id}.{attempt}"
                        (calls_dir / f"{call_name}.prompt.json").write_text(prompt, encoding="utf-8")
                        try:
                            if hasattr(model, "complete_json"):
                                raw = model.complete_json(SYSTEM, prompt, schema=response_schema(unit, guides, unit_diagnostics), max_tokens=request.max_output_tokens)
                            else:
                                raw = model.complete(SYSTEM, prompt, max_tokens=request.max_output_tokens)
                        finally:
                            last_call = getattr(model, "last_call", {})
                            receipt.update(last_call)
                            report.usage["network_retries"] += last_call.get("network_retries", 0)
                            if last_call.get("usage"):
                                report.usage["reported_usage"].append(last_call["usage"])
                            (calls_dir / f"{call_name}.receipt.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                        if len(raw.encode("utf-8")) > 1_000_000:
                            raise ValueError("模型最终输出超过 1 MB 上限")
                        (calls_dir / f"{call_name}.response.txt").write_text(raw, encoding="utf-8")
                        try:
                            parsed = ModelFindings.model_validate_json(raw)
                            break
                        except ValidationError as exc:
                            if attempt == request.format_retries:
                                raise
                            report.usage["format_retries"] += 1
                            prompt = make_prompt(unit, guides, unit_diagnostics) + "\n上一轮格式不符合 Schema。仅重新返回合法 JSON；不得改变源码或编造位置。\n" + safe_error(exc)
                    snapshot.verify()
                    accepted_in_unit = 0
                    rejected_in_unit = 0
                    for candidate in parsed.findings:
                        try:
                            if candidate.rule_id not in {guide.rule_id for guide in guides}:
                                raise ValueError("候选引用了未知 rule_id")
                            finding = verify_candidate(candidate, unit, snapshot, unit_diagnostics, len(report.findings) + 1)
                        except ValueError as exc:
                            report.rejected_candidates.append({"unit_id": unit.unit_id, "reason": str(exc), "candidate": candidate.model_dump()})
                            rejected_in_unit += 1
                            continue
                        accepted_in_unit += 1
                        suppression = suppressed_by(candidate, suppressions)
                        if suppression:
                            report.suppressed_candidates.append({"candidate": candidate.model_dump(), "suppression": suppression.model_dump()})
                            continue
                        key = (finding.file_path, finding.line_start, finding.line_end, finding.rule_id)
                        if key not in seen:
                            report.findings.append(finding)
                            seen.add(key)
                    if rejected_in_unit and not accepted_in_unit:
                        report.coverage.failed_units.append({"unit_id": unit.unit_id, "reason": "候选未通过定位／引用核查"})
                    else:
                        report.coverage.completed_units += 1
                        entry = reviewed.setdefault(unit.file_path, {"path": unit.file_path, "sha256": unit.file_sha256, "ranges": []})
                        entry["ranges"].append([unit.line_start, unit.line_end])
                    report.coverage.omitted_context += unit.omitted_context
                except (OSError, ValueError, RuntimeError, TimeoutError, APIError) as exc:
                    report.coverage.failed_units.append({"unit_id": unit.unit_id, "reason": safe_error(exc)})
            report.coverage.reviewed_files = list(reviewed.values())
            report.stages.append({
                "stage": stage,
                "status": "completed" if not (report.coverage.failed_units or report.rejected_candidates) else "partial",
            })
            gaps = bool(report.coverage.failed_units or report.rejected_candidates
                        or report.coverage.degraded_files or report.coverage.omitted_context
                        or any(item["required"] for item in snapshot.skipped)
                        or tool.limitations or request.static_check != "off" and tool.status != "completed")
            if report.coverage.completed_units == 0:
                report.run_status = "failed"
            else:
                report.run_status = "partial" if gaps else "completed"
        snapshot.verify()
    except (KeyError, OSError, ValueError, RuntimeError, TimeoutError, APIError) as exc:
        report.errors.append(safe_error(exc))
        report.stages.append({"stage": stage, "status": "failed"})
        report.run_status = "failed"
    report.coverage.omitted_context = list(dict.fromkeys(report.coverage.omitted_context))
    report.finished_at = timestamp()
    report.stages.append({"stage": "report", "status": "completed"})
    write_report(report, run_dir)
    return report, run_dir
