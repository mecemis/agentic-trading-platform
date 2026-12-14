"""A corpus is read from a git commit, not the working tree, so it is pinned and reproducible."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from platform_rag.snapshot import build_corpus

pytestmark = pytest.mark.unit


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "t@example.invalid")
    _git(tmp_path, "config", "user.name", "t")
    files = {
        "libs/a/src/a/core.py": '"""Core module."""\n',
        "libs/a/tests/test_core.py": '"""Tests are not corpus."""\n',
        "docs/adr/001.md": "# ADR\n\nWe chose NATS.\n",
        "data/notes.txt": "not indexed\n",
    }
    for name, content in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(content)
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "feat: first", "-m", "Why the first commit exists.")
    return tmp_path


def test_corpus_is_pinned_to_the_commit_and_skips_tests_and_other_files(repo: Path) -> None:
    head = _git(repo, "rev-parse", "HEAD").strip()

    corpus = build_corpus(repo)

    assert corpus.snapshot == head
    assert sorted(d.doc_id for d in corpus.documents) == [
        f"commit:{head[:12]}",
        "docs/adr/001.md#adr",
        "libs/a/src/a/core.py",
    ]


def test_uncommitted_edits_do_not_leak_into_the_corpus(repo: Path) -> None:
    (repo / "libs/a/src/a/core.py").write_text('"""Edited, not committed."""\n')

    corpus = build_corpus(repo)

    core = next(d for d in corpus.documents if d.doc_id == "libs/a/src/a/core.py")
    assert core.text == "Core module."


def test_an_older_revision_gives_the_older_corpus(repo: Path) -> None:
    first = _git(repo, "rev-parse", "HEAD").strip()
    (repo / "docs/new.md").write_text("# New\n\nLater doc.\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "docs: new")

    corpus = build_corpus(repo, rev=first)

    assert corpus.snapshot == first
    assert "docs/new.md#new" not in {d.doc_id for d in corpus.documents}
    assert corpus.committed_at.startswith("20")
