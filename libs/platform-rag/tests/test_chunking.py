"""Chunking: structural units by default, fixed windows over whole files as the ablation baseline."""

from __future__ import annotations

import pytest
from platform_rag.chunking import ChunkingConfig, chunk_documents
from platform_rag.documents import Document, SourceKind

pytestmark = pytest.mark.unit


def _doc(doc_id: str, text: str, path: str = "a.py", title: str = "f") -> Document:
    return Document(
        doc_id=doc_id,
        kind=SourceKind.DOCSTRING,
        path=path,
        title=title,
        text=text,
        start_line=1,
        end_line=2,
        context="Module summary.",
    )


def test_structural_keeps_a_short_unit_as_one_chunk_with_a_contextual_header() -> None:
    chunks = chunk_documents([_doc("a.py::f", "Short text.")], ChunkingConfig())

    assert len(chunks) == 1
    chunk = chunks[0]
    assert chunk.chunk_id == "a.py::f~0"
    assert chunk.doc_ids == ("a.py::f",)
    assert chunk.header == "a.py | f | Module summary."
    assert chunk.indexed_text(contextual=True) == "a.py | f | Module summary.\nShort text."
    assert chunk.indexed_text(contextual=False) == "Short text."


def test_structural_splits_a_long_unit_at_paragraph_boundaries() -> None:
    paragraphs = ["p" * 40, "q" * 40, "r" * 40]
    doc = _doc("a.py::f", "\n\n".join(paragraphs))

    chunks = chunk_documents([doc], ChunkingConfig(max_chars=90))

    assert [c.text for c in chunks] == ["p" * 40 + "\n\n" + "q" * 40, "r" * 40]
    assert [c.chunk_id for c in chunks] == ["a.py::f~0", "a.py::f~1"]


def test_structural_hard_splits_a_paragraph_longer_than_the_limit() -> None:
    chunks = chunk_documents([_doc("a.py::f", "x" * 250)], ChunkingConfig(max_chars=100))

    assert [len(c.text) for c in chunks] == [100, 100, 50]


def test_fixed_windows_span_a_whole_file_and_list_every_unit_they_touch() -> None:
    docs = [_doc("a.py", "m" * 60), _doc("a.py::f", "f" * 60), _doc("b.py", "b" * 10, path="b.py")]

    chunks = chunk_documents(docs, ChunkingConfig(strategy="fixed", max_chars=80, overlap_chars=20))

    a_chunks = [c for c in chunks if c.path == "a.py"]
    assert [c.doc_ids for c in a_chunks] == [("a.py", "a.py::f"), ("a.py::f",)]
    assert a_chunks[0].header == "a.py"
    assert [c.doc_ids for c in chunks if c.path == "b.py"] == [("b.py",)]


def test_config_rejects_an_overlap_that_is_not_smaller_than_the_window() -> None:
    with pytest.raises(ValueError, match="overlap"):
        ChunkingConfig(strategy="fixed", max_chars=100, overlap_chars=100)


def test_fixed_windows_that_fall_between_units_are_skipped() -> None:
    docs = [_doc("a.py", "aa"), _doc("a.py::f", "ff")]

    chunks = chunk_documents(docs, ChunkingConfig(strategy="fixed", max_chars=1, overlap_chars=0))

    assert "".join(c.text for c in chunks) == "aaff"
