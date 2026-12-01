from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from openai import APIConnectionError, APIStatusError
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..agent.llm import OpenAICompatibleModel


class ReviewModelProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Literal["local", "deepseek"] = "local"
    base_url: str
    model_id: str
    quantization: str = "unknown"
    server_version: str = "unknown"
    chat_template: str = "unknown"
    context_window: int = Field(default=32768, ge=2048)
    max_output_tokens: int | None = Field(default=None, ge=128, le=32768)
    request_timeout_sec: float = Field(default=60, gt=0, le=3600)
    network_retries: int = Field(default=0, ge=0, le=3)
    temperature: float | None = Field(default=None, ge=0, le=2)
    structured_output: Literal["prompt", "json_object", "json_schema"] = "prompt"
    reasoning_mode: Literal["default", "off", "on"] = "default"

    @model_validator(mode="after")
    def valid_endpoint(self):
        url = urlsplit(self.base_url)
        if (
            url.scheme not in {"http", "https"}
            or not url.hostname
            or url.username
            or url.password
            or url.query
            or url.fragment
        ):
            raise ValueError("base_url 必须是无凭据、查询参数和片段的 HTTP(S) 地址")
        if self.max_output_tokens is not None and self.max_output_tokens >= self.context_window:
            raise ValueError("输出预算必须小于上下文窗口")
        return self


class ReviewOpenAICompatibleModel(OpenAICompatibleModel):
    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        provider: str,
        profile: ReviewModelProfile | None = None,
    ) -> None:
        super().__init__(base_url=base_url, api_key=api_key, model=model, provider=provider)
        self.profile = profile or ReviewModelProfile(
            base_url=base_url, model_id=model, provider=provider
        )
        self.client = self.client.with_options(timeout=self.profile.request_timeout_sec)
        self.deadline: float | None = None
        self.last_call: dict = {}

    def complete(self, system: str, prompt: str, *, max_tokens: int = 512) -> str:
        return self._complete(system, prompt, max_tokens=max_tokens)

    def complete_json(self, system: str, prompt: str, *, schema: dict, max_tokens: int) -> str:
        options = {}
        if self.profile.structured_output == "json_object":
            options["response_format"] = {"type": "json_object"}
        elif self.profile.structured_output == "json_schema":
            options["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": "review_findings",
                    "strict": True,
                    "schema": schema,
                },
            }
        return self._complete(system, prompt, max_tokens=max_tokens, **options)

    def _complete(self, system: str, prompt: str, *, max_tokens: int, **options) -> str:
        if self.profile.max_output_tokens is not None and max_tokens > self.profile.max_output_tokens:
            raise ValueError("请求输出预算超过 ReviewModelProfile.max_output_tokens")
        extra = {}
        if self.provider == "deepseek":
            extra["thinking"] = {"type": "enabled" if self.profile.reasoning_mode == "on" else "disabled"}
        elif self.profile.reasoning_mode != "default":
            extra["chat_template_kwargs"] = {"enable_thinking": self.profile.reasoning_mode == "on"}
        if extra:
            options["extra_body"] = extra
        if self.profile.temperature is not None:
            options["temperature"] = self.profile.temperature
        self.last_call = {"network_retries": 0, "usage": None}
        for attempt in range(self.profile.network_retries + 1):
            remaining = (
                self.deadline - time.monotonic()
                if self.deadline
                else self.profile.request_timeout_sec
            )
            if remaining <= 0:
                raise TimeoutError("审查任务总时间预算耗尽")
            try:
                result = self.client.chat.completions.create(
                    model=self.model,
                    messages=[
                        {"role": "system", "content": system},
                        {"role": "user", "content": prompt},
                    ],
                    max_tokens=max_tokens,
                    timeout=min(remaining, self.profile.request_timeout_sec),
                    **options,
                )
                break
            except (APIConnectionError, APIStatusError) as exc:
                retryable = (
                    isinstance(exc, APIConnectionError)
                    or exc.status_code == 429
                    or exc.status_code >= 500
                )
                if not retryable or attempt == self.profile.network_retries:
                    raise
                pause = min(2 ** attempt, 4)
                if self.deadline and time.monotonic() + pause >= self.deadline:
                    raise TimeoutError("网络重试将超过审查任务预算") from exc
                self.last_call["network_retries"] += 1
                time.sleep(pause)
        if result.usage is not None:
            self.last_call["usage"] = result.usage.model_dump()
        if not result.choices:
            raise RuntimeError("模型没有返回候选结果")
        choice = result.choices[0]
        if choice.finish_reason != "stop":
            raise RuntimeError(f"模型输出未正常结束：{choice.finish_reason}")
        text = (choice.message.content or "").strip()
        if not text:
            raise RuntimeError("模型没有返回最终文本；请检查推理字段分离、模板和输出预算")
        return text


def review_model_from_env(profile_path: str | Path | None = None) -> ReviewOpenAICompatibleModel:
    provider = os.getenv("TESTCASE_LLM_PROVIDER", "local")
    if profile_path:
        profile = ReviewModelProfile.model_validate(
            json.loads(Path(profile_path).read_text(encoding="utf-8"))
        )
        provider = profile.provider
    else:
        profile = ReviewModelProfile(
            provider=provider,
            base_url=os.environ["TESTCASE_LLM_BASE_URL"],
            model_id=os.environ["TESTCASE_LLM_MODEL"],
        )
    api_key = os.getenv("TESTCASE_LLM_API_KEY", "")
    if provider == "deepseek" and not api_key:
        raise ValueError("请设置 TESTCASE_LLM_API_KEY")
    return ReviewOpenAICompatibleModel(
        provider=provider,
        base_url=profile.base_url,
        model=profile.model_id,
        api_key=api_key or "local",
        profile=profile,
    )
