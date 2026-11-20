"""Pure normalization helpers shared by ingestion adapters."""

from __future__ import annotations

import hashlib
import re
from typing import Protocol

from llm_research_svc.models import EventCandidate


class IngestAdapter(Protocol):
    """A source of pre-classification event candidates."""

    name: str

    async def fetch(self) -> list[EventCandidate]:
        """Return current candidate events (fail-soft — never raises)."""
        ...


def content_hash(*parts: str) -> str:
    """Stable short hash over content parts — the LLM cache key + dedup input."""
    material = "".join(p.strip() for p in parts)
    return hashlib.sha256(material.encode()).hexdigest()[:16]


def base_ticker(symbol: str) -> str:
    """'BTC-USDT' -> 'BTC'."""
    return symbol.split("-", 1)[0].upper()


def guess_symbols(text: str, universe: list[str]) -> list[str]:
    """Best-effort symbol detection: match base tickers as whole words.

    ``universe`` is a list of platform symbols (e.g. 'BTC-USDT'). Returns the
    subset whose base ticker appears as a standalone token in ``text``.
    Conservative on purpose — the LLM refines symbols downstream.
    """
    upper = text.upper()
    found: list[str] = []
    for symbol in universe:
        ticker = base_ticker(symbol)
        if re.search(rf"\b{re.escape(ticker)}\b", upper):
            found.append(symbol)
    return found
