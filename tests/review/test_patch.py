import json

import pytest

from testcase_agent.codebase.patch import parse_patch
from testcase_agent.codebase.snapshot import create_snapshot, digest
from testcase_agent.review.runner import run_review
from conftest import Replies

GIT_PATCH = """diff --git a/driver.c b/driver.c
index 1234567..abcdef0 100644
--- a/driver.c
+++ b/driver.c
@@ -1,4 +1,4 @@
 int read_value(void) {
     int *p = 0;
-    return 0;
+    return *p;
 }
"""
SVN_PATCH = """Index: driver.c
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


@pytest.mark.parametrize("patch", [GIT_PATCH, SVN_PATCH])
def test_git_and_svn_text_hunks_match_modified_snapshot(request_for, tmp_path, patch):
    snapshot = create_snapshot(request_for, tmp_path / "s")
    changes = parse_patch(patch, snapshot)
    assert changes[0].new_path == "driver.c"
    assert changes[0].ranges == [(1, 4)]
    assert changes[0].old_ranges == [(1, 4)]
    assert "-    return 0;" in changes[0].hunks[0]


@pytest.mark.parametrize("extension", ["rename from old.c", "old mode 100644", "Property changes on: driver.c", "GIT binary patch", "diff --cc driver.c"])
def test_unsupported_extensions_fail_explicitly(request_for, tmp_path, extension):
    snapshot = create_snapshot(request_for, tmp_path / "s")
    with pytest.raises(ValueError, match="不支持"):
        parse_patch(GIT_PATCH + extension + "\n", snapshot)


def test_hunk_content_mismatch_is_rejected(request_for, tmp_path):
    snapshot = create_snapshot(request_for, tmp_path / "s")
    with pytest.raises(ValueError, match="不匹配"):
        parse_patch(GIT_PATCH.replace("+    return *p;", "+    return 123;"), snapshot)


def test_truncated_patch_is_rejected(request_for, tmp_path):
    snapshot = create_snapshot(request_for, tmp_path / "s")
    with pytest.raises(ValueError, match="行数不匹配"):
        parse_patch(GIT_PATCH.rsplit(" }", 1)[0], snapshot)


def test_overlapping_hunks_are_rejected(request_for, tmp_path):
    snapshot = create_snapshot(request_for, tmp_path / "s")
    overlapping = GIT_PATCH + "@@ -4 +4 @@\n }\n"
    with pytest.raises(ValueError, match="重叠"):
        parse_patch(overlapping, snapshot)


def test_hunk_path_traversal_rejected(request_for, tmp_path):
    snapshot = create_snapshot(request_for, tmp_path / "s")
    with pytest.raises(ValueError, match="路径"):
        parse_patch(GIT_PATCH.replace("a/driver.c", "a/../driver.c").replace("b/driver.c", "b/../driver.c"), snapshot)


def test_full_head_hash_required_for_unrestricted_version_claim(request_for, source, tmp_path):
    patch = tmp_path / "change.patch"
    patch.write_text(GIT_PATCH)
    report, _ = run_review(request_for.model_copy(update={"diff_file": str(patch)}), tmp_path / "out", model=Replies({"findings": []}))
    assert report.run_status == "partial"
    assert any("head-manifest" in value for value in report.coverage.omitted_context)
    manifest = tmp_path / "head.json"
    manifest.write_text(json.dumps({"driver.c": digest((source / "driver.c").read_bytes())}))
    report, _ = run_review(request_for.model_copy(update={"diff_file": str(patch), "head_manifest": str(manifest)}), tmp_path / "out", model=Replies({"findings": []}))
    assert report.run_status == "completed"
    manifest.write_text(json.dumps({"driver.c": "wrong"}))
    report, _ = run_review(request_for.model_copy(update={"diff_file": str(patch), "head_manifest": str(manifest)}), tmp_path / "out", model=Replies())
    assert report.run_status == "failed"


def test_static_patch_without_head_manifest_is_also_partial(request_for, tmp_path, monkeypatch):
    from testcase_agent.review.models import ToolResult
    monkeypatch.setattr("testcase_agent.review.runner.run_static_check", lambda snapshot, *args:
                        ToolResult(status="completed", snapshot_id=snapshot.snapshot_id))
    patch = tmp_path / "change.patch"
    patch.write_text(GIT_PATCH)
    request = request_for.model_copy(update={"diff_file": str(patch), "static_only": True, "static_check": "required"})
    report, _ = run_review(request, tmp_path / "out")
    assert report.run_status == "partial"
    assert any("head-manifest" in item for item in report.coverage.omitted_context)
