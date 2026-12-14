"""Retrieval for the platform advisor.

The corpus is the repository itself at a pinned commit: Markdown docs, Python
docstrings and commit messages. This package extracts it, chunks it along its
own structure, indexes it lexically (BM25) and densely (embeddings), fuses the
two with reciprocal rank fusion, and scores retrieval against a golden set.
"""
