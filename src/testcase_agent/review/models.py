from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ReviewRequest(Record):
    source_root: str
    paths: list[str] = Field(default_factory=lambda: ["."], min_length=1)
    docs: list[str] = Field(default_factory=list)
    diff_file: str | None = None
    head_manifest: str | None = None
    model_profile: str | None = None
    guides: str | None = None
    suppressions: str | None = None
    analysis_config: str | None = None
    static_check: Literal["off", "auto", "required"] = "off"
    static_only: bool = False
    max_file_bytes: int = Field(default=512_000, ge=1024, le=10_000_000)
    max_total_bytes: int = Field(default=16_000_000, ge=1024, le=100_000_000)
    max_context_bytes: int = Field(default=24_000, ge=2048, le=1_000_000)
    max_units: int = Field(default=100, ge=1, le=10_000)
    max_output_tokens: int = Field(default=2048, ge=128, le=32768)
    format_retries: int = Field(default=1, ge=0, le=3)
    task_budget_sec: float = Field(default=600, gt=0, le=86400)
    task_token_budget: int = Field(default=200_000, ge=1024)

    @model_validator(mode="after")
    def check_mode(self):
        if self.static_only and self.static_check == "off":
            raise ValueError("static_only requires --static-check auto or required")
        return self


class SnapshotFile(Record):
    path: str
    sha256: str
    role: Literal["target", "context", "document"]
    line_count: int
    byte_count: int
    evidence_id: str


class ReviewUnit(Record):
    unit_id: str
    file_path: str
    file_sha256: str
    line_start: int
    line_end: int
    code: str
    context: str = ""
    patch_context: str = ""
    evidence_ids: list[str] = Field(default_factory=list)
    omitted_context: list[str] = Field(default_factory=list)
    parser: Literal["tree-sitter-c", "line-window"] = "tree-sitter-c"


class Candidate(Record):
    file_path: str = Field(min_length=1, max_length=1024)
    line_start: int = Field(ge=1)
    line_end: int = Field(ge=1)
    code_quote: str = Field(min_length=1, max_length=12000)
    rule_id: str = Field(min_length=1, max_length=128)
    category: str = Field(min_length=1, max_length=128)
    severity: Literal["low", "medium", "high", "critical"]
    title: str = Field(min_length=1, max_length=300)
    trigger_condition: str = Field(min_length=1, max_length=3000)
    current_behavior: str = Field(min_length=1, max_length=3000)
    expected_behavior: str = Field(min_length=1, max_length=3000)
    evidence_refs: list[str] = Field(min_length=1, max_length=20)
    impact: str = Field(min_length=1, max_length=3000)
    suggestion: str = Field(min_length=1, max_length=3000)

    @model_validator(mode="after")
    def ordered_lines(self):
        if self.line_end < self.line_start:
            raise ValueError("line_end precedes line_start")
        return self


class ModelFindings(Record):
    findings: list[Candidate] = Field(max_length=30)


class Finding(Candidate):
    finding_id: str
    file_sha256: str
    evidence_types: list[str]
    evidence_status: Literal["source_referenced", "tool_supported"]
    assessment_status: Literal["needs_verification"] = "needs_verification"
    verification_notes: str


class Diagnostic(Record):
    diagnostic_id: str
    tool: str
    rule_id: str
    severity: str
    message: str
    file_path: str | None = None
    line: int | None = None


class ToolResult(Record):
    tool: str = "cppcheck"
    status: Literal["completed", "skipped", "error", "timeout"]
    snapshot_id: str
    target_id: str | None = None
    config_sha256: str | None = None
    image: str | None = None
    image_id: str | None = None
    version: str | None = None
    exit_code: int | None = None
    duration_sec: float = 0
    reason: str | None = None
    command: list[str] = Field(default_factory=list)
    logs: dict[str, str] = Field(default_factory=dict)
    input_files: list[str] = Field(default_factory=list)
    diagnostics: list[Diagnostic] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class Coverage(Record):
    reviewed_files: list[dict] = Field(default_factory=list)
    skipped_files: list[dict] = Field(default_factory=list)
    degraded_files: list[dict] = Field(default_factory=list)
    omitted_context: list[str] = Field(default_factory=list)
    planned_units: int = 0
    completed_units: int = 0
    failed_units: list[dict] = Field(default_factory=list)
    tools_executed: list[ToolResult] = Field(default_factory=list)


class ReviewReport(Record):
    schema_version: str = "1.0"
    run_id: str
    mode: Literal["model_review", "static_only"]
    run_status: Literal["completed", "partial", "failed"] = "failed"
    snapshot_id: str | None = None
    snapshot_files: list[SnapshotFile] = Field(default_factory=list)
    started_at: str
    finished_at: str | None = None
    coverage: Coverage = Field(default_factory=Coverage)
    findings: list[Finding] = Field(default_factory=list)
    rejected_candidates: list[dict] = Field(default_factory=list)
    suppressed_candidates: list[dict] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    model_profile: dict = Field(default_factory=dict)
    usage: dict = Field(default_factory=dict)
    stages: list[dict] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=lambda: [
        "位置与引用核查不等于逻辑证明；静态告警不等于运行复现。",
        "completed 表示声明范围内流程完成，不表示代码无缺陷。",
        "上下文为语法级提取；未执行完整预处理、全局调用图或跨文件数据流证明。",
    ])
