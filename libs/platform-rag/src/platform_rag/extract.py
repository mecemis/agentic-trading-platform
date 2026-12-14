"""Extract documents from source text, following each format's own structure.

Python is split by AST unit (module, class, function, method) using its
docstring, so a hit can be cited as ``path::Qualified.name`` with line numbers.
Markdown is split by heading. Each commit message is one document.
"""

from __future__ import annotations

import ast
import re
from pathlib import PurePosixPath

from platform_rag.documents import Document, SourceKind

_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_FENCE = re.compile(r"^\s*(```|~~~)")
_SLUG_DROP = re.compile(r"[^a-z0-9]+")
_FIELD = "\x1f"
_RECORD = "\x1e"
_SHA_LEN = 12

_Definition = ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef


def extract_python(path: str, source: str) -> list[Document]:
    """One document per non-empty docstring; files that do not parse yield nothing."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    module_doc = ast.get_docstring(tree) or ""
    summary = _first_line(module_doc)
    docs: list[Document] = []
    if module_doc:
        end = tree.body[0].end_lineno or 1
        docs.append(_doc(path, path, PurePosixPath(path).stem, module_doc, 1, end, summary))
    docs.extend(_definitions(path, tree.body, prefix="", summary=summary))
    return docs


def _definitions(path: str, body: list[ast.stmt], prefix: str, summary: str) -> list[Document]:
    docs: list[Document] = []
    for node in body:
        if not isinstance(node, _Definition):
            continue
        qualname = f"{prefix}{node.name}"
        docstring = ast.get_docstring(node)
        if docstring:
            end = node.end_lineno or node.lineno
            docs.append(_doc(f"{path}::{qualname}", path, qualname, docstring, node.lineno, end, summary))
        docs.extend(_definitions(path, node.body, prefix=f"{qualname}.", summary=summary))
    return docs


def _doc(doc_id: str, path: str, title: str, text: str, start: int, end: int, context: str) -> Document:
    return Document(doc_id, SourceKind.DOCSTRING, path, title, text.strip(), start, end, context)


def extract_markdown(path: str, text: str) -> list[Document]:
    """One document per heading section; heading-only sections are skipped."""
    sections = _sections(text.splitlines())
    page_title = next((heads[0] for heads, _, _ in sections if heads), PurePosixPath(path).stem)
    seen: dict[str, int] = {}
    docs: list[Document] = []
    for heads, start, lines in sections:
        body = "\n".join(lines).strip()
        if not body:
            continue
        title = " > ".join(heads) if heads else page_title
        slug = _unique(_slug(heads[-1] if heads else page_title), seen)
        end = start + len(lines)
        docs.append(Document(f"{path}#{slug}", SourceKind.MARKDOWN, path, title, body, start, end, page_title))
    return docs


def _sections(lines: list[str]) -> list[tuple[list[str], int, list[str]]]:
    """Split into (heading path, first line number, body lines), ignoring headings inside code fences."""
    sections: list[tuple[list[str], int, list[str]]] = [([], 1, [])]
    stack: list[tuple[int, str]] = []
    in_fence = False
    for number, line in enumerate(lines, start=1):
        if _FENCE.match(line):
            in_fence = not in_fence
        match = None if in_fence else _HEADING.match(line)
        if match is None:
            sections[-1][2].append(line)
            continue
        level = len(match.group(1))
        stack = [(lvl, head) for lvl, head in stack if lvl < level] + [(level, match.group(2))]
        sections.append(([head for _, head in stack], number, []))
    return sections


def _slug(heading: str) -> str:
    return _SLUG_DROP.sub("-", heading.lower()).strip("-") or "section"


def _unique(slug: str, seen: dict[str, int]) -> str:
    seen[slug] = seen.get(slug, 0) + 1
    return slug if seen[slug] == 1 else f"{slug}-{seen[slug]}"


def extract_commits(log: str) -> list[Document]:
    """Parse ``git log --format=%H%x1f%s%x1f%b%x1e`` output into one document per commit."""
    docs: list[Document] = []
    for record in log.split(_RECORD):
        fields = record.strip("\n").split(_FIELD)
        if len(fields) != 3 or not fields[0].strip():
            continue
        sha, subject, body = fields[0].strip()[:_SHA_LEN], fields[1].strip(), fields[2].strip()
        text = f"{subject}\n\n{body}" if body else subject
        doc_id = f"commit:{sha}"
        docs.append(Document(doc_id, SourceKind.COMMIT, doc_id, subject, text, 0, 0))
    return docs


def _first_line(text: str) -> str:
    return text.strip().split("\n", 1)[0].strip() if text.strip() else ""
