"""LangChain-backed implementation of :class:`LLMClient`.

Every provider is a LangChain chat model; this class adds what the analyzers
need on top of it:

* **Structured output.** ``with_structured_output`` with the provider's native
  mechanism (Anthropic ``output_config.format``, Ollama ``format``), then a
  JSON-schema validation of the result. An answer that fails to parse or to
  validate is retried once with the error fed back; a second failure raises
  :class:`StructuredOutputError`.
* **Refusals** raise :class:`ModelRefusedError` immediately — retrying a
  safety refusal with the same input would only spend tokens.
* **Metrics.** Latency, token counts (including cache reads and writes) and an
  estimated cost per backend and model go to Prometheus.
* **Prompt caching** (Anthropic): the system prompt is sent as a block with
  ``cache_control`` so repeated analyses with the same instructions read it
  from cache. Prompts below the model's minimum cacheable length are simply
  not cached; there is no error and no write premium.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

import jsonschema  # type: ignore[import-untyped]
from langchain_core.exceptions import ModelRefusalError
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage

from platform_llm.base import LLMResult, extract_json
from platform_llm.metrics import LLMMetrics
from platform_llm.pricing import TokenUsage, estimate_cost_usd
from platform_observability import get_logger

logger = get_logger(__name__)

#: ``prompt`` = no provider-side constraint: the schema goes in the prompt and
#: the JSON object is extracted from the reply text.
StructuredMethod = Literal["json_schema", "json_mode", "function_calling", "prompt"]
#: (model id, max output tokens) -> a configured chat model.
ChatModelFactory = Callable[[str, int], BaseChatModel]

_DEFAULT_MAX_ATTEMPTS = 2


class StructuredOutputError(RuntimeError):
    """The model did not return output matching the schema."""


class ModelRefusedError(RuntimeError):
    """The model declined the request (provider safety refusal)."""


@dataclass(frozen=True, slots=True)
class BackendProfile:
    """How structured output is requested from one provider."""

    name: str
    method: StructuredMethod = "json_schema"
    #: Mark the system prompt for prompt caching (Anthropic only).
    cache_system_prompt: bool = False
    #: Spell the schema out in the prompt, for providers whose JSON mode does
    #: not take a schema.
    schema_in_prompt: bool = False
    #: ``prompt`` method only: also hand the schema to the chat model as
    #: ``output_schema``, for models that constrain output themselves (CLIs).
    schema_kwarg: bool = False


class LangChainClient:
    """Structured-output client over any LangChain chat model."""

    def __init__(
        self,
        *,
        profile: BackendProfile,
        factory: ChatModelFactory,
        metrics: LLMMetrics,
        max_attempts: int = _DEFAULT_MAX_ATTEMPTS,
    ) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be >= 1")
        self._profile = profile
        self._factory = factory
        self._metrics = metrics
        self._max_attempts = max_attempts
        self._models: dict[tuple[str, int], BaseChatModel] = {}

    @property
    def backend(self) -> str:
        return self._profile.name

    @property
    def profile(self) -> BackendProfile:
        return self._profile

    async def structured_call(
        self,
        *,
        system: str,
        user: str,
        tool_name: str,
        input_schema: dict[str, Any],
        model: str,
        max_tokens: int,
    ) -> LLMResult:
        chat = self._chat_model(model, max_tokens)
        messages: list[BaseMessage] = [
            self._system_message(system),
            HumanMessage(content=self._user_text(user, tool_name, input_schema)),
        ]

        total = TokenUsage()
        last_error = ""
        for attempt in range(1, self._max_attempts + 1):
            started = time.perf_counter()
            try:
                out = await self._invoke(chat, with_title(input_schema, tool_name), messages)
            except ModelRefusalError as exc:
                self._record(model, "refused", started, TokenUsage())
                raise ModelRefusedError(str(exc)) from exc
            except Exception:
                self._record(model, "error", started, TokenUsage())
                raise

            raw = out.get("raw")
            usage = _usage_of(raw)
            total = _add(total, usage)
            error = out.get("parsing_error")
            if isinstance(error, ModelRefusalError):
                self._record(model, "refused", started, usage)
                raise ModelRefusedError(str(error)) from error

            data, problem = _validated(out.get("parsed"), error, input_schema)
            if problem is None and data is not None:
                self._record(model, "ok", started, usage)
                return LLMResult(
                    data=data,
                    model_id=model,
                    input_tokens=total.input_tokens,
                    output_tokens=total.output_tokens,
                    cost_usd=estimate_cost_usd(model, total),
                    raw=_text_of(raw),
                )

            self._record(model, "invalid", started, usage)
            last_error = problem or "empty output"
            logger.warning(
                "llm_structured_output_invalid",
                backend=self._profile.name,
                model=model,
                tool_name=tool_name,
                attempt=attempt,
                error=last_error[:300],
            )
            messages = [
                *messages,
                HumanMessage(
                    content=(
                        f"Your previous answer did not match the required JSON schema: {last_error[:500]}. "
                        "Reply again with ONLY a JSON object that matches the schema."
                    )
                ),
            ]

        raise StructuredOutputError(
            f"{self._profile.name}/{model}: no valid {tool_name} output after {self._max_attempts} attempts: "
            f"{last_error[:300]}"
        )

    def _chat_model(self, model: str, max_tokens: int) -> BaseChatModel:
        key = (model, max_tokens)
        if key not in self._models:
            self._models[key] = self._factory(model, max_tokens)
        return self._models[key]

    async def _invoke(self, chat: BaseChatModel, schema: dict[str, Any], messages: list[BaseMessage]) -> dict[str, Any]:
        """Run one attempt; always returns ``{"raw", "parsed", "parsing_error"}``."""
        if self._profile.method == "prompt":
            model = chat.bind(output_schema=schema) if self._profile.schema_kwarg else chat
            raw = await model.ainvoke(messages)
            try:
                return {"raw": raw, "parsed": extract_json(_text_of(raw)), "parsing_error": None}
            except ValueError as exc:
                return {"raw": raw, "parsed": None, "parsing_error": exc}
        structured = chat.with_structured_output(schema, method=self._profile.method, include_raw=True)
        out = await structured.ainvoke(messages)
        return out if isinstance(out, dict) else {"raw": None, "parsed": out, "parsing_error": None}

    def _system_message(self, system: str) -> SystemMessage:
        if self._profile.cache_system_prompt:
            return SystemMessage(content=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}])
        return SystemMessage(content=system)

    def _user_text(self, user: str, tool_name: str, input_schema: dict[str, Any]) -> str:
        if not self._profile.schema_in_prompt:
            return user
        return (
            f"{user}\n\nRespond with ONLY a single JSON object for '{tool_name}' that conforms to this JSON schema. "
            f"No prose, no markdown fences:\n{json.dumps(input_schema, sort_keys=True)}"
        )

    def _record(self, model: str, outcome: str, started: float, usage: TokenUsage) -> None:
        backend = self._profile.name
        self._metrics.requests.labels(backend=backend, model=model, outcome=outcome).inc()
        self._metrics.seconds.labels(backend=backend, model=model).observe(time.perf_counter() - started)
        for kind, count in (
            ("input", usage.uncached_input_tokens),
            ("cache_read", usage.cache_read_tokens),
            ("cache_write", usage.cache_write_tokens),
            ("output", usage.output_tokens),
        ):
            if count:
                self._metrics.tokens.labels(backend=backend, model=model, kind=kind).inc(count)


def with_title(schema: dict[str, Any], name: str) -> dict[str, Any]:
    """``schema`` with a top-level ``title``, which LangChain uses as the output name."""
    if "title" in schema:
        return schema
    return {"title": name, **schema}


def _validated(
    parsed: Any, error: BaseException | None, schema: dict[str, Any]
) -> tuple[dict[str, Any] | None, str | None]:
    """(data, None) when ``parsed`` is an object matching ``schema``, else (None, reason)."""
    if error is not None:
        return None, f"{type(error).__name__}: {error}"
    if not isinstance(parsed, dict):
        return None, f"expected a JSON object, got {type(parsed).__name__}"
    try:
        jsonschema.validate(parsed, schema)
    except jsonschema.ValidationError as exc:
        location = "/".join(str(p) for p in exc.absolute_path) or "<root>"
        return None, f"{location}: {exc.message}"
    return parsed, None


def _usage_of(raw: Any) -> TokenUsage:
    if not isinstance(raw, AIMessage) or raw.usage_metadata is None:
        return TokenUsage()
    meta = raw.usage_metadata
    details = meta.get("input_token_details") or {}
    return TokenUsage(
        input_tokens=int(meta.get("input_tokens") or 0),
        output_tokens=int(meta.get("output_tokens") or 0),
        cache_read_tokens=int(details.get("cache_read") or 0),
        cache_write_tokens=int(details.get("cache_creation") or 0),
    )


def _add(a: TokenUsage, b: TokenUsage) -> TokenUsage:
    return TokenUsage(
        input_tokens=a.input_tokens + b.input_tokens,
        output_tokens=a.output_tokens + b.output_tokens,
        cache_read_tokens=a.cache_read_tokens + b.cache_read_tokens,
        cache_write_tokens=a.cache_write_tokens + b.cache_write_tokens,
    )


def _text_of(raw: Any) -> str:
    if not isinstance(raw, AIMessage):
        return ""
    content = raw.content
    if isinstance(content, str):
        return content
    return "".join(b.get("text", "") for b in content if isinstance(b, dict))
