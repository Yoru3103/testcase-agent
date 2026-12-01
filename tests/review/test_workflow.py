import json
from pathlib import Path

import pytest

from testcase_agent.codebase.snapshot import create_snapshot
from testcase_agent.review.context import make_units
from testcase_agent.review.models import Diagnostic, ReviewRequest, ToolResult
from testcase_agent.review.runner import run_review
from conftest import Replies, candidate


def run(request_for, tmp_path, *responses):
    return run_review(request_for, tmp_path / "out", model=Replies(*responses))


def test_real_location_and_evidence_are_retained(request_for, tmp_path):
    report, path = run(request_for, tmp_path, {"findings": [candidate()]})
    assert report.run_status == "completed"
    assert report.findings[0].assessment_status == "needs_verification"
    assert report.findings[0].evidence_status == "source_referenced"
    assert report.coverage.reviewed_files[0]["ranges"] == [[1, 4]]
    assert (path / "snapshot/driver.c").read_text().startswith("int read_value")
    assert json.loads((path / "report.json").read_text())["snapshot_id"]
    assert "候选问题" in (path / "report.md").read_text()


@pytest.mark.parametrize("change", [
    {"line_start": 99, "line_end": 99}, {"code_quote": "invented"},
    {"evidence_refs": ["SRC:driver.c", "DOC:nonexistent"]}, {"file_path": "../escape.c"},
    {"evidence_refs": ["SRC:other.c"]}, {"rule_id": "invented-rule"},
])
def test_invalid_findings_cannot_become_clean_results(request_for, tmp_path, change):
    report, _ = run(request_for, tmp_path, {"findings": [candidate(**change)]})
    assert report.run_status == "failed"
    assert len(report.rejected_candidates) == 1
    assert not report.findings
    assert report.coverage.completed_units == 0


def test_format_retry_is_bounded_and_separate(request_for, tmp_path):
    model = Replies("bad JSON", {"findings": []})
    report, _ = run_review(request_for, tmp_path / "out", model=model)
    assert report.run_status == "completed"
    assert model.calls == 2
    assert report.usage["format_retries"] == 1
    assert report.usage["network_retries"] == 0


def test_format_exhaustion_reports_failure(request_for, tmp_path):
    report, _ = run(request_for, tmp_path, "bad", "still bad")
    assert report.run_status == "failed"
    assert report.coverage.failed_units


def test_invalid_rules_still_produce_failed_report(request_for, tmp_path):
    path = tmp_path / "rules.yaml"
    path.write_text("[broken: [")
    report, directory = run(request_for.model_copy(update={"guides": str(path)}), tmp_path)
    assert report.run_status == "failed"
    assert "YAML" in report.errors[0]
    assert (directory / "report.json").is_file()


def test_timeouts_are_not_clean(request_for, tmp_path):
    report, _ = run(request_for, tmp_path, TimeoutError("endpoint timeout"))
    assert report.run_status == "failed"
    assert "timeout" in report.coverage.failed_units[0]["reason"]


def test_token_budget_prevents_call(request_for, tmp_path):
    model = Replies({"findings": []})
    report, _ = run_review(request_for.model_copy(update={"task_token_budget": 1024}), tmp_path / "out", model=model)
    assert report.run_status == "failed"
    assert model.calls == 0


def test_unit_cap_retains_planned_denominator(source, tmp_path):
    (source / "other.c").write_text("int ok(void) { return 1; }\n")
    request = ReviewRequest(source_root=str(source), paths=["."], max_units=1)
    report, _ = run(request, tmp_path, {"findings": []})
    assert report.run_status == "partial"
    assert report.coverage.planned_units == 2
    assert report.coverage.completed_units == 1
    assert report.coverage.failed_units[0]["reason"] == "max_units"


def test_original_mutation_does_not_change_snapshot(request_for, source, tmp_path):
    class MutatingModel:
        def complete(self, *args, **kwargs):
            (source / "driver.c").write_text("changed live source")
            return json.dumps({"findings": [candidate()]})
    report, path = run_review(request_for, tmp_path / "out", model=MutatingModel())
    assert report.run_status == "completed"
    assert "return *p" in (path / "snapshot/driver.c").read_text()


def test_snapshot_tampering_is_detected(request_for, tmp_path):
    snapshot = create_snapshot(request_for, tmp_path / "snapshot")
    path = snapshot.root / "driver.c"
    path.chmod(0o644)
    path.write_text("int changed;")
    with pytest.raises(ValueError, match="发生变化"):
        snapshot.verify()


