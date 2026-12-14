"""The unit of the corpus: one docstring, one Markdown section or one commit message."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class SourceKind(StrEnum):
    DOCSTRING = "docstring"
    MARKDOWN = "markdown"
    COMMIT = "commit"


@dataclass(frozen=True, slots=True)
class Document:
    """A citable unit of the corpus.

    ``doc_id`` is stable across chunking strategies, so golden-set labels point
    at documents and every chunking variant is scored against the same labels.
    ``context`` is what a reader needs to place the unit: the module summary for
    a docstring, the page title for a Markdown section.
    """

    doc_id: str
    kind: SourceKind
    path: str
    title: str
    text: str
    start_line: int
    end_line: int
    context: str = ""
