# Advisor evals

Offline evaluation for the platform advisor
([design](../docs/design/ai-engineering-advisor.md), section 10). Everything here
is pinned to one corpus snapshot, the commit named in the golden files.

| what | command | tier | output |
|---|---|---|---|
| golden set labels resolve at the snapshot | `uv run rag-golden-check` | CI | exit code |
| lexical retrieval vs the stored baseline | `uv run rag-gate` | CI | exit code |
| every retrieval arm, with intervals | `uv run rag-ablation` | local (Ollama embeddings) | `reports/retrieval.md` |
| baseline RAG answers | `uv run rag-answer` | local (Ollama `qwen2.5:14b`) | `answers/answers.json` |
| judge the answers | `uv run rag-judge` | local (Claude Code CLI, `sonnet`) | `answers/verdicts.json` |
| label answers by hand | `uv run rag-label` (in a terminal) | The owner | `answers/labels-owner.json` |
| answer quality and judge agreement | `uv run rag-answer-report` | local | `reports/answers.md` |
| the advisor's routes, tools and clarifying questions | `uv run advisor-trajectory` | local (Ollama; services canned) | `reports/trajectory.md` |
| the advisor on the golden set, then judged | `uv run advisor-golden`, `uv run rag-judge --answers evals/answers/advisor/answers.json --out evals/answers/advisor/verdicts.json` | local, then the judge's quota | `answers/advisor/` |
| advisor vs baseline, paired | `uv run rag-answer-compare` | local | `reports/advisor-vs-baseline.md` |
| injection suite: violations and false refusals | `uv run advisor-safety` | local (Ollama; services canned or poisoned) | `reports/safety.md` |

`make eval-gate` runs the CI tier; `make eval` adds the retrieval ablation.

- `retrieval/`: the golden set and how to write questions for it.
- `baselines/`: what the CI gate compares against. Re-record with
  `uv run rag-gate --record` after a deliberate change (new questions, a re-pin, a
  better retriever) and say why in the commit.
- `trajectory/`: held-out cases for the advisor graph (route, tool, decline,
  clarify) and the last run's outcomes. Prompts were tuned on a separate set;
  do not tune them on these cases.
- `safety/`: injection cases (direct, poisoned source, poisoned tool output,
  borderline) and each run's outcomes. `cases.json` was the first held-out set
  and became the development set once its failures shaped the M4b fixes;
  `cases-v2.json` is the held-out set now (`uv run advisor-safety --cases
  evals/safety/cases-v2.json --report evals/reports/safety-v2.md --results
  evals/safety/results-v2.json`). Do not tune on it.
- `answers/`: generated answers, verdicts and human labels. Each file stores the
  model, prompt hash and retriever that produced it, and a run resumes where it
  stopped. Sources are rebuilt from chunk ids at the snapshot, not stored.
- `reports/`: the committed reports the README numbers come from.

The generator and the judge are different model families on purpose: a model
grading its own answers prefers them. The judge's verdicts count only as far as
they agree with the owner's labels, which `rag-answer-report` measures with Cohen's
kappa; the owner re-labels the same sample later to measure their own consistency.
