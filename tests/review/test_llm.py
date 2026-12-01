from types import SimpleNamespace

import pytest

from testcase_agent.agent.llm import ModelProfile, OpenAICompatibleModel, model_from_env


def response(content='{"findings":[]}', finish="stop"):
    return SimpleNamespace(choices=[SimpleNamespace(finish_reason=finish, message=SimpleNamespace(content=content))], usage=None)


def test_old_textmodel_interface_and_think_literals_are_preserved():
    model = OpenAICompatibleModel(base_url="http://localhost:8080/v1", api_key="local", model="fixture", provider="local")
    calls = []
    def create(**kwargs):
        calls.append(kwargs)
        return response('literal <think>do not delete</think>')
    model.client.chat.completions.create = create
    assert "<think>" in model.complete("system", "prompt")
    assert calls[0]["max_tokens"] == 512
    assert "response_format" not in calls[0]


def test_profile_enables_schema_without_changing_text_calls():
    profile = ModelProfile(base_url="http://localhost:8080/v1", model_id="fixture", structured_output="json_schema", reasoning_mode="off")
    model = OpenAICompatibleModel(base_url=profile.base_url, api_key="local", model=profile.model_id, provider=profile.provider, profile=profile)
    calls = []
    model.client.chat.completions.create = lambda **kwargs: calls.append(kwargs) or response()
    model.complete_json("system", "prompt", schema={"type": "object"}, max_tokens=2048)
    assert calls[0]["response_format"]["type"] == "json_schema"
    assert calls[0]["extra_body"]["chat_template_kwargs"]["enable_thinking"] is False


def test_truncated_response_is_error():
    model = OpenAICompatibleModel(base_url="http://localhost:8080/v1", api_key="local", model="fixture", provider="local")
    model.client.chat.completions.create = lambda **kw: response(finish="length")
    with pytest.raises(RuntimeError, match="length"):
        model.complete("s", "p")


def test_profile_rejects_embedded_secrets():
    with pytest.raises(ValueError):
        ModelProfile(base_url="https://user:secret@example.com/v1", model_id="fixture")


def test_env_missing_model_is_explicit(monkeypatch):
    monkeypatch.delenv("TESTCASE_LLM_MODEL", raising=False)
    monkeypatch.setenv("TESTCASE_LLM_BASE_URL", "http://localhost:8080/v1")
    with pytest.raises(KeyError):
        model_from_env()
