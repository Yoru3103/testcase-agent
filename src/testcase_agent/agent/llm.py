import os
from typing import Protocol

from openai import OpenAI


class TextModel(Protocol):
    def complete(
        self, system: str, prompt: str, *, max_tokens: int = 512
    ) -> str: ...


class OpenAICompatibleModel:
    def __init__(
        self, *, base_url: str, api_key: str, model: str, provider: str
    ) -> None:
        self.client = OpenAI(
            base_url=base_url,
            api_key=api_key,
            timeout=60.0,
            max_retries=0,
        )
        self.model = model
        self.provider = provider

    def complete(
        self, system: str, prompt: str, *, max_tokens: int = 512
    ) -> str:
        options = {}
        if self.provider == "deepseek":
            options["extra_body"] = {"thinking": {"type": "disabled"}}

        result = self.client.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            max_tokens=max_tokens,
            **options,
        )

        if not result.choices:
            raise RuntimeError("模型没有返回候选结果")
        choice = result.choices[0]

        if choice.finish_reason != "stop":
            raise RuntimeError(f"模型输出未正常结束：{choice.finish_reason}")

        text = (choice.message.content or "").strip()
        if not text:
            raise RuntimeError("模型没有返回文本")
        return text


def model_from_env() -> TextModel:
    provider = os.getenv("TESTCASE_LLM_PROVIDER", "local")
    if provider not in {"deepseek", "local"}:
        raise ValueError(f"未知模型服务：{provider}")

    api_key = os.getenv("TESTCASE_LLM_API_KEY", "")
    if provider == "deepseek" and not api_key:
        raise ValueError("请设置 TESTCASE_LLM_API_KEY")

    return OpenAICompatibleModel(
        provider=provider,
        base_url=os.environ["TESTCASE_LLM_BASE_URL"],
        model=os.environ["TESTCASE_LLM_MODEL"],
        api_key=api_key or "local",
    )