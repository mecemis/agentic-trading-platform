"""Pre-publish leak scan of the whole git history.

gitleaks (``make leak-scan``) finds secrets by pattern. This script adds what a
pattern scanner cannot know:

- every value in the local ``.env``, searched for verbatim in every commit's
  diff and message (reported by variable name, never by value);
- private details: home and volume paths, real email addresses, private keys,
  JWTs and Slack tokens.

Exit status 1 when anything is found. Run it before the repository goes public.
"""

from __future__ import annotations

import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

#: Shorter values (ports, flags, model sizes) are not secrets and match everywhere.
MIN_VALUE_CHARS = 8
_HARMLESS = re.compile(r"[0-9.]+|true|false|https?://(localhost|127\.0\.0\.1)\S*", re.IGNORECASE)

#: Addresses that are not anyone's: placeholders, commit trailers, GitHub's noreply.
_PUBLIC_DOMAINS = ("example.com", "example.org", "anthropic.com", "users.noreply.github.com")
#: Top-level domains reserved by RFC 2606 that never reach a mailbox.
_RESERVED_TLDS = ("invalid", "test", "example", "localhost")
#: Variables whose values are public configuration, not secrets.
_PUBLIC_NAME = re.compile(r".*_MODEL")

PRIVATE = {
    "home path": re.compile(r"/Users/[A-Za-z0-9_.-]+|/home/[a-z][a-z0-9_-]*/"),
    "volume path": re.compile(r"/Volumes/[A-Za-z0-9 _.-]+"),
    "private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY"),
    "jwt": re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\."),
    "slack token": re.compile(r"xox[abprs]-[A-Za-z0-9-]+"),
    # a word character must not precede the user part, so "@pytest.mark" is skipped
    "email": re.compile(r"(?<![\w@+-])[A-Za-z][\w.%+-]*@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[a-z]{2,}\b"),
}


def env_values(text: str) -> dict[str, str]:
    """The ``.env`` values worth searching for, by variable name."""
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        value = value.strip().strip("'\"")
        if _PUBLIC_NAME.fullmatch(name.strip()):
            continue
        if len(value) >= MIN_VALUE_CHARS and not _HARMLESS.fullmatch(value):
            values[name.strip()] = value
    return values


def _is_public(email: str) -> bool:
    domain = email.rsplit("@", 1)[1].lower()
    if domain.rsplit(".", 1)[-1] in _RESERVED_TLDS:
        return True
    return any(domain == d or domain.endswith("." + d) for d in _PUBLIC_DOMAINS)


def scan(history: str, values: dict[str, str]) -> list[tuple[str, str, int]]:
    """Findings as (kind, what, count); env values are named, never shown."""
    findings = [("env value", name, n) for name, value in values.items() if (n := history.count(value))]
    for kind, pattern in PRIVATE.items():
        found = Counter(m.group(0) for m in pattern.finditer(history))
        if kind == "email":
            found = Counter({e: n for e, n in found.items() if not _is_public(e)})
        findings += [(kind, what, n) for what, n in found.most_common()]
    return findings


def _history(repo: Path) -> str:
    out = subprocess.run(
        ["git", "-C", str(repo), "log", "--all", "-p", "--format=%H%n%an <%ae>%n%B"],
        check=True,
        capture_output=True,
    )
    return out.stdout.decode("utf-8", errors="replace")


def main() -> int:
    repo = Path(__file__).resolve().parents[1]
    env = repo / ".env"
    values = env_values(env.read_text(encoding="utf-8")) if env.exists() else {}
    findings = scan(_history(repo), values)
    sys.stdout.write(f"checked {len(values)} .env values and {len(PRIVATE)} private patterns\n")
    for kind, what, n in findings:
        sys.stdout.write(f"  {kind}: {what} ({n}x)\n")
    sys.stdout.write("clean\n" if not findings else f"{len(findings)} findings\n")
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