def test_root_escape_and_symlink_escape_are_rejected(source, tmp_path):
    outside = tmp_path / "outside.c"
    outside.write_text("int outside;")
    request = ReviewRequest(source_root=str(source), paths=["../outside.c"])
    with pytest.raises(ValueError, match="超出"):
        create_snapshot(request, tmp_path / "s1")
    (source / "link.c").symlink_to(outside)
    with pytest.raises(ValueError, match="超出"):
        create_snapshot(ReviewRequest(source_root=str(source)), tmp_path / "s2")


def test_missing_header_and_binary_target_are_visible(source, tmp_path):
    (source / "driver.c").write_text('#include "missing.h"\nint ok(void) { return 0; }\n')
    (source / "binary.c").write_bytes(b"\x00\x01")
    report, _ = run(ReviewRequest(source_root=str(source)), tmp_path, {"findings": []}, {"findings": []})
    assert report.run_status == "partial"
    assert any("missing.h" in value for value in report.coverage.omitted_context)
    assert any(item["reason"] == "binary_content" for item in report.coverage.skipped_files)


def test_parser_fallback_and_overlap_do_not_drop_lines(request_for, source, tmp_path):
    (source / "driver.c").write_text("int broken( {\n" + "int x;\n" * 180)
    snapshot = create_snapshot(request_for, tmp_path / "s")
    units, degraded, _ = make_units(snapshot, 12000)
    assert degraded
    covered = set()
    for unit in units:
        covered.update(range(unit.line_start, unit.line_end + 1))
    assert covered == set(range(1, 182))
    assert units[1].line_start < units[0].line_end


def test_required_tool_unavailable_fails(request_for, tmp_path, monkeypatch):
    monkeypatch.setattr("testcase_agent.review.runner.run_static_check", lambda snapshot, *args:
                        ToolResult(status="skipped", snapshot_id=snapshot.snapshot_id, reason="no Docker"))
    report, _ = run(request_for.model_copy(update={"static_check": "required"}), tmp_path)
    assert report.run_status == "failed"
    assert "no Docker" in report.errors[0]


def test_auto_tool_unavailable_is_partial(request_for, tmp_path, monkeypatch):
    monkeypatch.setattr("testcase_agent.review.runner.run_static_check", lambda snapshot, *args:
                        ToolResult(status="skipped", snapshot_id=snapshot.snapshot_id, reason="no Docker"))
    report, _ = run(request_for.model_copy(update={"static_check": "auto"}), tmp_path, {"findings": []})
    assert report.run_status == "partial"


def test_expired_suppression_does_not_hide_finding(request_for, tmp_path):
    path = tmp_path / "suppress.yaml"
    path.write_text('- rule_id: C-BOUNDS\n  path_glob: driver.c\n  reason: example\n  owner: team\n  review_after: "2000-01-01"\n')
    report, _ = run(request_for.model_copy(update={"suppressions": str(path)}), tmp_path, {"findings": [candidate()]})
    assert len(report.findings) == 1


def test_report_escapes_source_html(request_for, source, tmp_path):
    (source / "driver.c").write_text('int f(void) { /* <script>alert(1)</script> */ return 0; }\n')
    entry = candidate(line_start=1, line_end=1, code_quote=(source / "driver.c").read_text().strip())
    report, path = run(request_for, tmp_path, {"findings": [entry]})
    markdown = (path / "report.md").read_text()
    assert "<script>" not in markdown
    assert "&lt;script&gt;" in markdown


@pytest.mark.parametrize("content", [
    "void *malloc(unsigned long size);\nint f(void) {\n    void *p = malloc(16);\n    if (!p) return -1;\n    return 0;\n}\n",
    "/* comment */\nvoid wait_ready(volatile unsigned int *s) {\n    while ((*s & 1u) == 0u) {}\n}\n",
    "#ifdef SMALL\n#define N 2\n#else\n#define N 8\n#endif\nint read_ch(void) {\n    int a[N] = {0};\n    return a[3];\n}\n",
])
def test_small_file_with_preamble_or_comment_is_single_unit(source, tmp_path, content):
    (source / "driver.c").write_text(content, encoding="utf-8")
    snapshot = create_snapshot(ReviewRequest(source_root=str(source), paths=["driver.c"]), tmp_path / "s")
    units, degraded, _ = make_units(snapshot, 24000)
    assert not degraded
    assert len(units) == 1
    assert units[0].line_start == 1
    assert units[0].line_end == len(content.splitlines())


