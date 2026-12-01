import json
import subprocess
import sys
from pathlib import Path

import pytest

from testcase_agent import cli
from testcase_agent.codebase.snapshot import digest
from testcase_agent.review.models import Diagnostic, ToolResult


def test_review_does_not_fall_through_to_smoke(source, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["testcase-agent", "review", "--source-root", str(source), "--paths", "driver.c", "--output-root", str(tmp_path / "out")])
    monkeypatch.delenv("TESTCASE_LLM_BASE_URL", raising=False)
    monkeypatch.setattr(cli, "model_from_env", lambda: pytest.fail("review fell into llm-smoke"))
    assert cli.main() == 1
    result = json.loads(capsys.readouterr().out)
    report = json.loads(Path(result["report"]).read_text())
    assert report["run_status"] == "failed"
    assert "TESTCASE_LLM_BASE_URL" in report["errors"][0]


def test_existing_build_case_dispatch_is_preserved(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["testcase-agent", "build-case", "--target", "fixture", "--sdk-prefix", str(tmp_path), "--source", str(tmp_path / "case.c")])
    monkeypatch.setattr(cli, "build_case", lambda *args: {"status": "built"})
    assert cli.main() == 0
    assert json.loads(capsys.readouterr().out)["status"] == "built"


def test_cli_review_svn_patch_with_head_manifest_e2e(source, tmp_path, monkeypatch, capsys):
    svn_patch = """Index: driver.c
===================================================================
--- driver.c\t(revision 100)
+++ driver.c\t(working copy)
@@ -1,4 +1,4 @@
 int read_value(void) {
     int *p = 0;
-    return 0;
+    return *p;
 }
"""
    patch_file = tmp_path / "svn.patch"
    patch_file.write_text(svn_patch, encoding="utf-8")
    manifest_file = tmp_path / "head.json"
    manifest_file.write_text(json.dumps({"driver.c": digest((source / "driver.c").read_bytes())}), encoding="utf-8")
    out_root = tmp_path / "out"

    monkeypatch.setattr(
        "testcase_agent.review.runner.run_static_check",
        lambda snapshot, *args: ToolResult(
            status="completed",
            snapshot_id=snapshot.snapshot_id,
            diagnostics=[Diagnostic(
                diagnostic_id="DIAG:0001", tool="cppcheck", rule_id="nullPointer",
                severity="error", message="Null pointer dereference: p",
                file_path="driver.c", line=3,
            )],
        ),
    )
    monkeypatch.setattr(
        sys, "argv",
        [
            "testcase-agent", "review",
            "--source-root", str(source),
            "--paths", "driver.c",
            "--diff-file", str(patch_file),
            "--head-manifest", str(manifest_file),
            "--static-only",
            "--static-check", "required",
            "--output-root", str(out_root),
        ],
    )
    assert cli.main() == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["run_status"] == "completed"
    assert summary["diagnostics"] == 1
    run_dir = Path(summary["report"]).parent
    for name in ("input.patch", "changes.json", "head-manifest.json", "report.json", "report.md"):
        assert (run_dir / name).is_file(), f"missing {name}"
    changes = json.loads((run_dir / "changes.json").read_text(encoding="utf-8"))
    assert changes[0]["new_path"] == "driver.c"
    assert changes[0]["new_hunk_ranges"] == [[1, 4]]


def test_evaluate_review_cli_accepts_hybrid_backend():
    script = Path(__file__).resolve().parents[2] / "scripts" / "evaluate_review.py"
    proc = subprocess.run([sys.executable, str(script), "--help"], capture_output=True, text=True, check=True)
    assert "hybrid" in proc.stdout
