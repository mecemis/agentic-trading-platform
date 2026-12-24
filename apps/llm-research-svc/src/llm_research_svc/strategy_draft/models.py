"""Request and response of ``POST /strategy-draft``."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class DraftRequest(BaseModel):
    """A user's description of a strategy, and what they already picked."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    text: str = Field(min_length=10, max_length=2000)
    language: Literal["en", "tr"] = "en"
    symbol: str | None = Field(default=None, pattern=r"^[A-Z0-9]{2,15}-[A-Z0-9]{2,10}$")
    interval: str | None = Field(default=None, max_length=8)
    backend: str | None = Field(default=None, max_length=24)
    model: str | None = Field(default=None, max_length=64)


class DraftResponse(BaseModel):
    """A valid draft (``ok``) or the problems of the last reply. Nothing is stored."""

    ok: bool
    draft: dict[str, Any] | None = None
    lines: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    unsupported: list[str] = Field(default_factory=list)
    problems: list[str] = Field(default_factory=list)
    backend: str
    model: str
    cost_usd: float = 0.0