def test_large_function_absorbs_leading_comment_without_dropping_lines(source, tmp_path):
    lines = ["/* leading comment */", "int big_func(void) {"] + ["    int x = 0;" for _ in range(118)] + ["    return 0;", "}"]
    (source / "driver.c").write_text("\n".join(lines) + "\n", encoding="utf-8")
    snapshot = create_snapshot(ReviewRequest(source_root=str(source), paths=["driver.c"]), tmp_path / "s")
    units, _, _ = make_units(snapshot, 24000)
    assert len(units) == 2
    assert units[0].line_start == 1
    assert units[0].line_end > 1
    covered = set()
    for unit in units:
        covered.update(range(unit.line_start, unit.line_end + 1))
    assert covered == set(range(1, len(lines) + 1))


def test_report_markdown_does_not_double_escape(source, tmp_path, monkeypatch):
    (source / "null_pointer.c").write_text("int dev_read(void) {\n    int *value = 0;\n    return *value;\n}\n")
    req = ReviewRequest(source_root=str(source), paths=["null_pointer.c"], static_check="required")
    monkeypatch.setattr(
        "testcase_agent.review.runner.run_static_check",
        lambda snapshot, *args: ToolResult(
            status="completed", snapshot_id=snapshot.snapshot_id,
            diagnostics=[Diagnostic(diagnostic_id="DIAG:0001", tool="cppcheck", rule_id="nullPointer",
                                    severity="error", message="Null pointer dereference: value",
                                    file_path="null_pointer.c", line=3)],
        ),
    )
    entry = candidate(
        file_path="null_pointer.c", line_start=2, line_end=3,
        code_quote="    int *value = 0;\n    return *value;",
        trigger_condition="调用 dev_read() 时触发 *value 解引用",
        current_behavior="return *value 读取空指针",
        evidence_refs=["SRC:null_pointer.c", "DIAG:0001"],
    )
    report, path = run(req, tmp_path, {"findings": [entry]})
    markdown = (path / "report.md").read_text(encoding="utf-8")
    assert report.run_status == "completed"
    assert "&&#35;" not in markdown
    assert "&#35;" not in markdown
    assert "`null_pointer.c:2-3`" in markdown
    assert "`SRC:null_pointer.c`, `DIAG:0001`" in markdown
    assert "| `null_pointer.c` | 1-4 |" in markdown


def test_mixed_valid_and_rejected_candidates_is_partial_and_keeps_reviewed_files(request_for, tmp_path):
    valid = candidate()
    invalid = candidate(line_start=99, line_end=99)
    report, _ = run(request_for, tmp_path, {"findings": [valid, invalid]})
    assert report.run_status == "partial"
    assert len(report.findings) == 1
    assert len(report.rejected_candidates) == 1
    assert report.coverage.completed_units == 1
    assert report.coverage.reviewed_files[0]["path"] == "driver.c"
    assert report.coverage.reviewed_files[0]["ranges"] == [[1, 4]]


def test_duplicate_findings_with_different_trigger_wording_are_deduplicated(request_for, tmp_path):
    first = candidate(trigger_condition="when read_value is called")
    second = candidate(trigger_condition="when read_value runs in any context")
    report, _ = run(request_for, tmp_path, {"findings": [first, second]})
    assert report.run_status == "completed"
    assert len(report.findings) == 1


def test_direct_included_header_has_priority_over_unrelated_headers(source, tmp_path):
    (source / "a_unrelated.h").write_text("/* " + "x" * 1550 + " */\n", encoding="utf-8")
    (source / "z_direct.h").write_text("/* " + "c" * 280 + " */\n#define Z_OK 0\n", encoding="utf-8")
    (source / "driver.c").write_text('#include "z_direct.h"\nint f(void) {\n    return Z_OK;\n}\n', encoding="utf-8")
    req = ReviewRequest(source_root=str(source), paths=["driver.c"], max_context_bytes=2048)
    snapshot = create_snapshot(req, tmp_path / "s", include_dirs=["."])
    units, _, _ = make_units(snapshot, 2048)
    assert len(units) == 1
    assert "SRC:z_direct.h" in units[0].evidence_ids
    assert "SRC:a_unrelated.h" not in units[0].evidence_ids
    assert any("a_unrelated.h" in item for item in units[0].omitted_context)
