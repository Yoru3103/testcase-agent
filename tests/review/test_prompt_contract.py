import json

from testcase_agent.review.context import make_units
from testcase_agent.codebase.snapshot import create_snapshot
from testcase_agent.review.models import Diagnostic
from testcase_agent.review.prompts import make_prompt
from testcase_agent.review.rules import load_guides


def test_source_text_and_tool_rule_namespace_are_unambiguous(request_for, tmp_path):
    snapshot = create_snapshot(request_for, tmp_path / "snapshot")
    unit = make_units(snapshot, 24000)[0][0]
    diagnostic = Diagnostic(diagnostic_id="DIAG:0001",tool="cppcheck",rule_id="nullPointer",
                            severity="error",message="Null dereference",file_path="driver.c",line=3)
    prompt = json.loads(make_prompt(unit, load_guides(None), [diagnostic]))
    assert prompt["primary_lines"][2] == {"line":3,"text":"    return *p;"}
    assert prompt["tool_diagnostics"][0]["tool_rule_id"] == "nullPointer"
    assert "rule_id" not in prompt["tool_diagnostics"][0]
    assert "C-BOUNDS" in [item["rule_id"] for item in prompt["review_rules"]]
