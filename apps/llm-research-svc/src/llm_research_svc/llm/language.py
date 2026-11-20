"""Output-language directive shared by the user-facing prose producers (i18n P2).

Single-pass localization: when a request carries ``language="tr"`` the producer
appends one shared Turkish directive to its system prompt and suffixes its
``prompt_version`` with ``-tr``. The suffix is load-bearing, not cosmetic — the
analysis cache keys on ``prompt_version`` (a TR request can never return a
cached EN read) and calibration already segments by it.

Enum fields, JSON keys and numbers are schema-constrained and stay English by
construction; the directive only redirects the free-text fields. The glossary
contract (which trading terms stay English inside Turkish sentences) lives in
``docs/i18n/GLOSSARY.md`` and is inlined here for the model.
"""

from __future__ import annotations

from typing import Literal

__all__ = [
    "DEFAULT_LANGUAGE",
    "Language",
    "language_of_prompt_version",
    "localize_system",
    "localized_prompt_version",
]

Language = Literal["en", "tr"]

DEFAULT_LANGUAGE: Language = "en"

_TR_SUFFIX = "-tr"

_TURKISH_DIRECTIVE = (
    "Language: write every free-text field (summary, reasoning, rationale, thesis, "
    "technical_read, news_read, notes, invalidation, key_drivers, risk_events, "
    "discounted, article_facts, bull_case, bear_case, metrics_read, catalysts, "
    "risks, agreements, conflicts, and any other prose field) in TURKISH.\n"
    "- Keep standard trading/finance terms in English exactly as Turkish traders "
    "use them: long, short, funding, basis, spread, breakout, trailing stop, "
    "stop-loss, take-profit, maker, taker, margin, leverage, momentum, range, "
    "drawdown, RSI, EMA, ATR, pivot. Use them inside Turkish sentences.\n"
    "- Do NOT translate: symbols/tickers, enum values, JSON keys.\n"
    "- Numbers keep the exact format rules above (full absolute prices, plain "
    "digits, no separators, no Turkish decimal comma)."
)


def localize_system(system: str, language: str) -> str:
    """Append the Turkish output directive when ``language`` is ``"tr"``."""
    if language == "tr":
        return f"{system}\n{_TURKISH_DIRECTIVE}"
    return system


def localized_prompt_version(base: str, language: str) -> str:
    """``market-pair-v1`` → ``market-pair-v1-tr`` for Turkish output.

    Segments the analysis cache and calibration per language for free (both
    key on prompt_version).
    """
    if language == "tr":
        return f"{base}{_TR_SUFFIX}"
    return base


def language_of_prompt_version(prompt_version: str) -> Language:
    """Inverse of :func:`localized_prompt_version` (empty/legacy values → en).

    The news-analysis queue carries the requested language through its
    existing ``prompt_version`` column (written at queue time, confirmed at
    completion) — no schema change needed.
    """
    return "tr" if prompt_version.endswith(_TR_SUFFIX) else "en"
