# ADR-003: Embeddings for Question-Answering Retrieval

## Status: Accepted

## Context

News clustering deliberately does not use embeddings (`llm_research_svc/news/clustering.py`): it groups near-duplicate headlines, where normalised title similarity is cheap, explainable and good enough.

The platform advisor has a different problem. It must find the documents that answer a question, and questions are paraphrases of the corpus, not near-copies of it: "can positions still be closed while the kill switch is on" has to find a docstring that never uses the word "closed" the same way. Some questions are also asked in Turkish over an English corpus.

The corpus is the repository at a pinned commit: Python docstrings by AST unit, Markdown sections by heading, and commit messages (`libs/platform-rag`). At snapshot `49ae70b` it is 1,944 documents, about 508k characters (roughly 127k tokens).

## Decision

1. QA retrieval uses dense embeddings next to BM25, stored in pgvector (migrations 0002 and 0003, `rag` schema). Neither replaces the other.
2. Every chunk is indexed with a contextual header (file path, unit name, module summary).
3. Chunking follows the corpus's structure (AST unit, heading, commit). Fixed windows stay as an ablation arm.
4. The embedding model is `bge-m3` (local, via Ollama, 1,024 dimensions). It replaced the first candidate, `nomic-embed-text`, on the measurements below.
5. News clustering keeps its lexical method. The two problems differ, so the two decisions do not conflict.

## Evidence

Seed golden set: 45 questions (35 EN, 10 TR) drafted by Claude and not yet reviewed. Measured at snapshot `49ae70b`. The report, reproducible with `uv run rag-ablation`, now lives at `evals/reports/retrieval.md` and is regenerated as the golden set grows; re-pinned to `4d9108c` the recall@10 figures below are unchanged. Recall@10 with 95% bootstrap intervals. Every Δ is paired on the same questions.

| arm | recall@10 | MRR@10 | Δ recall@10 vs BM25 | context chars@10 |
|---|---|---|---|---|
| BM25 | 0.56 [0.42, 0.69] | 0.37 | | 3,488 |
| BM25 + header | 0.64 [0.51, 0.77] | 0.48 | +0.09 [+0.00, +0.19] | 3,056 |
| nomic dense + header | 0.72 [0.60, 0.84] | 0.48 | +0.17 [+0.06, +0.29] | 3,884 |
| **bge-m3 dense + header** | **0.87 [0.78, 0.94]** | **0.69** | **+0.31 [+0.18, +0.44]** | 4,997 |
| bge-m3 hybrid (RRF) + header | 0.82 [0.72, 0.91] | 0.67 | +0.27 [+0.16, +0.39] | 4,387 |
| bge-m3 fixed 800/160, dense | 0.86 [0.77, 0.94] | 0.69 | +0.30 [+0.18, +0.42] | 7,240 |

- **bge-m3 beats nomic.** Paired on the same questions, dense + header gains +0.14 recall@10 [+0.06, +0.24] and +0.20 MRR@10 [+0.09, +0.33].
- **Turkish works with bge-m3.** Turkish questions score the same as their English twins (Δ 0.00), where nomic lost 0.60 [-0.85, -0.35]. BM25 still loses 0.40 on Turkish, as expected for an unstemmed English index.
- **Headers earn their place.** On the identifier slice (13 questions), recall@10 goes from 0.62 with plain BM25 to 0.92 with headers, and to 1.00 for bge-m3 dense + header, because the qualified name is in the header.
- **Hybrid does not beat dense.** With bge-m3, equal-weight RRF with BM25 costs about 0.05 recall@10, inside the noise. BM25 adds little that a strong multilingual embedder misses on this corpus. The hybrid stays an arm until the larger golden set decides; weighted fusion or a reranker is the next variant to try.
- **Fixed windows buy nothing with bge-m3**, while costing about 45% more context. Structural chunks stay the default because they are citable as one unit.

## Consequences

- One more moving part: an embedding model whose name and dimension are recorded with the index, so changing the model forces a re-index.
- Retrieval quality is measured per slice (EN/TR, concept/identifier), not only on average.
- Each model has its own build in `rag.indexes`, so a nomic and a bge-m3 index can coexist while the larger set is measured.
- The numbers above come from 45 unreviewed questions. They show direction, not final effect sizes. The golden set grows to about 300 in M2, with a third written by hand.
