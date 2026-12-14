"""Retrieval ablation: every arm over the same golden questions, reported with intervals.

Each arm is a chunking strategy plus a retriever. All arms are scored on the
same questions, so arms are compared with a paired bootstrap on per-question
differences rather than by eyeballing two means.

Run::

    uv run rag-ablation   # both models, paired against BM25 and against nomic dense+ctx
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from platform_rag.chunking import Chunk, ChunkingConfig, chunk_documents
from platform_rag.embeddings import DEFAULT_OLLAMA_URL, CachedEmbedder, Embedder, OllamaEmbedder
from platform_rag.golden import DEFAULT_GOLDEN_GLOB, GoldenQuestion, GoldenSet, load_golden
from platform_rag.metrics import score_ranking
from platform_rag.retrieval import DenseRetriever, HybridRetriever, LexicalRetriever, Retriever
from platform_rag.snapshot import Corpus, build_corpus
from platform_rag.stats import Interval, bootstrap_mean, paired_bootstrap

DEPTH = 10
METRICS = ("recall@5", "recall@10", "mrr@10", "ndcg@10", "hit@5", "chars@10")
CHARS_PER_TOKEN = 4
STRUCTURAL = ChunkingConfig()
FIXED = ChunkingConfig(strategy="fixed", max_chars=800, overlap_chars=160)


@dataclass(frozen=True, slots=True)
class Arm:
    name: str
    chunking: ChunkingConfig
    build: Callable[[Sequence[Chunk]], Retriever]


@dataclass(frozen=True, slots=True)
class QuestionResult:
    question_id: str
    scores: Mapping[str, float]


def _lexical(contextual: bool) -> Callable[[Sequence[Chunk]], Retriever]:
    return lambda chunks: LexicalRetriever(chunks, contextual=contextual)


def lexical_arms() -> list[Arm]:
    """Arms that need no embedding model, so they run once however many models are compared."""
    return [
        Arm("lexical", STRUCTURAL, _lexical(False)),
        Arm("lexical+ctx", STRUCTURAL, _lexical(True)),
        Arm("fixed:lexical", FIXED, _lexical(True)),
    ]


def embedding_arms(embedder: Embedder, *, prefix: str = "") -> list[Arm]:
    """Dense and hybrid arms for one model; ``prefix`` keeps names apart when models are compared."""

    def dense(contextual: bool) -> Callable[[Sequence[Chunk]], Retriever]:
        return lambda chunks: DenseRetriever(chunks, embedder, contextual=contextual)

    def hybrid(contextual: bool) -> Callable[[Sequence[Chunk]], Retriever]:
        return lambda chunks: HybridRetriever([_lexical(contextual)(chunks), dense(contextual)(chunks)])

    return [
        Arm(f"{prefix}dense", STRUCTURAL, dense(False)),
        Arm(f"{prefix}dense+ctx", STRUCTURAL, dense(True)),
        Arm(f"{prefix}hybrid", STRUCTURAL, hybrid(False)),
        Arm(f"{prefix}hybrid+ctx", STRUCTURAL, hybrid(True)),
        Arm(f"{prefix}fixed:dense", FIXED, dense(True)),
        Arm(f"{prefix}fixed:hybrid", FIXED, hybrid(True)),
    ]


def default_arms(embedder: Embedder) -> list[Arm]:
    return lexical_arms() + embedding_arms(embedder)


def run_ablation(corpus: Corpus, golden: GoldenSet, arms: Sequence[Arm]) -> dict[str, list[QuestionResult]]:
    chunk_sets = {arm.chunking: chunk_documents(corpus.documents, arm.chunking) for arm in arms}
    return {arm.name: _evaluate(arm.build(chunk_sets[arm.chunking]), golden.retrievable) for arm in arms}


def _evaluate(retriever: Retriever, questions: Sequence[GoldenQuestion]) -> list[QuestionResult]:
    results: list[QuestionResult] = []
    for question in questions:
        hits = retriever.search(question.question, DEPTH)
        ranking = [hit.chunk.doc_ids for hit in hits]
        at5 = score_ranking(ranking, question.gold, k=5)
        at10 = score_ranking(ranking, question.gold, k=DEPTH)
        scores = {
            "recall@5": at5.recall,
            "recall@10": at10.recall,
            "mrr@10": at10.mrr,
            "ndcg@10": at10.ndcg,
            "hit@5": at5.hit,
            "chars@10": float(sum(len(hit.chunk.text) for hit in hits)),
        }
        results.append(QuestionResult(question.id, scores))
    return results


def render_report(
    results: Mapping[str, Sequence[QuestionResult]],
    golden: GoldenSet,
    corpus: Corpus,
    *,
    embedder_name: str,
    baselines: Sequence[str],
) -> str:
    questions = golden.retrievable
    sections = [
        _header(golden, corpus, embedder_name),
        _overall(results),
        _by_slice(results, questions),
        *(_paired(results, baseline) for baseline in baselines),
        _cross_lingual(results, questions),
    ]
    return "\n\n".join(sections) + "\n"


def _header(golden: GoldenSet, corpus: Corpus, embedder_name: str) -> str:
    kinds = Counter(d.kind.value for d in corpus.documents)
    chars = sum(len(d.text) for d in corpus.documents)
    chunks = len(chunk_documents(corpus.documents, STRUCTURAL))
    scored = golden.retrievable
    langs = Counter(q.lang for q in scored)
    slices = Counter(q.slice for q in scored)
    authors = Counter(f"{q.author}{'' if q.reviewed else ' (unreviewed)'}" for q in scored)
    skipped = len(golden.questions) - len(scored)
    size = f"n={len(scored)} retrievable" + (f" ({skipped} unanswerable not scored)" if skipped else "")
    return "\n".join(
        [
            "# Retrieval ablation",
            "",
            f"- Snapshot: `{corpus.snapshot[:12]}` (committed {corpus.committed_at})",
            f"- Corpus: {len(corpus.documents)} documents ({_counts(kinds)}), {chunks} structural chunks, "
            f"{chars:,} characters (~{chars // CHARS_PER_TOKEN:,} tokens at {CHARS_PER_TOKEN} chars/token)",
            f"- Golden set: {size} ({_counts(langs)}; {_counts(slices)}); authors: {_counts(authors)}",
            f"- Embedding models: `{embedder_name}`; retrieval depth {DEPTH}; RRF k=60 over the top 50 of each retriever",
            "- `chars@10` is the text the top 10 chunks put in front of the model: larger chunks raise "
            "document recall partly by spending more context, so compare recall at similar `chars@10`.",
            "- Intervals: 95% percentile bootstrap over questions (2,000 resamples, seed 0). "
            "A difference whose interval contains 0 is not resolved by this set.",
        ]
    )


def _overall(results: Mapping[str, Sequence[QuestionResult]]) -> str:
    rows = ["## Overall", "", f"| arm | {' | '.join(METRICS)} |", f"|---|{'---|' * len(METRICS)}"]
    for arm, per_question in results.items():
        cells = [
            _fmt(bootstrap_mean([r.scores[m] for r in per_question]), whole=m.startswith("chars")) for m in METRICS
        ]
        rows.append(f"| {arm} | {' | '.join(cells)} |")
    return "\n".join(rows)


def _by_slice(results: Mapping[str, Sequence[QuestionResult]], questions: Sequence[GoldenQuestion]) -> str:
    arms = list(results)
    rows = ["## Recall@10 by slice", "", f"| slice | n | {' | '.join(arms)} |", f"|---|---|{'---|' * len(arms)}"]
    for label, member in _slices(questions).items():
        cells = [
            _fmt(bootstrap_mean([r.scores["recall@10"] for r in results[arm] if r.question_id in member]))
            for arm in arms
        ]
        rows.append(f"| {label} | {len(member)} | {' | '.join(cells)} |")
    return "\n".join(rows)


def _slices(questions: Sequence[GoldenQuestion]) -> dict[str, set[str]]:
    groups: dict[str, set[str]] = {}
    for question in questions:
        for label in (question.lang, question.slice, question.kind, question.origin):
            groups.setdefault(label, set()).add(question.id)
    return groups


def _paired(results: Mapping[str, Sequence[QuestionResult]], baseline: str) -> str:
    base = results[baseline]
    rows = [
        f"## Paired differences vs {baseline}",
        "",
        "| arm | Δ recall@10 | Δ mrr@10 |",
        "|---|---|---|",
    ]
    for arm, per_question in results.items():
        if arm == baseline:
            continue
        cells = [
            _fmt(paired_bootstrap([r.scores[m] for r in per_question], [r.scores[m] for r in base]), signed=True)
            for m in ("recall@10", "mrr@10")
        ]
        rows.append(f"| {arm} | {' | '.join(cells)} |")
    return "\n".join(rows)


def _cross_lingual(results: Mapping[str, Sequence[QuestionResult]], questions: Sequence[GoldenQuestion]) -> str:
    pairs = [(q.id, q.pair) for q in questions if q.lang == "tr" and q.pair]
    rows = [
        "## Cross-lingual: Turkish question minus its English twin",
        "",
        f"Recall@10 over {len(pairs)} TR/EN pairs with the same gold documents. Negative means Turkish loses.",
        "",
        "| arm | Δ recall@10 (tr - en) |",
        "|---|---|",
    ]
    if not pairs:
        return "\n".join([*rows, "| n/a | no pairs |"])
    for arm, per_question in results.items():
        score = {r.question_id: r.scores["recall@10"] for r in per_question}
        diff = paired_bootstrap([score[tr] for tr, _ in pairs], [score[en] for _, en in pairs])
        rows.append(f"| {arm} | {_fmt(diff, signed=True)} |")
    return "\n".join(rows)


def _fmt(interval: Interval, *, signed: bool = False, whole: bool = False) -> str:
    spec = f"{'+' if signed else ''}{',.0f' if whole else '.2f'}"
    return f"{interval.mean:{spec}} [{interval.low:{spec}}, {interval.high:{spec}}]"


def _counts(counter: Counter[str]) -> str:
    return ", ".join(f"{key} {value}" for key, value in sorted(counter.items()))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0] if __doc__ else None)
    parser.add_argument("--golden", type=Path, nargs="+", help=f"golden files; default {DEFAULT_GOLDEN_GLOB}")
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument(
        "--embed-model", nargs="+", default=["nomic-embed-text", "bge-m3"], help="one or more Ollama models"
    )
    parser.add_argument("--ollama-url", default=DEFAULT_OLLAMA_URL)
    parser.add_argument("--cache", type=Path, default=Path(".cache/rag/embeddings.npz"))
    parser.add_argument(
        "--baseline",
        nargs="+",
        default=["lexical", "nomic-embed-text:dense+ctx"],
        help="arms to pair every other arm against",
    )
    parser.add_argument("--out", type=Path, default=Path("evals/reports/retrieval.md"))
    args = parser.parse_args(argv)

    golden = load_golden(*(args.golden or sorted(args.repo.glob(DEFAULT_GOLDEN_GLOB))))
    corpus = build_corpus(args.repo, rev=golden.snapshot)
    arms = lexical_arms()
    for model in args.embed_model:
        embedder = CachedEmbedder(OllamaEmbedder(model, base_url=args.ollama_url), args.cache)
        arms += embedding_arms(embedder, prefix=f"{model}:" if len(args.embed_model) > 1 else "")
    results = run_ablation(corpus, golden, arms)
    names = ", ".join(args.embed_model)
    report = render_report(results, golden, corpus, embedder_name=names, baselines=args.baseline)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(report, encoding="utf-8")
    sys.stdout.write(f"wrote {args.out}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
