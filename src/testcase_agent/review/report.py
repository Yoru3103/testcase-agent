from __future__ import annotations

import html
import re
from pathlib import Path

from .models import ReviewReport

_MD_SPECIAL = re.compile(r"([\\`*_{}\[\]()#!~|])")


def _cell(value) -> str:
    text = html.escape(str(value), quote=False)
    text = _MD_SPECIAL.sub(lambda match: "\\" + match.group(1), text)
    return text.replace("\n", "<br>")


def _code(value, *, table: bool = False) -> str:
    text = str(value).replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
    if table:
        text = text.replace("|", "\\|")
    longest = max((len(match.group(0)) for match in re.finditer(r"`+", text)), default=0)
    fence = "`" * (longest + 1)
    if text.startswith("`") or text.endswith("`") or (len(text) > 1 and text.startswith(" ") and text.endswith(" ")):
        return f"{fence} {text} {fence}"
    return f"{fence}{text}{fence}"


def _format_ranges(ranges: list[list[int]]) -> str:
    return ", ".join(f"{start}-{end}" if start != end else str(start) for start, end in ranges)


def write_report(report: ReviewReport, directory: Path) -> None:
    lines = ["# C 代码审查报告", "", f"运行状态：**{report.run_status}** · 模式：{_code(report.mode)}", "",
             f"运行编号：{_code(report.run_id)}", "", f"快照：{_code(report.snapshot_id or '未建立')}", "",
             "本报告记录候选缺陷及依据。流程完成不等于代码无缺陷，静态告警不等于运行复现。", "",
             "## 覆盖范围", "", f"模型单元：{report.coverage.completed_units}/{report.coverage.planned_units}", "",
             "| 文件 | 完成的模型审查行范围 |", "| --- | --- |"]
    for file in report.coverage.reviewed_files:
        lines.append(f"| {_code(file['path'], table=True)} | {_cell(_format_ranges(file['ranges']))} |")
    lines += ["", "## 候选问题", ""]
    if not report.findings:
        lines.append("没有可交付的模型候选；请结合运行状态、工具诊断和覆盖缺口解读，不能据此判定代码通过。")
    for item in report.findings:
        lines += [f"### {item.finding_id} {_cell(item.title)}", "",
                  f"位置：{_code(f'{item.file_path}:{item.line_start}-{item.line_end}')} · 严重程度：{item.severity}", "",
                  f"证据：{item.evidence_status} · 结论：{item.assessment_status}", "",
                  f"**触发条件：** {_cell(item.trigger_condition)}", "",
                  f"**当前行为：** {_cell(item.current_behavior)}", "",
                  f"**预期行为：** {_cell(item.expected_behavior)}", "",
                  f"**影响：** {_cell(item.impact)}", "", f"**建议：** {_cell(item.suggestion)}", "",
                  "依据：" + ", ".join(_code(ref) for ref in item.evidence_refs), "",
                  "<pre>" + html.escape(item.code_quote) + "</pre>", "", item.verification_notes, ""]
    lines += ["", "## 工具执行与原始诊断", ""]
    for tool in report.coverage.tools_executed:
        lines += [f"- {_code(tool.tool)}：{tool.status}；版本：{_cell(tool.version or '未取得')}；诊断：{len(tool.diagnostics)}", ""]
        if tool.reason:
            lines += ["原因：" + _cell(tool.reason), ""]
        if tool.input_files:
            lines += ["检查输入：" + ", ".join(_code(item) for item in tool.input_files), ""]
        for name, path in tool.logs.items():
            lines.append(f"- {name}：[{_cell(path)}]({path})")
        for diag in tool.diagnostics:
            loc = f"{diag.file_path}:{diag.line}" if diag.file_path and diag.line is not None else (diag.file_path or "全局")
            lines += ["", f"- {_code(diag.diagnostic_id)} {_code(diag.rule_id)} "
                      f"{_code(loc)} — {_cell(diag.message)}"]
    lines += ["", "## 覆盖缺口与错误", ""]
    gaps = list(report.errors) + list(report.coverage.omitted_context)
    gaps += [str(item) for item in report.coverage.skipped_files + report.coverage.degraded_files + report.coverage.failed_units]
    for tool in report.coverage.tools_executed:
        gaps += tool.limitations
    lines.extend("- " + _cell(item) for item in gaps)
    if not gaps:
        lines.append("声明范围内未记录执行缺口；仍受模型能力、所提供资料和静态分析能力限制。")
    lines += ["", "## 候选处理记录", "",
              f"被拒候选：{len(report.rejected_candidates)}；白名单抑制：{len(report.suppressed_candidates)}。完整依据见 report.json。", "",
              "## 执行阶段", ""]
    lines.extend(f"- {stage['stage']}：{stage['status']}" for stage in report.stages)
    lines += ["", "## 说明", ""] + ["- " + _cell(note) for note in report.notes]
    (directory / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    temporary = directory / "report.json.tmp"
    temporary.write_text(report.model_dump_json(indent=2) + "\n", encoding="utf-8")
    temporary.replace(directory / "report.json")
