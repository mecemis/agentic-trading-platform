"""LLM sources an operator adds at runtime: OpenAI-compatible APIs only.

A custom source is a name, a base URL and the models it may serve; it reaches
the server through the same :class:`LangChainClient` as the built-in backends.
Only HTTP APIs can be added this way. A command-line tool cannot: the
dashboard's requests pass through a gateway that authenticates no caller, so a
configurable command would let anyone who reaches the dashboard run programs on
the server.

The API key never passes through the dashboard. It is read from the
environment variable ``LLM_KEY_<NAME>`` (``groq`` -> ``LLM_KEY_GROQ``). The
variable's name is derived, not typed in: a free-form name would let a caller
pick any secret in the environment (``SECURITY_JWT_SECRET``) and send it to a
URL of their choosing. Local servers (vLLM, LM Studio, llama.cpp) need no key.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from typing import Literal
from urllib.parse import urlsplit

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, ConfigDict, SecretStr, field_validator

from platform_llm.langchain_client import BackendProfile, LangChainClient
from platform_llm.metrics import LLMMetrics
from platform_llm.providers import BACKENDS

SourceOutputMode = Literal["json_schema", "prompt"]

#: Lowercase slug: it names a metrics label and an environment variable.
NAME_PATTERN = re.compile(r"^[a-z][a-z0-9-]{1,31}$")
MAX_MODELS = 20
MAX_MODEL_NAME = 100
MAX_URL_LENGTH = 300
KEY_ENV_PREFIX = "LLM_KEY_"
#: Local OpenAI-compatible servers take no key, but the client requires one.
_NO_KEY = "unused"
_MAX_RETRIES = 2


class CustomSource(BaseModel):
    """One OpenAI-compatible API the operator added."""

    model_config = ConfigDict(frozen=True)

    name: str
    base_url: str
    models: tuple[str, ...]
    structured_output: SourceOutputMode = "json_schema"

    @field_validator("name")
    @classmethod
    def _check_name(cls, name: str) -> str:
        if name in BACKENDS:
            raise ValueError(f"{name!r} is a built-in backend; pick another name")
        if not NAME_PATTERN.fullmatch(name):
            raise ValueError("name must be 2-32 characters: lowercase letters, digits and '-', starting with a letter")
        return name

    @field_validator("base_url")
    @classmethod
    def _check_base_url(cls, url: str) -> str:
        url = url.strip()
        if len(url) > MAX_URL_LENGTH:
            raise ValueError(f"base_url is longer than {MAX_URL_LENGTH} characters")
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("base_url must be an http(s) URL with a host")
        if parts.username or parts.password:
            raise ValueError("base_url must not carry credentials; the key comes from the environment")
        if parts.query or parts.fragment:
            raise ValueError("base_url must not have a query or fragment")
        return url

    @field_validator("models", mode="before")
    @classmethod
    def _check_models(cls, models: object) -> tuple[str, ...]:
        if not isinstance(models, list | tuple):
            raise ValueError("models must be a list")
        names = tuple(str(m).strip() for m in models)
        if not 1 <= len(names) <= MAX_MODELS:
            raise ValueError(f"give 1 to {MAX_MODELS} models")
        if any(not n or len(n) > MAX_MODEL_NAME for n in names):
            raise ValueError(f"model names must be 1 to {MAX_MODEL_NAME} characters")
        if len(set(names)) != len(names):
            raise ValueError("model names must be distinct")
        return names


def key_env_name(name: str) -> str:
    """The environment variable that holds ``name``'s API key."""
    return KEY_ENV_PREFIX + name.upper().replace("-", "_")


def source_api_key(name: str, *, environ: Mapping[str, str] | None = None) -> str:
    """``name``'s API key, or "" when the source needs none (or it is not set)."""
    env = os.environ if environ is None else environ
    return env.get(key_env_name(name), "")


def build_source_client(
    source: CustomSource,
    *,
    timeout_s: float,
    metrics: LLMMetrics,
    environ: Mapping[str, str] | None = None,
) -> LangChainClient:
    """A client for ``source``; the key is read now, from the environment."""
    api_key = source_api_key(source.name, environ=environ) or _NO_KEY
    if source.structured_output == "prompt":
        profile = BackendProfile(name=source.name, method="prompt", schema_in_prompt=True)
    else:
        profile = BackendProfile(name=source.name, method="json_schema")

    def build(model: str, max_tokens: int) -> BaseChatModel:
        return ChatOpenAI(
            model=model,
            base_url=source.base_url,
            api_key=SecretStr(api_key),
            max_completion_tokens=max_tokens,
            timeout=timeout_s,
            max_retries=_MAX_RETRIES,
        )

    return LangChainClient(profile=profile, factory=build, metrics=metrics)
