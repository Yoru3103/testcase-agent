from types import SimpleNamespace

import pytest

from testcase_agent.agent.llm import OpenAICompatibleModel, model_from_env


def _response(content="ok", finish="stop"):
    return SimpleNamespace(
        choices=[SimpleNamespace(finish_reason=finish, message=SimpleNamespace(content=content))]
    )


def test_agent_model_allows_large_max_tokens_and_preserves_think_literals():
    model = OpenAICompatibleModel(
        base_url="http://localhost:8080/v1", api_key="local", model="fixture", provider="local"
    )
    calls = []

    def create(**kwargs):
        calls.append(kwargs)
        return _response("literal <think>do not delete</think>")

    model.client.chat.completions.create = create
    assert "<think>" in model.complete("system", "prompt", max_tokens=8192)
    assert calls[0]["max_tokens"] == 8192
    assert "response_format" not in calls[0]


def test_agent_model_truncated_response_is_error():
    model = OpenAICompatibleModel(
        base_url="http://localhost:8080/v1", api_key="local", model="fixture", provider="local"
    )
    model.client.chat.completions.create = lambda **kw: _response(finish="length")
    with pytest.raises(RuntimeError, match="length"):
        model.complete("s", "p")


def test_agent_model_from_env_missing_model_is_explicit(monkeypatch):
    monkeypatch.delenv("TESTCASE_LLM_MODEL", raising=False)
    monkeypatch.setenv("TESTCASE_LLM_BASE_URL", "http://localhost:8080/v1")
    with pytest.raises(KeyError):
        model_from_env()
