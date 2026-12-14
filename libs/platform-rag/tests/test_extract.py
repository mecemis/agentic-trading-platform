"""Corpus extraction follows the repo's own structure: AST units, Markdown sections, commits."""

from __future__ import annotations

import pytest
from platform_rag.documents import SourceKind
from platform_rag.extract import extract_commits, extract_markdown, extract_python

pytestmark = pytest.mark.unit

PY_SOURCE = '''"""Risk gate for paper orders.

Longer rationale paragraph.
"""

def helper():
    return 1


class Gate:
    """Decides whether an intent may pass."""

    def check(self, intent):
        """Refuse when the kill switch is on."""
        return False

    async def refresh(self):
        """Reload limits from the database."""
'''


def test_python_yields_one_document_per_docstring_with_qualified_ids() -> None:
    # Act
    docs = extract_python("libs/x/gate.py", PY_SOURCE)

    # Assert: module, class, method and async method; the undocumented helper is skipped
    assert [d.doc_id for d in docs] == [
        "libs/x/gate.py",
        "libs/x/gate.py::Gate",
        "libs/x/gate.py::Gate.check",
        "libs/x/gate.py::Gate.refresh",
    ]
    assert all(d.kind is SourceKind.DOCSTRING for d in docs)


def test_python_documents_carry_lines_titles_and_the_module_summary_as_context() -> None:
    docs = {d.doc_id: d for d in extract_python("libs/x/gate.py", PY_SOURCE)}

    method = docs["libs/x/gate.py::Gate.check"]
    assert method.title == "Gate.check"
    assert method.text == "Refuse when the kill switch is on."
    assert (method.start_line, method.end_line) == (13, 15)
    assert method.context == "Risk gate for paper orders."
    assert docs["libs/x/gate.py"].title == "gate"


def test_python_with_a_syntax_error_yields_nothing_instead_of_raising() -> None:
    assert extract_python("bad.py", "def (:\n") == []


MD_SOURCE = """# Outbox

Intro paragraph.

## Why

Because events must not be lost.

```python
# not a heading
```

## Why

Second section with the same heading.

### Empty
"""


def test_markdown_yields_one_document_per_section_with_heading_paths() -> None:
    docs = extract_markdown("docs/outbox.md", MD_SOURCE)

    assert [d.doc_id for d in docs] == ["docs/outbox.md#outbox", "docs/outbox.md#why", "docs/outbox.md#why-2"]
    assert [d.title for d in docs] == ["Outbox", "Outbox > Why", "Outbox > Why"]
    assert all(d.kind is SourceKind.MARKDOWN for d in docs)
    assert all(d.context == "Outbox" for d in docs)


def test_markdown_keeps_code_fences_inside_their_section() -> None:
    why = extract_markdown("docs/outbox.md", MD_SOURCE)[1]

    assert "# not a heading" in why.text
    assert why.start_line == 5


def test_commits_become_documents_with_subject_as_title() -> None:
    log = "abc123def4567\x1ffeat: add gate\x1fBody line one.\nBody line two.\n\x1e\n0123456789ab\x1fchore: bump\x1f\x1e"

    docs = extract_commits(log)

    assert [d.doc_id for d in docs] == ["commit:abc123def456", "commit:0123456789ab"]
    assert docs[0].title == "feat: add gate"
    assert docs[0].text == "feat: add gate\n\nBody line one.\nBody line two."
    assert docs[1].text == "chore: bump"
    assert all(d.kind is SourceKind.COMMIT for d in docs)
