import json
from types import SimpleNamespace

import pytest

from testcase_agent.review.llm import (
    ReviewModelProfile,
    ReviewOpenAICompatibleModel,
    review_model_from_env,
)
from testcase_agent.review.models import ReviewRequest
from testcase_agent.review.runner import run_review


def response(content='{"findings":[]}', finish="stop"):
    return SimpleNamespace(
        choices=[SimpleNamespace(finish_reason=finish, message=SimpleNamespace(content=content))],
        usage=None,
    )


def test_review_env_model_without_explicit_profile_allows_large_max_tokens(monkeypatch):
    monkeypatch.setenv("TESTCASE_LLM_PROVIDER", "local")
    monkeypatch.setenv("TESTCASE_LLM_BASE_URL", "http://localhost:8080/v1")
    monkeypatch.setenv("TESTCASE_LLM_MODEL", "fixture")
    model = review_model_from_env()
    calls = []

    def create(**kwargs):
        calls.append(kwargs)
        return response("literal <think>do not delete</think>")

    model.client.chat.completions.create = create
    assert model.profile.max_output_tokens is None
    assert "<think>" in model.complete("system", "prompt", max_tokens=8192)
    assert calls[0]["max_tokens"] == 8192
    assert "response_format" not in calls[0]


def test_profile_enables_schema_without_changing_text_calls():
    profile = ReviewModelProfile(
        base_url="http://localhost:8080/v1",
        model_id="fixture",
        structured_output="json_schema",
        reasoning_mode="off",
    )
    model = ReviewOpenAICompatibleModel(
        base_url=profile.base_url,
        api_key="local",
        model=profile.model_id,
        provider=profile.provider,
        profile=profile,
    )
    calls = []
    model.client.chat.completions.create = lambda **kwargs: calls.append(kwargs) or response()
    model.complete_json("system", "prompt", schema={"type": "object"}, max_tokens=2048)
    assert calls[0]["response_format"]["type"] == "json_schema"
    assert calls[0]["extra_body"]["chat_template_kwargs"]["enable_thinking"] is False


def test_explicit_profile_max_output_tokens_fails_before_model_call(request_for, tmp_path, monkeypatch):
    profile_path = tmp_path / "profile.json"
    profile_path.write_text(
        json.dumps(
            {
                "provider": "local",
                "base_url": "http://localhost:8080/v1",
                "model_id": "fixture",
                "max_output_tokens": 1024,
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        ReviewOpenAICompatibleModel,
        "complete",
        lambda *a, **kw: pytest.fail("model should not be called when output cap is exceeded"),
    )
    monkeypatch.setattr(
        ReviewOpenAICompatibleModel,
        "complete_json",
        lambda *a, **kw: pytest.fail("model should not be called when output cap is exceeded"),
    )
    request = request_for.model_copy(
        update={"model_profile": str(profile_path), "max_output_tokens": 2048}
    )
    report, _ = run_review(request, tmp_path / "out")
    assert report.run_status == "failed"
    assert report.usage["model_calls"] == 0
    assert any("max_output_tokens" in err for err in report.errors)


def test_truncated_response_is_error():
    model = ReviewOpenAICompatibleModel(
        base_url="http://localhost:8080/v1", api_key="local", model="fixture", provider="local"
    )
    model.client.chat.completions.create = lambda **kw: response(finish="length")
    with pytest.raises(RuntimeError, match="length"):
        model.complete("s", "p")


def test_profile_rejects_embedded_secrets():
    with pytest.raises(ValueError):
        ReviewModelProfile(base_url="https://user:secret@example.com/v1", model_id="fixture")


def test_env_missing_model_is_explicit(monkeypatch):
    monkeypatch.delenv("TESTCASE_LLM_MODEL", raising=False)
    monkeypatch.setenv("TESTCASE_LLM_BASE_URL", "http://localhost:8080/v1")
    with pytest.raises(KeyError):
        review_model_from_env()
