"""OpenAI-compatible wire protocol tests; this server is not an inference model."""
import json
import os
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from testcase_agent.review.llm import ReviewModelProfile, ReviewOpenAICompatibleModel
from testcase_agent.review.runner import run_review
from conftest import candidate

pytestmark = pytest.mark.skipif(os.getenv("TESTCASE_REVIEW_HTTP_TESTS") != "1", reason="explicit localhost protocol test opt-in")


@contextmanager
def server(retry=False):
    requests = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append({"path": self.path, "body": body})
            if retry and len(requests) == 1:
                self.send_response(429)
                payload = {"error": {"message": "fixture rate limit", "type": "rate_limit_error"}}
            else:
                self.send_response(200)
                payload = {"id": "fixture-protocol", "object": "chat.completion", "created": 1, "model": "fixture",
                           "choices": [{"index": 0, "finish_reason": "stop", "message": {
                               "role": "assistant", "content": json.dumps({"findings": [candidate()]})}}],
                           "usage": {"prompt_tokens": 100, "completion_tokens": 100, "total_tokens": 200}}
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(payload).encode())
    instance = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=instance.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{instance.server_port}/v1", requests
    finally:
        instance.shutdown()
        instance.server_close()
        thread.join()


def test_actual_sdk_wire_and_workflow(request_for, tmp_path):
    with server() as (base_url, requests):
        profile = ReviewModelProfile(base_url=base_url, model_id="fixture", structured_output="json_schema")
        model = ReviewOpenAICompatibleModel(base_url=base_url, api_key="test-only", model="fixture", provider="local", profile=profile)
        report, _ = run_review(request_for, tmp_path / "out", model=model)
    assert report.run_status == "completed"
    assert len(report.findings) == 1
    assert requests[0]["path"] == "/v1/chat/completions"
    assert requests[0]["body"]["response_format"]["type"] == "json_schema"
    schema = requests[0]["body"]["response_format"]["json_schema"]["schema"]
    properties = schema["$defs"]["Candidate"]["properties"]
    assert properties["file_path"]["enum"] == ["driver.c"]
    assert "C-BOUNDS" in properties["rule_id"]["enum"]
    assert "nullPointer" not in properties["rule_id"]["enum"]
    assert report.usage["reported_usage"][0]["total_tokens"] == 200


def test_network_retry_counter_is_separate(request_for, tmp_path):
    with server(retry=True) as (base_url, requests):
        profile = ReviewModelProfile(base_url=base_url, model_id="fixture", network_retries=1)
        model = ReviewOpenAICompatibleModel(base_url=base_url, api_key="test-only", model="fixture", provider="local", profile=profile)
        report, _ = run_review(request_for, tmp_path / "out", model=model)
    assert report.run_status == "completed"
    assert len(requests) == 2
    assert report.usage["network_retries"] == 1
    assert report.usage["format_retries"] == 0
