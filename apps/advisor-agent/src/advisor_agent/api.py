"""The advisor over HTTP.

    POST /api/v1/advisor/ask    {"question": "...", "thread_id": optional}
    POST /api/v1/advisor/reply  {"thread_id": "...", "text": "..."}   (after a clarifying question)

Callers need a token that grants ``read:dashboard`` (a viewer is enough). A
conversation is keyed by the caller's subject as well as the thread id, so one
caller cannot continue, or read back through follow-ups, another's thread even
with its id. Input is validated before any model call, and the standard
hardening (rate limit, metrics, health) applies; model calls are slow and
costly, so the rate limit is tight.
"""

from __future__ import annotations

from dataclasses import asdict
from uuid import uuid4

from fastapi import Depends, FastAPI
from platform_security import AuthenticatedPrincipal, JWTSettings, Permission, require_scopes
from pydantic import BaseModel, Field

from advisor_agent.conversation import Conversation
from advisor_agent.graph import AdvisorResult
from advisor_agent.prompts import fingerprint
from advisor_agent.telemetry import Usage
from platform_observability.app_scaffold import apply_standard_hardening

MAX_QUESTION_CHARS = 2000
THREAD_ID = r"^[A-Za-z0-9_-]{1,64}$"
RATE_LIMIT_REQUESTS = 30
RATE_LIMIT_WINDOW_S = 60.0


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=MAX_QUESTION_CHARS)
    thread_id: str | None = Field(default=None, pattern=THREAD_ID)


class ReplyRequest(BaseModel):
    thread_id: str = Field(pattern=THREAD_ID)
    text: str = Field(min_length=1, max_length=MAX_QUESTION_CHARS)


class CallInfo(BaseModel):
    node: str
    model: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    seconds: float


class UsageInfo(BaseModel):
    input_tokens: int
    output_tokens: int
    cost_usd: float
    seconds: float
    calls: list[CallInfo]


class AdvisorResponse(BaseModel):
    thread_id: str
    answer: str | None
    citations: list[str]
    refused: bool
    route: str | None
    trajectory: list[str]
    tool: str | None
    clarification: str | None
    error: str | None
    #: The prompt registry's fingerprint: which instructions produced this answer.
    prompts: str
    #: Every model call of the turn, with tokens, cost and seconds.
    usage: UsageInfo | None = None
    #: The OpenTelemetry trace of the turn, when tracing is on.
    trace_id: str | None = None


def _response(thread_id: str, result: AdvisorResult) -> AdvisorResponse:
    answer = result.answer
    return AdvisorResponse(
        thread_id=thread_id,
        answer=answer.text if answer else None,
        citations=list(answer.citations) if answer else [],
        refused=answer.refused if answer else False,
        route=result.route,
        trajectory=list(result.trajectory),
        tool=result.tool,
        clarification=result.clarification,
        error=result.error,
        prompts=fingerprint(),
        usage=_usage(result.usage),
        trace_id=result.trace_id,
    )


def _usage(usage: Usage | None) -> UsageInfo | None:
    if usage is None:
        return None
    return UsageInfo(
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        cost_usd=usage.cost_usd,
        seconds=usage.seconds,
        calls=[CallInfo(**asdict(call)) for call in usage.calls],
    )


def _thread_key(principal: AuthenticatedPrincipal, thread_id: str) -> str:
    return f"{principal.subject}:{thread_id}"


def build_app(advisor: Conversation, *, jwt_settings: JWTSettings, tracing: bool = False) -> FastAPI:
    """``tracing`` exports spans over OTLP (``OTEL_EXPORTER_OTLP_ENDPOINT``, default localhost:4318)."""
    app = FastAPI(title="advisor-agent", version="0.1.0")
    apply_standard_hardening(
        app,
        service_name="advisor-agent",
        version="0.1.0",
        rate_limit_requests=RATE_LIMIT_REQUESTS,
        rate_limit_window_seconds=RATE_LIMIT_WINDOW_S,
        enable_tracing=tracing,
    )
    reader = Depends(require_scopes(Permission.READ_DASHBOARD, settings=jwt_settings))

    @app.post("/api/v1/advisor/ask", response_model=AdvisorResponse)
    async def ask(request: AskRequest, principal: AuthenticatedPrincipal = reader) -> AdvisorResponse:
        thread_id = request.thread_id or uuid4().hex
        result = await advisor.ask(_thread_key(principal, thread_id), request.question)
        return _response(thread_id, result)

    @app.post("/api/v1/advisor/reply", response_model=AdvisorResponse)
    async def reply(request: ReplyRequest, principal: AuthenticatedPrincipal = reader) -> AdvisorResponse:
        result = await advisor.reply(_thread_key(principal, request.thread_id), request.text)
        return _response(request.thread_id, result)

    return app
