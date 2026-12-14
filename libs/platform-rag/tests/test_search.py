"""rag-search helps a question writer find the document ids that answer a question."""

from __future__ import annotations

import pytest
from platform_rag.documents import Document, SourceKind
from platform_rag.retrieval import Hit
from platform_rag.search import find_documents, list_documents, render_hits
from rag_fakes import chunk

pytestmark = pytest.mark.unit


class ListRetriever:
    """Returns its chunks in a fixed order, whatever the query."""

    name = "fixed"

    def __init__(self, hits: list[Hit]) -> None:
        self._hits = hits

    def search(self, query: str, k: int) -> list[Hit]:
        return self._hits[:k]


def test_several_chunks_of_one_document_collapse_to_its_best_rank() -> None:
    hits = [
        Hit(chunk("gate.py::check~0", "first part"), 0.9),
        Hit(chunk("gate.py::check~0", "second part"), 0.8),
        Hit(chunk("bus.py::outbox~0", "outbox"), 0.7),
    ]

    found = find_documents(ListRetriever(hits), "anything", k=5)

    assert [(f.doc_id, f.rank) for f in found] == [("gate.py::check~0", 1), ("bus.py::outbox~0", 3)]
    assert found[0].snippet == "first part"


def test_stops_after_k_documents() -> None:
    hits = [Hit(chunk(f"d{i}", "text"), 1.0 - i / 10) for i in range(5)]

    assert [f.doc_id for f in find_documents(ListRetriever(hits), "q", k=2)] == ["d0", "d1"]


def test_snippet_is_one_line_and_short() -> None:
    long_text = "line one\nline two " + "x" * 300
    found = find_documents(ListRetriever([Hit(chunk("d", long_text), 1.0)]), "q", k=1)

    assert "\n" not in found[0].snippet
    assert len(found[0].snippet) <= 120


def _doc(doc_id: str) -> Document:
    return Document(doc_id, SourceKind.DOCSTRING, doc_id.split("::")[0], doc_id.split("::")[-1], "text", 1, 2)


def test_lists_document_ids_under_a_path_prefix() -> None:
    docs = [_doc("b.py::x"), _doc("a.py::y"), _doc("a.py"), _doc("c.py")]

    assert [d.doc_id for d in list_documents(docs, "a.py")] == ["a.py", "a.py::y"]


def test_rendered_hits_show_the_id_to_copy_into_gold() -> None:
    found = find_documents(ListRetriever([Hit(chunk("gate.py::check", "Checks an intent."), 0.5)]), "q", k=1)

    text = render_hits(found)

    assert "gate.py::check" in text
    assert "Checks an intent." in text
