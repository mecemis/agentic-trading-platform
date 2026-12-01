"""Before/after measurement of the LLM layer on the event classifier.

Runs the real :class:`~llm_research_svc.classifier.EventClassifier` (classify,
then self-critique) over a fixed set of labelled events twice per backend and
model: once on the pre-LangChain ``httpx`` client (``baseline_*_client.py``)
and once on the current :class:`LangChainClient`. Both see the same events,
the same prompts and the same model; only the LLM layer differs.

Per pipeline it reports:

* **pipeline success** — events that produced a signal draft (a bad model
  answer makes the classifier drop the event);
* **schema-valid answers** — model answers that matched the JSON schema on the
  first try, and after the client's own handling (the LangChain client
  validates and retries once; the baseline returns whatever it got);
* **direction / event-type accuracy** against the labels (a dropped event
  counts as a miss);
* **latency** per event (both passes) and **tokens** per event.

The order of the two pipelines alternates per event so neither always gets a
warm prompt cache. Usage::

    PYTHONPATH=apps/llm-research-svc/src uv run python apps/llm-research-svc/evals/before_after.py \\
        --backend ollama --model qwen2.5:7b

Cloudflare needs ``LLM_RESEARCH_CLOUDFLARE_ACCOUNT_ID`` and
``LLM_RESEARCH_CLOUDFLARE_API_TOKEN`` in the environment and spends Workers AI
neurons.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import re
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
for _path in (_HERE.parent / "src", _HERE):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

# platform_config must load before platform_observability (see tests/conftest.py).
# isort: off
import platform_config  # noqa: E402, F401

# isort: on

import jsonschema  # type: ignore[import-untyped]  # noqa: E402
from baseline_cloudflare_client import BaselineCloudflareClient  # noqa: E402
from baseline_ollama_client import BaselineOllamaClient  # noqa: E402
from llm_research_svc.classifier import EventClassifier  # noqa: E402
from llm_research_svc.config import LLMResearchSettings  # noqa: E402
from llm_research_svc.llm.base import LLMClient, LLMResult  # noqa: E402
from llm_research_svc.llm.cache import InMemoryCache  # noqa: E402
from llm_research_svc.llm.langchain_client import LangChainClient  # noqa: E402
from llm_research_svc.llm.providers import (  # noqa: E402
    CLOUDFLARE,
    OLLAMA,
    cloudflare_factory,
    has_cloudflare_credentials,
    ollama_factory,
)
from llm_research_svc.models import EventCandidate  # noqa: E402
from prometheus_client import REGISTRY  # noqa: E402

EVENTS_PATH = _HERE / "classify_events.json"
RESULTS_DIR = _HERE / "results"
BACKENDS = ("ollama", "cloudflare")


@dataclass(frozen=True, slots=True)
class LabelledEvent:
    event_id: str
    candidate: EventCandidate
    expected_direction: str
    expected_types: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CallRecord:
    """One ``structured_call`` as the classifier saw it."""

    tool: str
    seconds: float
    input_tokens: int
    output_tokens: int
    first_try_valid: bool
    valid: bool
    error: str | None = None


@dataclass(frozen=True, slots=True)
class EventOutcome:
    event_id: str
    ok: bool
    direction: str | None
    event_type: str | None
    direction_correct: bool
    type_correct: bool
    seconds: float
    calls: tuple[CallRecord, ...] = field(default_factory=tuple)

    @property
    def input_tokens(self) -> int:
        return sum(c.input_tokens for c in self.calls)

    @property
    def output_tokens(self) -> int:
        return sum(c.output_tokens for c in self.calls)


def load_events(path: Path = EVENTS_PATH) -> list[LabelledEvent]:
    raw = json.loads(path.read_text())
    observed_at = datetime.fromisoformat(raw["observed_at"])
    return [
        LabelledEvent(
            event_id=item["id"],
            candidate=EventCandidate(
                candidate_id=item["id"],
                title=item["title"],
                body=item["body"],
                source="eval",
                observed_at=observed_at,
                source_hashes=[item["id"]],
                symbols=list(item.get("symbols", [])),
            ),
            expected_direction=item["expected_direction"],
            expected_types=tuple(item["expected_types"]),
        )
        for item in raw["events"]
    ]


def schema_valid(data: Any, schema: dict[str, Any]) -> bool:
    try:
        jsonschema.validate(data, schema)
    except jsonschema.ValidationError:
        return False
    return True


def invalid_answers(backend: str, model: str) -> float:
    """How many answers the LangChain client has rejected so far (from its Prometheus counter)."""
    labels = {"backend": backend, "model": model, "outcome": "invalid"}
    return REGISTRY.get_sample_value("llm_research_llm_requests_total", labels) or 0.0


def _no_retries() -> float:
    return 0.0


class RecordingClient:
    """Wraps an :class:`LLMClient` and records every call made through it."""

    def __init__(self, inner: LLMClient, rejected_so_far: Callable[[], float] = _no_retries) -> None:
        self._inner = inner
        self._rejected_so_far = rejected_so_far
        self.calls: list[CallRecord] = []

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
        rejected_before = self._rejected_so_far()
        started = time.perf_counter()
        try:
            result = await self._inner.structured_call(
                system=system,
                user=user,
                tool_name=tool_name,
                input_schema=input_schema,
                model=model,
                max_tokens=max_tokens,
            )
        except Exception as exc:
            self.calls.append(
                CallRecord(
                    tool=tool_name,
                    seconds=time.perf_counter() - started,
                    input_tokens=0,
                    output_tokens=0,
                    first_try_valid=False,
                    valid=False,
                    error=f"{type(exc).__name__}: {str(exc)[:200]}",
                )
            )
            raise
        valid = schema_valid(result.data, input_schema)
        retried = self._rejected_so_far() > rejected_before
        self.calls.append(
            CallRecord(
                tool=tool_name,
                seconds=time.perf_counter() - started,
                input_tokens=result.input_tokens,
                output_tokens=result.output_tokens,
                first_try_valid=valid and not retried,
                valid=valid,
            )
        )
        return result


@dataclass(frozen=True, slots=True)
class Pipeline:
    name: str
    client: LLMClient
    rejected_so_far: Callable[[], float] = _no_retries


def build_pipelines(backend: str, model: str, settings: LLMResearchSettings) -> tuple[Pipeline, Pipeline]:
    """(before, after) for ``backend``."""
    if backend == "ollama":
        return (
            Pipeline(
                "before", BaselineOllamaClient(base_url=settings.ollama_base_url, timeout_s=settings.llm_timeout_s)
            ),
            Pipeline(
                "after",
                LangChainClient(profile=OLLAMA, factory=ollama_factory(settings)),
                lambda: invalid_answers("ollama", model),
            ),
        )
    if backend == "cloudflare":
        if not has_cloudflare_credentials(settings):
            raise SystemExit("cloudflare: set LLM_RESEARCH_CLOUDFLARE_ACCOUNT_ID and LLM_RESEARCH_CLOUDFLARE_API_TOKEN")
        return (
            Pipeline(
                "before",
                BaselineCloudflareClient(
                    account_id=settings.cloudflare_account_id,
                    api_token=settings.cloudflare_api_token,
                    timeout_s=settings.llm_timeout_s,
                ),
            ),
            Pipeline(
                "after",
                LangChainClient(profile=CLOUDFLARE, factory=cloudflare_factory(settings)),
                lambda: invalid_answers("cloudflare", model),
            ),
        )
    raise ValueError(f"unknown backend {backend!r}")


async def classify_one(pipeline: Pipeline, event: LabelledEvent, model: str) -> EventOutcome:
    recorder = RecordingClient(pipeline.client, pipeline.rejected_so_far)
    classifier = EventClassifier(
        llm=recorder,
        cache=InMemoryCache(),
        classify_model=model,
        critique_model=model,
        prompt_version="eval",
    )
    started = time.perf_counter()
    result = await classifier.classify(event.candidate)
    seconds = time.perf_counter() - started
    draft = result.draft
    direction = draft.direction.value if draft else None
    event_type = draft.event_type.value if draft else None
    return EventOutcome(
        event_id=event.event_id,
        ok=draft is not None,
        direction=direction,
        event_type=event_type,
        direction_correct=direction == event.expected_direction,
        type_correct=event_type in event.expected_types,
        seconds=seconds,
        calls=tuple(recorder.calls),
    )


def percentile(values: list[float], q: float) -> float:
    """Nearest-rank percentile; 0.0 for no values."""
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(1, math.ceil(q / 100 * len(ordered)))
    return ordered[rank - 1]


def _rate(hits: int, total: int) -> float:
    return hits / total if total else 0.0


def summarize(outcomes: list[EventOutcome]) -> dict[str, float]:
    n = len(outcomes)
    calls = [c for o in outcomes for c in o.calls]
    latencies = [o.seconds for o in outcomes]
    return {
        "events": n,
        "calls": len(calls),
        "call_errors": sum(c.error is not None for c in calls),
        "pipeline_success": _rate(sum(o.ok for o in outcomes), n),
        "schema_valid_first_try": _rate(sum(c.first_try_valid for c in calls), len(calls)),
        "schema_valid_final": _rate(sum(c.valid for c in calls), len(calls)),
        "direction_accuracy": _rate(sum(o.direction_correct for o in outcomes), n),
        "event_type_accuracy": _rate(sum(o.type_correct for o in outcomes), n),
        "latency_p50_s": percentile(latencies, 50),
        "latency_p95_s": percentile(latencies, 95),
        "input_tokens_per_event": _rate(sum(o.input_tokens for o in outcomes), n),
        "output_tokens_per_event": _rate(sum(o.output_tokens for o in outcomes), n),
    }


_ROWS: tuple[tuple[str, str, str], ...] = (
    ("pipeline_success", "Events with a signal draft", "pct"),
    ("schema_valid_first_try", "Schema-valid answers, first try", "pct"),
    ("schema_valid_final", "Schema-valid answers, final", "pct"),
    ("direction_accuracy", "Direction accuracy", "pct"),
    ("event_type_accuracy", "Event-type accuracy", "pct"),
    ("latency_p50_s", "Latency per event, p50", "sec"),
    ("latency_p95_s", "Latency per event, p95", "sec"),
    ("input_tokens_per_event", "Input tokens per event", "int"),
    ("output_tokens_per_event", "Output tokens per event", "int"),
)


def _fmt(value: float, kind: str) -> str:
    if kind == "pct":
        return f"{value * 100:.0f}%"
    if kind == "sec":
        return f"{value:.1f} s"
    return f"{value:.0f}"


def render_markdown(report: dict[str, Any]) -> str:
    before, after = report["before"], report["after"]
    lines = [
        f"**{report['backend']} / `{report['model']}`**, {before['events']} events",
        "",
        "| | Before (httpx) | After (LangChain) |",
        "|---|---|---|",
    ]
    lines += [f"| {label} | {_fmt(before[key], kind)} | {_fmt(after[key], kind)} |" for key, label, kind in _ROWS]
    return "\n".join(lines)


async def _warm_up(pipeline: Pipeline, model: str) -> None:
    """Load the model into memory so the first measured event is not a cold start."""
    await pipeline.client.structured_call(
        system="Reply with JSON.",
        user="Say ok.",
        tool_name="ok",
        input_schema={"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]},
        model=model,
        max_tokens=16,
    )


async def run(backend: str, model: str, events: list[LabelledEvent], settings: LLMResearchSettings) -> dict[str, Any]:
    before, after = build_pipelines(backend, model, settings)
    if backend == "ollama":
        await _warm_up(before, model)
    outcomes: dict[str, list[EventOutcome]] = {before.name: [], after.name: []}
    for index, event in enumerate(events):
        order = (before, after) if index % 2 == 0 else (after, before)
        for pipeline in order:
            outcome = await classify_one(pipeline, event, model)
            outcomes[pipeline.name].append(outcome)
            print(
                f"{pipeline.name:6} {event.event_id:24} ok={outcome.ok!s:5} dir={outcome.direction} "
                f"type={outcome.event_type} {outcome.seconds:.1f}s",
                flush=True,
            )
    return {
        "backend": backend,
        "model": model,
        "before": summarize(outcomes[before.name]),
        "after": summarize(outcomes[after.name]),
        "per_event": {name: [asdict(o) for o in items] for name, items in outcomes.items()},
    }


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else None)
    parser.add_argument("--backend", choices=BACKENDS, required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--limit", type=int, default=0, help="only the first N events (0 = all)")
    args = parser.parse_args(argv)

    events = load_events()
    if args.limit:
        events = events[: args.limit]
    report = asyncio.run(run(args.backend, args.model, events, LLMResearchSettings()))

    RESULTS_DIR.mkdir(exist_ok=True)
    out = RESULTS_DIR / f"{_slug(args.backend)}-{_slug(args.model)}.json"
    out.write_text(json.dumps(report, indent=2) + "\n")
    print(f"\n{render_markdown(report)}\n\nwrote {out}")


if __name__ == "__main__":
    main()
