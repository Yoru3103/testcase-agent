import os
import subprocess
import time

import pytest

from testcase_agent.codebase.snapshot import create_snapshot
from testcase_agent.review.models import Diagnostic, ReviewRequest
from testcase_agent.review.runner import run_review
from testcase_agent.sandbox.static_check import AnalysisTarget, _capture, parse_cppcheck, run_static_check
from conftest import Replies, candidate

XML = '''<?xml version="1.0"?><results version="2"><cppcheck version="2.10"/><errors>
<error id="nullPointer" severity="error" msg="Null pointer dereference" verbose="Null pointer dereference">
<location file="/src/driver.c" line="3"/></error></errors></results>'''


@pytest.mark.parametrize("uid", [0, 1000])
def test_exit_zero_can_have_diagnostics(request_for, tmp_path, monkeypatch, uid):
    snapshot = create_snapshot(request_for, tmp_path / "s")
    calls = []
    def capture(command, *args):
        calls.append(command)
        if command[1] == "image":
            return 0, "sha256:fixture-image\n", ""
        if command[-1] == "--version":
            return 0, "Cppcheck 2.10\n", ""
        return 0, "", XML
    monkeypatch.setattr("testcase_agent.sandbox.static_check._capture", capture)
    monkeypatch.setattr("testcase_agent.sandbox.static_check.os.getuid", lambda: uid)
    monkeypatch.setattr("testcase_agent.sandbox.static_check.subprocess.run", lambda *a, **k: None)
    result = run_static_check(snapshot, AnalysisTarget(target_id="fixture", platform="unix32"), tmp_path / "tools", "required", time.monotonic() + 20)
    assert result.status == "completed"
    assert result.exit_code == 0
    assert result.diagnostics[0].file_path == "driver.c"
    assert "--read-only" in calls[-1] and "--network=none" in calls[-1]
    assert "sha256:fixture-image" in calls[-1]
    assert calls[-1][calls[-1].index("--user") + 1].split(":")[0] != "0"


def test_tool_timeout_cleans_named_container(request_for, tmp_path, monkeypatch):
    snapshot = create_snapshot(request_for, tmp_path / "s")
    cleanup = []
    def capture(command, *args):
        if command[1] == "image":
            return 0, "sha256:fixture", ""
        raise subprocess.TimeoutExpired(command, 1)
    monkeypatch.setattr("testcase_agent.sandbox.static_check._capture", capture)
    monkeypatch.setattr("testcase_agent.sandbox.static_check.subprocess.run", lambda command, **k: cleanup.append(command))
    result = run_static_check(snapshot, AnalysisTarget(target_id="fixture", platform="unix32"), tmp_path / "tools", "required", time.monotonic() + 20)
    assert result.status == "timeout"
    assert cleanup[0][:3] == ["docker", "rm", "-f"]
    assert cleanup[0][3].startswith("testcase-review-")


def test_xml_missing_header_is_coverage_gap(request_for, tmp_path):
    snapshot = create_snapshot(request_for, tmp_path / "s")
    diagnostics, limitations = parse_cppcheck(XML.replace("nullPointer", "missingInclude"), snapshot)
    assert diagnostics and limitations
    with pytest.raises(ValueError):
        parse_cppcheck("<not-results/>", snapshot)


def test_capture_enforces_log_bound(tmp_path):
    import sys
    with pytest.raises(ValueError, match="2 MB"):
        _capture([sys.executable, "-c", "print('x'*2100000)"], tmp_path, "huge", 10)
    assert (tmp_path / "huge.stdout.log").stat().st_size <= 2_000_000


def test_capture_enforces_timeout(tmp_path):
    import sys
    with pytest.raises(subprocess.TimeoutExpired):
        _capture([sys.executable, "-c", "import time; time.sleep(5)"], tmp_path, "slow", 0.05)


def test_static_diagnostic_is_not_runtime_confirmation(request_for, tmp_path, monkeypatch):
    from testcase_agent.review.models import ToolResult
    monkeypatch.setattr("testcase_agent.review.runner.run_static_check", lambda snapshot, *args:
                        ToolResult(status="completed", snapshot_id=snapshot.snapshot_id, diagnostics=[
                            Diagnostic(diagnostic_id="DIAG:0001", tool="cppcheck", rule_id="nullPointer", severity="error", message="Null access", file_path="driver.c", line=3)]))
    model = Replies({"findings": [candidate(evidence_refs=["SRC:driver.c", "DIAG:0001"])]})
    report, _ = run_review(request_for.model_copy(update={"static_check": "required"}), tmp_path / "out", model=model)
    assert report.findings[0].evidence_status == "tool_supported"
    assert report.findings[0].assessment_status == "needs_verification"


@pytest.mark.skipif(os.getenv("TESTCASE_REVIEW_DOCKER_TESTS") != "1", reason="explicit Docker integration opt-in")
def test_actual_cppcheck_container(request_for, tmp_path):
    report, directory = run_review(request_for.model_copy(update={
        "static_only": True, "static_check": "required",
        "analysis_config": str(__import__('pathlib').Path("config/review/analysis-generic32.json").resolve()),
    }), tmp_path / "out")
    assert report.run_status == "completed", report.errors
    tool = report.coverage.tools_executed[0]
    assert tool.status == "completed"
    assert "2.10" in tool.version
    assert any(item.rule_id == "nullPointer" for item in tool.diagnostics)
    assert tool.image_id.startswith("sha256:")
    assert (directory / "tools/cppcheck.stderr.log").is_file()
