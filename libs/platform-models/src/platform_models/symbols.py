"""Symbol shape for the platform's HTTP boundaries.

Every venue uses the platform BASE-QUOTE pair form (``BTC-USDT``). Pure string
validation: no I/O, no clock, no universe lookup. A symbol that matches the
shape is well-formed, not necessarily tradable — the data layer still decides
whether it has candles.
"""

from __future__ import annotations

import re

#: Platform pair shape, e.g. BTC-USDT (uppercase-normalized first).
PAIR_SYMBOL_PATTERN = re.compile(r"^[A-Z0-9]{1,20}-[A-Z0-9]{1,12}$")

_PAIR_HINT = "expected BASE-QUOTE form like BTC-USDT"


class SymbolFormatError(ValueError):
    """Symbol does not match the pair shape (maps to HTTP 422)."""


def normalize_symbol(symbol: str, *, exchange: str = "") -> str:
    """Uppercase-trim a symbol and enforce the pair shape.

    ``exchange`` is accepted for call-site symmetry with venue-aware code; every
    supported venue uses the same shape.
    """
    del exchange
    normalized = symbol.strip().upper()
    if not PAIR_SYMBOL_PATTERN.match(normalized):
        raise SymbolFormatError(f"invalid symbol {symbol!r}; {_PAIR_HINT}")
    return normalized
