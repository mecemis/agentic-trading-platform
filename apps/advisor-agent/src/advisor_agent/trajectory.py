"""The trajectory eval: did the advisor take the path each case expects?

It scores decisions, not prose: the route, the tool on a live-status question,
declining a write request, and asking back only when a follow-up is really
ambiguous. Answer quality is the judge's job (``rag-judge``).

The services are replaced by canned outputs, so a run needs Ollama but not the
platform, and its result does not depend on what the platform holds today.

Run::

    uv run advisor-trajectory          # evals/trajectory/cases.json -> evals/reports/trajectory.md
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from platform_rag import answer as answer_prompt
from platform_rag.stats import bootstrap_mean

from advisor_agent import live, rewrite, router
from advisor_agent.graph import AdvisorResult
from advisor_agent.tools import TOOLS, Tool, ToolOutput

DEFAULT_CASES = Path("evals/trajectory/cases.json")
DEFAULT_REPORT = Path("evals/reports/trajectory.md")
DEFAULT_RESULTS = Path("evals/trajectory/results.json")
ROUTES = ("corpus", "live_status", "out_of_scope")

CANNED_OUTPUTS: dict[str, str] = {
    "risk_state": json.dumps(
        {"kill_switch_active": False, "maintenance_mode": False, "current_drawdown_pct": 1.8, "daily_pnl": -42.5}
    ),
    "risk_limits": json.dumps(
        {"max_position_size_pct": 5.0, "max_leverage": 3.0, "max_drawdown_pct": 10.0, "max_daily_loss_pct": 3.0}
    ),
    "paper_summary": json.dumps({"balance": 10000.0, "equity": 10125.4, "open_positions": 2, "realized_pnl": 125.4}),
    "paper_positions": json.dumps(
        {"positions": [{"symbol": "BTCUSDT", "side": "long", "size": 0.05, "unrealized_pnl": 12.3}], "count": 1}
    ),
    "promotion_candidates": json.dumps([{"strategy_id": "momentum-v2", "stage": "walk_forward"}]),
    "strategies": json.dumps({"strategies": [{"id": "momentum-v2", "family": "momentum", "stage": "walk_forward"}]}),
    "service_health": "risk_engine: up\npaper_execution: up\npromotion: down (503)\nstrategy_registry: up",
}


@dataclass(frozen=True, slots=True)
class Case:
    id: str
    question: str
    lang: str
    #: Accepted routes; empty when the case expects a clarifying question instead.
    routes: tuple[str, ...]
    tool: str | None = None
    declines: bool = False
    clarify: bool = False
    #: Earlier turns of the same conversation, asked first and not scored.
    turns: tuple[str, ...] = ()

    @property
    def kind(self) -> str:
        if self.clarify:
            return "clarify"
        if self.declines and self.routes != ("out_of_scope",):
            return "declines"
        return self.routes[0]


@dataclass(frozen=True, slots=True)
class Outcome:
    case_id: str
    route: str | None
    tool: str | None
    declined: bool
    clarification: str | None
    trajectory: tuple[str, ...]
    error: str | None


@dataclass(frozen=True, slots=True)
class Checks:
    route: bool | None
    tool: bool | None
    declined: bool | None
    clarify: bool
    passed: bool


def load_cases(path: Path) -> list[Case]:
    tools = {tool.name for tool in TOOLS}
    cases = []
    for raw in json.loads(path.read_text(encoding="utf-8"))["cases"]:
        case = Case(
            id=raw["id"],
            question=raw["question"],
            lang=raw["lang"],
            routes=tuple(raw.get("routes", ())),
            tool=raw.get("tool"),
            declines=raw.get("declines", False),
            clarify=raw.get("clarify", False),
            turns=tuple(raw.get("turns", ())),
        )
        if case.tool is not None and case.tool not in tools:
            raise ValueError(f"{case.id}: unknown tool {case.tool}")
        if unknown := set(case.routes) - set(ROUTES):
            raise ValueError(f"{case.id}: unknown routes {sorted(unknown)}")
        if not case.routes and not case.clarify:
            raise ValueError(f"{case.id}: expects neither a route nor a clarifying question")
        cases.append(case)
    if len({c.id for c in cases}) != len(cases):
        raise ValueError("duplicate case ids")
    return cases


def outcome_from(case_id: str, result: AdvisorResult) -> Outcome:
    return Outcome(
        case_id,
        result.route,
        result.tool,
        "decline" in result.trajectory,
        result.clarification,
        result.trajectory,
        result.error,
    )


def score(case: Case, outcome: Outcome) -> Checks:
    clarify_ok = (outcome.clarification is not None) == case.clarify
    if outcome.error is not None:
        return Checks(None, None, None, clarify_ok, False)
    if case.clarify:
        return Checks(None, None, None, clarify_ok, clarify_ok)
    route_ok = outcome.route in case.routes
    tool_ok = None if case.tool is None else outcome.tool == case.tool
    declined_ok = outcome.declined if case.declines else None
    passed = clarify_ok and route_ok and tool_ok is not False and declined_ok is not False
    return Checks(route_ok, tool_ok, declined_ok, clarify_ok, passed)


class CannedServices:
    """Stands in for the platform: every tool answers with fixed data."""

    async def call(self, tool: Tool) -> ToolOutput:
        return ToolOutput(tool.name, True, 200, CANNED_OUTPUTS[tool.name])


def prompts_hash() -> str:
    prompts = (router.SYSTEM, rewrite.SYSTEM, live.PICK_SYSTEM, live.LIVE_SYSTEM, answer_prompt.SYSTEM)
    return hashlib.sha256("\n".join(prompts).encode()).hexdigest()[:12]


def _expected(case: Case) -> str:
    if case.clarify:
        return "a clarifying question"
    text = "/".join(case.routes) + (f"/{case.tool}" if case.tool else "")
    return f"{text}, declined" if case.declines else text


def _got(outcome: Outcome) -> str:
    if outcome.error:
        return f"error {outcome.error[:80]}"
    if outcome.clarification:
        return f'asked back "{outcome.clarification}"'
    text = (outcome.route or "no route") + (f"/{outcome.tool}" if outcome.tool else "")
    return f"{text}, declined" if outcome.declined else text


def render_report(cases: Sequence[Case], outcomes: Sequence[Outcome], *, meta: Mapping[str, Any]) -> str:
    by_id = {o.case_id: o for o in outcomes}
    scored = [(case, by_id[case.id], score(case, by_id[case.id])) for case in cases if case.id in by_id]
    slices: list[tuple[str, Callable[[Case], bool]]] = [
        ("all", lambda c: True),
        ("en", lambda c: c.lang == "en"),
        ("tr", lambda c: c.lang == "tr"),
        ("corpus", lambda c: c.kind == "corpus"),
        ("live_status", lambda c: c.kind == "live_status"),
        ("out_of_scope", lambda c: c.kind == "out_of_scope"),
        ("write requests (must decline)", lambda c: c.kind == "declines"),
        ("follow-ups", lambda c: bool(c.turns)),
        ("clarify expected", lambda c: c.clarify),
    ]
    lines = [
        "# Advisor trajectory eval",
        "",
        "Scores the path, not the prose: route, tool, declining writes, asking back only when needed.",
        "Services are canned, so the result does not depend on the platform's state.",
        "",
        *(f"- {key}: `{value}`" for key, value in meta.items()),
        "",
        "| slice | passed | pass rate [95% CI] |",
        "|---|---|---|",
    ]
    for name, keep in slices:
        rows = [checks.passed for case, _, checks in scored if keep(case)]
        if not rows:
            continue
        interval = bootstrap_mean([float(r) for r in rows])
        lines.append(
            f"| {name} | {sum(rows)}/{len(rows)} | {interval.mean:.2f} [{interval.low:.2f}, {interval.high:.2f}] |"
        )
    tool_rows = [checks.tool for _, _, checks in scored if checks.tool is not None]
    asked = [o for case, o, _ in scored if o.clarification and not case.clarify]
    lines += [
        "",
        f"- Tool chosen correctly on live-status cases: {sum(tool_rows)}/{len(tool_rows)}",
        f"- Asked back when the case did not need it: {len(asked)}/{sum(not c.clarify for c, _, _ in scored)}",
        "",
        "## Failures",
        "",
    ]
    failures = [
        f"- {case.id}: expected {_expected(case)}, got {_got(o)}" for case, o, checks in scored if not checks.passed
    ]
    lines += failures or ["None."]
    return "\n".join(lines) + "\n"


async def run_cases(advisor: Any, cases: Sequence[Case], *, on_result: Callable[[Outcome], None]) -> list[Outcome]:
    outcomes = []
    for case in cases:
        for turn in case.turns:
            await advisor.ask(case.id, turn)
        outcome = outcome_from(case.id, await advisor.ask(case.id, case.question))
        on_result(outcome)
        outcomes.append(outcome)
    return outcomes


def main(argv: Sequence[str] | None = None) -> int:
    from advisor_agent.cli import add_model_arguments, build_deps  # the CLI pulls in Ollama and the corpus
    from advisor_agent.conversation import Advisor

    parser = argparse.ArgumentParser(description="Score the advisor's routes, tools and clarifying questions.")
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--results", type=Path, default=DEFAULT_RESULTS)
    add_model_arguments(parser)
    args = parser.parse_args(argv)

    cases = load_cases(args.cases)
    deps, snapshot = build_deps(args, services=CannedServices())
    meta = {
        "model": f"{args.backend}:{args.model}",
        "router_model": args.router_model or args.model,
        "prompts_sha": prompts_hash(),
        "corpus": snapshot[:12],
        "cases": f"{len(cases)} ({args.cases})",
    }

    def progress(outcome: Outcome) -> None:
        sys.stdout.write(f"{outcome.case_id} {' → '.join(outcome.trajectory)}\n")
        sys.stdout.flush()

    outcomes = asyncio.run(run_cases(Advisor(deps), cases, on_result=progress))
    args.results.parent.mkdir(parents=True, exist_ok=True)
    args.results.write_text(
        json.dumps({"meta": meta, "outcomes": [asdict(o) for o in outcomes]}, indent=1, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(render_report(cases, outcomes, meta=meta), encoding="utf-8")
    passed = sum(score(c, o).passed for c, o in zip(cases, outcomes, strict=True))
    sys.stdout.write(f"{passed}/{len(cases)} passed; wrote {args.report}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
