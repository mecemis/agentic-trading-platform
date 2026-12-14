"""Lexical tokens for a code-heavy corpus.

An identifier is indexed both whole (``api_gateway_operator_name``) and as its
words (``api``, ``gateway``, ...), so a question can match it by exact name or
by the words in it. No stemming: Turkish questions are not stemmed either, and
the ablation measures what that costs instead of hiding it.
"""

from __future__ import annotations

import re

_WORD = re.compile(r"\w+")
_CAMEL = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")
_STOPWORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "do",
        "does",
        "for",
        "from",
        "how",
        "i",
        "in",
        "is",
        "it",
        "of",
        "on",
        "or",
        "the",
        "this",
        "to",
        "was",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "with",
        "da",
        "de",
        "ki",
        "mi",
        "mı",
        "mu",
        "mü",
        "ve",
        "bir",
        "bu",
        "ne",
        "için",
        "ile",
    ]
)


def tokenize(text: str) -> list[str]:
    tokens: list[str] = []
    for raw in _WORD.findall(text):
        whole = raw.lower()
        if whole in _STOPWORDS:
            continue
        tokens.append(whole)
        if not raw.isascii():
            continue  # code identifiers are ASCII; natural-language words are not split
        parts = [part.lower() for piece in raw.split("_") for part in _CAMEL.findall(piece)]
        if len(parts) > 1:
            tokens.extend(part for part in parts if part not in _STOPWORDS)
    return tokens
