from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import Field

from .models import Candidate, Record

DEFAULT_GUIDES = [
    {"rule_id": "C-BOUNDS", "guide": "检查指针、长度、索引及运算边界。区分有符号 UB 与合法无符号回绕的业务风险。"},
    {"rule_id": "C-LIFETIME", "guide": "检查资源生命周期、所有权、错误路径清理和未初始化使用。"},
    {"rule_id": "C-CONTRACT", "guide": "根据已提供的契约检查参数、返回值、出参。不得假定失败时必须清零或保持出参。"},
    {"rule_id": "EMBEDDED-CONTEXT", "guide": "ISR、锁、MMIO、DMA、栈和循环问题必须描述执行条件；缺少硬件或上下文时明确待验证。"},
]


class Guide(Record):
    rule_id: str = Field(min_length=1, max_length=128)
    guide: str = Field(min_length=1, max_length=4000)


class Suppression(Record):
    rule_id: str = Field(min_length=1)
    path_glob: str = Field(min_length=1)
    reason: str = Field(min_length=1)
    owner: str = Field(min_length=1)
    review_after: str = Field(min_length=1)


def _load(path: str):
    file = Path(path)
    if file.stat().st_size > 128_000:
        raise ValueError("规则文件过大")
    try:
        data = yaml.safe_load(file.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ValueError("规则／白名单 YAML 无效") from exc
    if not isinstance(data, list):
        raise ValueError("规则／白名单文件必须为 YAML 数组")
    return data


def load_guides(path: str | None) -> list[Guide]:
    guides = [Guide.model_validate(item) for item in (_load(path) if path else DEFAULT_GUIDES)]
    if not guides:
        raise ValueError("至少需要一条审查指引")
    return guides


def load_suppressions(path: str | None) -> list[Suppression]:
    import datetime

    items = [Suppression.model_validate(item) for item in _load(path)] if path else []
    for item in items:
        datetime.date.fromisoformat(item.review_after)
        if item.path_glob in {"*", "**", "**/*"} or item.rule_id == "*":
            raise ValueError("禁止全局白名单；请限定规则和文件范围")
    return items


def suppressed_by(candidate: Candidate, items: list[Suppression]):
    import datetime
    import fnmatch

    today = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).date()
    for item in items:
        if (item.rule_id == candidate.rule_id
                and fnmatch.fnmatchcase(candidate.file_path, item.path_glob)
                and today < datetime.date.fromisoformat(item.review_after)):
            return item
    return None
