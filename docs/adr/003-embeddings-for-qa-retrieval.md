# ADR-003: Embeddings for Question-Answering Retrieval

## Status: Accepted (model choice open)

## Context

News clustering deliberately does not use embeddings (`llm_research_svc/news/clustering.py`): it groups near-duplicate headlines, where normalised title similarity is cheap, explainable and good enough.

The platform advisor has a different problem. It must find the documents that answer a question, and questions are paraphrases of the corpus, not near-copies of it: "can positions still be closed while the kill switch is on" has to find a docstring that never uses the word "closed" the same way. Some questions are also asked in Turkish over an English corpus.

The corpus is the repository at a pinned commit: Python docstrings by AST unit, Markdown sections by heading, and commit messages (`libs/platform-rag`). At snapshot `49ae70b` it is 1,944 documents, about 508k characters (roughly 127k tokens).

## Decision

1. QA retrieval uses dense embeddings next to BM25, stored in pgvector (migration 0002). Neither replaces the other.
2. Every chunk is indexed with a contextual header (file path, unit name, module summary).
3. Chunking follows the corpus's structure (AST unit, heading, commit). Fixed windows stay as an ablation arm.
4. The embedding model is not fixed by this ADR. `nomic-embed-text` (local, via Ollama) is the first measured candidate. A multilingual model must be measured before Turkish questions are supported.
5. News clustering keeps its lexical method. The two problems differ, so the two decisions do not conflict.

## Evidence

Seed golden set: 45 questions (35 EN, 10 TR) drafted by Claude and not yet reviewed. Full report: `evals/reports/retrieval-seed.md`. Recall@10 with 95% bootstrap intervals; differences are paired against BM25 on the same questions.

| arm | recall@10 | Δ vs BM25 | context chars@10 |
|---|---|---|---|
| BM25 | 0.56 [0.42, 0.69] | | 3,488 |
| BM25 + header | 0.64 [0.51, 0.77] | +0.09 [+0.00, +0.19] | 3,056 |
| dense + header | 0.72 [0.60, 0.84] | +0.17 [+0.06, +0.29] | 3,884 |
| hybrid (RRF) + header | 0.71 [0.59, 0.83] | +0.16 [+0.06, +0.27] | 3,566 |
| fixed 800/160, dense | 0.76 [0.63, 0.87] | +0.20 [+0.09, +0.32] | 6,734 |

- **Headers earn their place.** On the identifier slice (13 questions), recall@10 goes from 0.62 with plain BM25 to 0.92 with headers, because the qualified name is in the header.
- **Dense beats BM25 on paraphrase**, and the gap is resolved by this set.
- **Hybrid does not beat dense yet.** RRF with an equal-weight BM25 list costs a little recall here. The difference is inside the noise, so the hybrid stays an arm until the larger golden set decides.
- **Fixed windows look best, but only by spending more context.** They return about 1.7 times as many characters for +0.04 recall. Structural chunks stay the default because they are citable as one unit.
- **Turkish fails with this model.** Turkish questions lose 0.60 recall@10 against their English twins with dense + header [-0.85, -0.35]. `nomic-embed-text` is English-only. The fixes to measure are a multilingual embedding model and translating the question in the rewrite step.

## Consequences

- One more moving part: an embedding model whose name and dimension are recorded with the index, so changing the model forces a re-index.
- Retrieval quality is measured per slice (EN/TR, concept/identifier), not only on average.
- The numbers above come from 45 unreviewed questions. They show direction, not final effect sizes. The golden set grows to about 300 in M2, with a third written by hand.
