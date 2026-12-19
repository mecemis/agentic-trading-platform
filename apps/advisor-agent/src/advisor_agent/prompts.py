"""The prompt registry: every text that steers the advisor, named, with a version hash.

A prompt's version is the first 12 hex digits of its SHA-256, so a change of one
character is a new version. ``fingerprint()`` combines them all (and the guard
rules, which steer behaviour as much as a prompt does) into the one value that
eval reports, results files and HTTP responses carry: two runs with the same
fingerprint ran the same instructions. It is also the key a generation cache
must include, so a cached answer is never replayed under different prompts.

The texts stay next to the code that uses them; this module only reads them,
at call time, so a test that patches a prompt sees the new version.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def _texts() -> Mapping[str, str]:
    from platform_rag import answer

    from advisor_agent import guards, live, rewrite, router

    rules = "\n".join(p.pattern for p in (*guards._INJECTION_RE, *guards._PLANTED_RE, *guards._ADVICE_RE))
    return {
        "router": router.SYSTEM,
        "rewrite": rewrite.SYSTEM,
        "pick_tool": live.PICK_SYSTEM,
        "live_answer": live.LIVE_SYSTEM,
        "answer": answer.SYSTEM,
        "reminder": guards.REMINDER,
        "guards": rules,
    }


def versions() -> dict[str, str]:
    """Each registered prompt's version."""
    return {name: _sha(text) for name, text in _texts().items()}


def fingerprint() -> str:
    """One version for the whole set: changes when any prompt or guard rule does."""
    return _sha("\n".join(f"{name}={sha}" for name, sha in sorted(versions().items())))
