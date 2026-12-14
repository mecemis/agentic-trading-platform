"""Turn documents into retrievable chunks.

``structural`` (the default) keeps each document whole and splits only an
over-long one, at paragraph boundaries, so a chunk is still citable as one unit.
``fixed`` is the structure-unaware baseline for the ablation: the units of a
file are concatenated and cut into overlapping character windows. Sizes are in
characters, not a tokenizer's tokens, so switching models never forces a
re-chunk.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from itertools import groupby
from typing import Literal

from platform_rag.documents import Document, SourceKind

_PARAGRAPH = re.compile(r"\n\s*\n")
_JOIN = "\n\n"


@dataclass(frozen=True, slots=True)
class ChunkingConfig:
    strategy: Literal["structural", "fixed"] = "structural"
    max_chars: int = 1500
    overlap_chars: int = 200

    def __post_init__(self) -> None:
        if self.max_chars <= 0:
            raise ValueError("max_chars must be positive")
        if self.strategy == "fixed" and not 0 <= self.overlap_chars < self.max_chars:
            raise ValueError("overlap_chars must be >= 0 and smaller than max_chars")


@dataclass(frozen=True, slots=True)
class Chunk:
    """A piece of text that is indexed and retrieved; ``doc_ids`` are the units it covers."""

    chunk_id: str
    doc_ids: tuple[str, ...]
    kind: SourceKind
    path: str
    title: str
    header: str
    text: str
    start_line: int
    end_line: int

    def indexed_text(self, *, contextual: bool) -> str:
        return f"{self.header}\n{self.text}" if contextual and self.header else self.text


def chunk_documents(docs: Sequence[Document], config: ChunkingConfig) -> list[Chunk]:
    if config.strategy == "fixed":
        return [chunk for _, group in groupby(docs, key=lambda d: d.path) for chunk in _fixed(list(group), config)]
    return [chunk for doc in docs for chunk in _structural(doc, config.max_chars)]


def _structural(doc: Document, max_chars: int) -> list[Chunk]:
    header = contextual_header(doc)
    return [
        Chunk(
            f"{doc.doc_id}~{i}",
            (doc.doc_id,),
            doc.kind,
            doc.path,
            doc.title,
            header,
            piece,
            doc.start_line,
            doc.end_line,
        )
        for i, piece in enumerate(_pack(_pieces(doc.text, max_chars), max_chars))
    ]


def contextual_header(doc: Document) -> str:
    """Path, unit title and the enclosing context, so a chunk is retrievable by where it lives."""
    parts = [doc.path, doc.title]
    if doc.context and doc.context not in doc.title:
        parts.append(doc.context)
    return " | ".join(part for part in parts if part)


def _pieces(text: str, max_chars: int) -> Iterable[str]:
    for paragraph in _PARAGRAPH.split(text):
        stripped = paragraph.strip()
        for start in range(0, len(stripped), max_chars):
            yield stripped[start : start + max_chars]


def _pack(pieces: Iterable[str], max_chars: int) -> list[str]:
    packed: list[str] = []
    for piece in pieces:
        if packed and len(packed[-1]) + len(_JOIN) + len(piece) <= max_chars:
            packed[-1] = f"{packed[-1]}{_JOIN}{piece}"
        else:
            packed.append(piece)
    return packed


def _fixed(docs: list[Document], config: ChunkingConfig) -> list[Chunk]:
    spans: list[tuple[int, int, Document]] = []
    offset = 0
    for doc in docs:
        spans.append((offset, offset + len(doc.text), doc))
        offset += len(doc.text) + len(_JOIN)
    text = _JOIN.join(doc.text for doc in docs)
    step = config.max_chars - config.overlap_chars
    chunks: list[Chunk] = []
    for start in range(0, max(len(text), 1), step):
        end = min(start + config.max_chars, len(text))
        touched = [doc for lo, hi, doc in spans if lo < end and start < hi]
        if not touched:
            continue  # the window lies entirely in the separator between two units
        first, path = touched[0], docs[0].path
        chunks.append(
            Chunk(
                chunk_id=f"{path}@{start}",
                doc_ids=tuple(doc.doc_id for doc in touched),
                kind=first.kind,
                path=path,
                title=first.title,
                header=path,
                text=text[start:end],
                start_line=first.start_line,
                end_line=touched[-1].end_line,
            )
        )
        if end >= len(text):
            break
    return chunks
