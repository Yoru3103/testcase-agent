import json
from pathlib import Path

import pytest

from testcase_agent.review.models import ReviewRequest


@pytest.fixture
def source(tmp_path):
    root = tmp_path / "src"
    root.mkdir()
    (root / "driver.c").write_text("int read_value(void) {\n    int *p = 0;\n    return *p;\n}\n", encoding="utf-8")
    return root


@pytest.fixture
def request_for(source):
    return ReviewRequest(source_root=str(source), paths=["driver.c"])


def candidate(**changes):
    value = {
        "file_path": "driver.c", "line_start": 3, "line_end": 3,
        "code_quote": "    return *p;", "rule_id": "C-BOUNDS", "category": "null_pointer",
        "severity": "high", "title": "Dereference of a known null pointer",
        "trigger_condition": "read_value is called", "current_behavior": "dereferences null",
        "expected_behavior": "must not dereference a null pointer", "evidence_refs": ["SRC:driver.c"],
        "impact": "undefined behavior", "suggestion": "remove the invalid access or provide a valid value",
    }
    value.update(changes)
    return value


class Replies:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.calls = 0

    def complete(self, system, prompt, *, max_tokens=512):
        self.calls += 1
        response = next(self.responses)
        if isinstance(response, Exception):
            raise response
        return json.dumps(response) if isinstance(response, dict) else response
