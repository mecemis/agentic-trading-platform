"""Generate answers for the golden set, then judge them. Both runs resume where they stopped.

Run::

    uv run rag-answer                          # qwen2.5:14b on Ollama over bge-m3 dense+ctx, k=8
    uv run rag-judge                           # Claude Sonnet through the Claude Code CLI

Records go to ``evals/answers/``, with the model, prompt hash and retriever
in the metadata, so a report is traceable to the run that produced it. The
sources a verdict was based on are rebuilt from chunk ids at the pinned
snapshot, so the files stay small.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

from platform_llm.base import LLMClient

from platform_rag.answer import MAX_SOURCE_CHARS, Answer, answer_question, sources_block
from platform_rag.answer import prompt_hash as answer_prompt_hash
from platform_rag.chunking import Chunk, ChunkingConfig, chunk_documents
from platform_rag.embeddings import DEFAULT_OLLAMA_URL, CachedEmbedder, OllamaEmbedder
from platform_rag.golden import DEFAULT_GOLDEN_GLOB, GoldenQuestion, load_golden
from platform_rag.judge import Verdict, judge_answer, judge_hash, rule_verdict
from platform_rag.llm import eval_client
from platform_rag.retrieval import DenseRetriever, Hit
from platform_rag.snapshot import build_corpus

DEFAULT_K = 8
ANSWERS = Path("evals/answers/answers.json")
VERDICTS = Path("evals/answers/verdicts.json")


async def run_answers(
    questions: Sequence[GoldenQuestion],
    retrieve: Callable[[str], Sequence[Hit]],
    client: LLMClient,
    model: str,
    *,
    done: set[str],
    on_result: Callable[[Answer], None] | None = None,
) -> list[Answer]:
    answers: list[Answer] = []
    for question in questions:
        if question.id in done:
            continue
        answer = await answer_question(client, model, question.id, question.question, retrieve(question.question))
        answers.append(answer)
        if on_result:
            on_result(answer)
    return answers


async def run_judgements(
    questions: Sequence[GoldenQuestion],
    answers: Mapping[str, Answer],
    chunks: Mapping[str, Chunk],
    client: LLMClient,
    model: str,
    *,
    done: set[str],
    on_result: Callable[[Verdict], None] | None = None,
    max_model_calls: int | None = None,
) -> list[Verdict]:
    """``max_model_calls`` caps the paid calls (rule verdicts are free), to measure cost on a few first."""
    verdicts: list[Verdict] = []
    calls = 0
    for question in questions:
        answer = answers.get(question.id)
        if answer is None or question.id in done:
            continue
        verdict = rule_verdict(question, answer)
        if verdict is None:
            if max_model_calls is not None and calls >= max_model_calls:
                break
            calls += 1
            sources = sources_block([Hit(chunks[c], 0.0) for c in answer.chunk_ids if c in chunks])
            verdict = await judge_answer(client, model, question, answer, sources=sources)
        verdicts.append(verdict)
        if on_result:
            on_result(verdict)
    return verdicts


def save_records(path: Path, meta: Mapping[str, Any], records: Sequence[Answer | Verdict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"meta": dict(meta), "records": [asdict(r) for r in records]}
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def load_records(path: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return raw["meta"], raw["records"]


def answer_from_record(record: Mapping[str, Any]) -> Answer:
    return Answer(
        question_id=str(record["question_id"]),
        text=str(record["text"]),
        citations=tuple(record["citations"]),
        invalid_citations=tuple(record["invalid_citations"]),
        refused=bool(record["refused"]),
        retrieved=tuple(record["retrieved"]),
        chunk_ids=tuple(record["chunk_ids"]),
        model=str(record["model"]),
        error=record.get("error"),
    )


def verdict_from_record(record: Mapping[str, Any]) -> Verdict:
    return Verdict(
        question_id=str(record["question_id"]),
        correctness=record["correctness"],
        faithfulness=record["faithfulness"],
        rationale=str(record["rationale"]),
        judge=str(record["judge"]),
    )


def resume_records(path: Path, meta: Mapping[str, Any], fresh: bool) -> list[dict[str, Any]]:
    if fresh or not path.exists():
        return []
    old_meta, records = load_records(path)
    if old_meta != dict(meta):
        raise SystemExit(f"{path} was written by another configuration ({old_meta}); pass --fresh to replace it")
    return records


def main_answer(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Answer every golden question with the baseline RAG pipeline.")
    parser.add_argument("--backend", default="ollama")
    parser.add_argument("--model", default="qwen2.5:14b")
    parser.add_argument("--embed-model", default="bge-m3")
    parser.add_argument("-k", type=int, default=DEFAULT_K)
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--cache", type=Path, default=Path(".cache/rag/embeddings.npz"))
    parser.add_argument("--out", type=Path, default=ANSWERS)
    parser.add_argument("--fresh", action="store_true")
    args = parser.parse_args(argv)

    golden = load_golden(*sorted(args.repo.glob(DEFAULT_GOLDEN_GLOB)))
    corpus = build_corpus(args.repo, rev=golden.snapshot)
    embedder = CachedEmbedder(OllamaEmbedder(args.embed_model, base_url=DEFAULT_OLLAMA_URL), args.cache)
    retriever = DenseRetriever(chunk_documents(corpus.documents, ChunkingConfig()), embedder, contextual=True)
    meta = {
        "snapshot": golden.snapshot,
        "generator": f"{args.backend}:{args.model}",
        "prompt_sha": answer_prompt_hash(),
        "retriever": f"{args.embed_model}:dense+ctx",
        "k": args.k,
        "max_source_chars": MAX_SOURCE_CHARS,
    }
    records = [answer_from_record(r) for r in resume_records(args.out, meta, args.fresh)]

    def keep(answer: Answer) -> None:
        records.append(answer)
        save_records(args.out, meta, records)
        sys.stdout.write(f"{len(records)}/{len(golden.questions)} {answer.question_id}\n")
        sys.stdout.flush()

    asyncio.run(
        run_answers(
            golden.questions,
            lambda text: retriever.search(text, args.k),
            eval_client(args.backend),
            args.model,
            done={r.question_id for r in records},
            on_result=keep,
        )
    )
    return 0


def main_judge(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Judge the baseline answers with a rubric-prompted model.")
    parser.add_argument("--backend", default="cli")
    parser.add_argument("--model", default="sonnet")
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--answers", type=Path, default=ANSWERS)
    parser.add_argument("--out", type=Path, default=VERDICTS)
    parser.add_argument("--fresh", action="store_true")
    parser.add_argument("--limit", type=int, default=None, help="stop after this many model calls (resume later)")
    args = parser.parse_args(argv)

    golden = load_golden(*sorted(args.repo.glob(DEFAULT_GOLDEN_GLOB)))
    answer_meta, answer_records = load_records(args.answers)
    answers = {r["question_id"]: answer_from_record(r) for r in answer_records}
    corpus = build_corpus(args.repo, rev=golden.snapshot)
    chunks = {c.chunk_id: c for c in chunk_documents(corpus.documents, ChunkingConfig())}
    meta = {
        "judge": f"{args.backend}:{args.model}",
        "judge_sha": judge_hash(),
        "answers": answer_meta,
    }
    records = [verdict_from_record(r) for r in resume_records(args.out, meta, args.fresh)]

    def keep(verdict: Verdict) -> None:
        records.append(verdict)
        save_records(args.out, meta, records)
        sys.stdout.write(f"{len(records)}/{len(answers)} {verdict.question_id} {verdict.correctness}\n")
        sys.stdout.flush()

    asyncio.run(
        run_judgements(
            golden.questions,
            answers,
            chunks,
            eval_client(args.backend),
            args.model,
            done={r.question_id for r in records},
            on_result=keep,
            max_model_calls=args.limit,
        )
    )
    return 0
