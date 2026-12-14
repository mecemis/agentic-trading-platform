"""Build the corpus from a git revision.

Files are read with ``git show <sha>:<path>``, never from the working tree, so
the corpus, the index built from it and the golden set labelled against it all
name the same commit. Re-pinning to a newer commit is an explicit act that
re-validates the golden set.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from platform_rag.documents import Document
from platform_rag.extract import extract_commits, extract_markdown, extract_python

_COMMIT_FORMAT = "--format=%H%x1f%s%x1f%b%x1e"
_EXCLUDED_DIRS = frozenset({"tests", "node_modules", ".venv"})


@dataclass(frozen=True, slots=True)
class Corpus:
    snapshot: str
    committed_at: str
    documents: tuple[Document, ...]


def build_corpus(repo: Path, rev: str = "HEAD") -> Corpus:
    sha = _git(repo, "rev-parse", "--verify", f"{rev}^{{commit}}").strip()
    committed_at = _git(repo, "show", "-s", "--format=%cI", sha).strip()
    documents: list[Document] = []
    for path in sorted(_git(repo, "ls-tree", "-r", "--name-only", sha).splitlines()):
        if not _included(path):
            continue
        source = _git(repo, "show", f"{sha}:{path}")
        documents.extend(extract_python(path, source) if path.endswith(".py") else extract_markdown(path, source))
    documents.extend(extract_commits(_git(repo, "log", _COMMIT_FORMAT, sha)))
    return Corpus(sha, committed_at, tuple(documents))


def _included(path: str) -> bool:
    pure = PurePosixPath(path)
    if _EXCLUDED_DIRS.intersection(pure.parts[:-1]):
        return False
    return pure.suffix in {".py", ".md"}


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True)
    return result.stdout
