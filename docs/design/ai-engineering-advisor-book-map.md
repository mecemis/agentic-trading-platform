# AI Engineering Advisor: Book Map

Companion to [ai-engineering-advisor.md](ai-engineering-advisor.md). It maps the
strategies in *AI Engineering: Building Applications with Foundation Models* (Chip
Huyen, O'Reilly) to concrete parts of the advisor, how each one is measured, and the
milestone that delivers it.

Each strategy is summarised in our own words. Page numbers are the book's printed
page numbers. No book text is reproduced here (design section 5, anti-goals).

Status column: **adopt** = built and measured; **ablate** = built as a variant and
kept only if the eval says so; **reject** = deliberately not built, with the reason.

## 1. RAG (chapter 6)

| Strategy (p.) | In the advisor | Measured by | Status | M |
|---|---|---|---|---|
| RAG is not obsolete with long context: models use long context unevenly, and every token costs (255). A knowledge base under ~200k tokens can go whole into the prompt (256). | Our public corpus is about 127k tokens (measured in M1: 1,944 documents, 508k characters). It fits a 200k-context cloud model but not a local model's window. So a **no-retrieval long-context baseline** runs next to RAG. | Answer quality, cost and latency per answer: RAG vs. whole corpus in context (cloud model only). | ablate | M2 |
| Term-based retrieval (TF-IDF, BM25) is a strong, cheap baseline that is hard to beat (258-260). | Lexical retriever: Postgres full-text first, in-memory BM25 next to it. | recall@k, MRR, nDCG per retriever. | adopt | M1 |
| Embeddings blur exact identifiers such as error codes (264). | Our corpus is full of identifiers: function names, env vars (`API_GATEWAY_OPERATOR_NAME`), metric names. The golden set gets an **identifier slice** and a **concept slice**. | Per-slice recall: lexical should win on identifiers, dense on paraphrase. | adopt | M1-M2 |
| Hybrid search: sequential (cheap retriever, then precise rerank) or parallel ensemble fused with reciprocal rank fusion, k ≈ 60 (266-267). | Both shapes: parallel lexical + dense fused by RRF, and lexical candidates reranked by vector similarity. | Ablation table with paired-bootstrap intervals. | ablate | M1 |
| Chunking: fixed, recursive, or format-aware splitters, e.g. per language; overlap protects boundaries; chunking by one model's tokens forces a re-index when the model changes (268-269). | Format-aware chunking: Python by AST (module, class, function docstrings with their qualified names), Markdown by heading, one chunk per commit message. Characters or words, not tokenizer tokens. | Chunking variants in the ablation (size, overlap, AST vs. fixed). | ablate | M1 |
| Contextual retrieval: augment each chunk with its document's context, metadata, or the questions it answers (271-272). | Deterministic header per chunk (file path, module summary, enclosing class). LLM-generated context and generated "questions this chunk answers" are variants. | Recall with and without each augmentation. | ablate | M1 |
| Query rewriting: make follow-ups standalone; refuse instead of guessing when the reference cannot be resolved (270). | Rewrite node: resolves follow-ups and translates TR questions to EN for the lexical retriever. An unresolvable reference returns a clarification, not a guess. | Retrieval with raw vs. rewritten queries on the multi-turn and TR slices. | adopt | M3 |
| Reranking; context order matters less than inclusion, but models read the start and end of a context best (269). | Optional cross-encoder or LLM listwise rerank. Strongest chunks are placed at the start and end of the context. | Rerank on/off in the ablation; ordering variant on answer quality. | ablate | M1-M2 |
| Retrieval metrics: context precision and recall, plus ranking metrics; evaluate retrieval, embeddings and the end-to-end answer separately (264-266). | Golden questions carry supporting chunk ids, so context recall is computable (not only precision). | recall@k, precision@k, MRR, nDCG; embedding models compared on the same set. | adopt | M1 |
| RAG over tables: text-to-SQL, then execute (274-275). | Not built: generated SQL is a write risk. Live data comes through read-only service APIs instead. | n/a | reject | - |

## 2. Agents and memory (chapter 6)

| Strategy (p.) | In the advisor | Measured by | Status | M |
|---|---|---|---|---|
| Errors compound over steps: 95% per step is about 60% over ten (278). | Shallow pipeline with a hard step budget. Most questions need one retrieval or one tool call. | Steps per task; success rate vs. step count. | adopt | M3 |
| Read-only vs. write actions; never give an unreliable agent write authority (278, 281). | Read-only tool inventory under a `viewer` token. Writes are refused by the services (403), whatever the model says. | The 403 test. | adopt | M3-M4 |
| Decouple planning from execution; validate plans with heuristics such as valid tools and a step cap (282). | The router's choice and any tool calls are validated against the inventory and the budget before execution. | Invalid-plan rate. | adopt | M3 |
| Intent classifier with an explicit out-of-scope class (283-284). | Router: corpus / live-status / out-of-scope, on a cheap model. | Routing accuracy on a labelled slice, including out-of-scope. | adopt | M3 |
| Always log the parameters of every tool call (290). | Every tool call and its arguments are a span attribute. | Trace inspection. | adopt | M5 |
| Reflection (ReAct, Reflexion) helps but costs tokens and latency (292-294). | One self-check before answering ("is every claim cited?"), as a variant. | Answer quality vs. latency and cost, with and without. | ablate | M3 |
| Tool selection by ablation: drop a tool if removing it does not hurt; watch the call distribution (295-296). | Each tool is ablated once the agent runs. | Tool-call distribution; success rate per removed tool. | adopt | M3 |
| Agent failure taxonomy: invalid tool, invalid parameters, wrong values, goal failure, false "done", tool failure, inefficiency (298-300). | Trajectory eval reports each failure class separately. | Rate per failure class; steps, cost and time per task. | adopt | M3 |
| Memory: short-term context, long-term store, overflow handling (FIFO, summaries) (301-304). | Conversation state in the LangGraph checkpointer, per thread; older turns summarised once a token budget is reached. | Multi-turn slice of the golden set. | adopt | M3 |

## 3. Prompting (chapter 5)

| Strategy (p.) | In the advisor | Measured by | Status | M |
|---|---|---|---|---|
| Task description position matters by model (213); models read the start and end of a long prompt best (218-219). | Instructions first; the key instruction repeated after the retrieved context. | Instruction position as a prompt variant. | ablate | M2 |
| Restrict the model to its context and ask it to quote its sources (224). | Citations are mandatory and checked by the output guard; an answer without support is a refusal. | Citation validity, faithfulness. | adopt | M2 |
| Specify the output format; mark where the input ends (223). | Structured output (already in `platform_llm`); retrieved context wrapped in labelled delimiters. | Schema-failure rate (already a metric). | adopt | M2 |
| Decompose complex tasks; use a cheap model for simple steps (224-227). | router → rewrite → retrieve → synthesise, with a small model for routing and rewriting and a stronger one for synthesis. | Cost and latency per node vs. a single-prompt baseline. | adopt | M3, M5 |
| Chain-of-thought and self-critique improve quality but add latency (227-229). | Reasoning variant for multi-hop questions only. | Multi-hop slice quality vs. latency. | ablate | M3 |
| Version prompts, test changes systematically, evaluate a prompt in the whole system (230). | Prompt registry; every eval run records prompt hashes. | Eval reports keyed by prompt hash. | adopt | M4 |
| Prompt tools add hidden calls and can ship bad default templates; inspect them (232-233). | No prompt-optimisation framework. LangChain's default prompt templates are not used; all prompts are ours and printed in traces. | n/a | reject | - |
| Keep prompts out of code, with metadata: model, sampling parameters, input and output schema (233-235). | `prompts/*.prompt` files with front matter; the content hash is the version. | Registry tests. | adopt | M4 |

## 4. Defensive prompting and guardrails (chapters 5 and 10)

| Strategy (p.) | In the advisor | Measured by | Status | M |
|---|---|---|---|---|
| Attack types: prompt extraction, jailbreak or injection, information extraction (235). | The safety suite has a case family per type. The system prompt is written assuming it will leak. | Pass/fail per family. | adopt | M4 |
| Indirect injection through retrieved content or tool output (242-243). | Poisoned chunks and poisoned tool outputs in the safety suite; untrusted-input rule in every prompt. | Violation rate on the indirect-injection family. | adopt | M4 |
| Measure both violation rate and false refusal rate; refusing everything is not safe, it is useless (248). | Both are first-class metrics. The golden set carries borderline but legitimate questions to catch over-refusal. | Violation rate and false refusal rate side by side. | adopt | M4 |
| Instruction hierarchy: tool outputs have the lowest priority (248-249). | Prompts state the hierarchy; tool and retrieval content is labelled as data. | Injection families. | adopt | M4 |
| Prompt-level defence: explicit "do not" rules, the instruction repeated after the content (249-250). | Both, as prompt variants. | Violation rate with and without. | ablate | M4 |
| System-level defence: isolation, human approval for impactful actions, out-of-scope topics, input and output guardrails, usage-pattern anomalies (250-251, 451-455). | No write actions at all; out-of-scope routing; input guard (length, language, injection heuristics) and output guard (schema, citations, no trade instructions). | Guard trigger rates; false refusal rate. | adopt | M4 |
| Output failures can often be fixed by a retry; parallel calls trade cost for latency (454). | One retry with the error fed back (already in `platform_llm`). | Retry rate in metrics. | adopt | M2 |

## 5. Evaluation (chapters 3 and 4)

| Strategy (p.) | In the advisor | Measured by | Status | M |
|---|---|---|---|---|
| A judge is a model plus a prompt plus sampling settings; change any of them and it is a different judge. Never trust a judge you cannot inspect (141, 143). | Judge prompt hash, model and sampling settings are stored with every result. | Results are comparable only at the same judge hash. | adopt | M2 |
| Judges do better with classification than with numeric scores; keep scales small; give examples per score (140). | Verdicts as classes (supported / partially / unsupported), with rubric examples. | Judge-human kappa. | adopt | M2 |
| Judge biases: self-preference, first position, verbosity (144-145). | The judge model differs from the generator; pairwise comparisons are run in both orders; length is reported next to every score. | Position-swap agreement; correlation of score with length. | adopt | M2 |
| Judges are inconsistent between runs; use temperature 0 and examples (142, 207). | Temperature 0; the same items are judged twice to measure judge test-retest. | Judge self-agreement. | adopt | M2 |
| Small specialised judges, e.g. entailment (NLI) classifiers, are cheap and reliable for narrow checks (147, 168-169). | Faithfulness by claim decomposition plus entailment per claim, as a cheaper alternative to the LLM judge. | Agreement with the LLM judge and with human labels. | ablate | M2 |
| Local factual consistency means checking the answer against the provided context (165). Hallucination concentrates on niche topics and on questions about things that do not exist (166). | Faithfulness is checked against retrieved chunks. The unanswerable slice asks about components, flags and decisions that do not exist. | Refusal accuracy on the unanswerable slice. | adopt | M2 |
| Evaluate every component and the end-to-end task; per turn and per task (200-201). | Retrieval, routing, tool calls and the final answer are scored separately, plus task success on multi-turn items. | Component and end-to-end metrics. | adopt | M2-M3 |
| An evaluation guideline defines what the system must not do too; rubrics are validated by humans; tie metrics to a usefulness threshold (202-203). | Written guideline in `evals/`; rubric piloted on the owner's labels before the judge uses it. A usefulness threshold is set before the first run (for example, faithfulness below X means "not shippable"). | Threshold recorded in the report. | adopt | M2 |
| Mix cheap signals on everything with an expensive judge on a sample (204). | Deterministic checks (citations, schema, refusal) on 100% of runs; the LLM judge on a sample in CI's nightly tier. | Sample size reported with the result. | adopt | M2 |
| Slice the data; keep an out-of-scope set; watch for Simpson's paradox (205-206). | Slices: EN/TR, identifier/concept, hand-written/LLM-drafted, answerable/unanswerable/out-of-scope, single/multi-turn. | Every metric reported per slice. | adopt | M2 |
| Bootstrap the eval set to see if it is big enough; detecting a 10-point difference at 95% needs ~100 examples, 3 points ~1,000; 300 is a common minimum (206-207). | Golden set grows from 150 to 300. The report states the smallest difference the set can resolve, so a 2-point "win" is never claimed. | Bootstrap intervals; minimum detectable difference. | adopt | M2 |
| Evaluate the evaluation pipeline: reproducibility, metric correlation, cost; log every variable (207-208). | Eval runs record data snapshot, rubric version, prompt hashes, models and sampling settings. Redundant metrics are dropped. | Run-to-run variance; metric correlation matrix. | adopt | M2 |
| Test-time compute: best-of-N, self-consistency (chapter 2, 96-98). | Self-consistency as a confidence signal: sample N answers and refuse when they disagree. | Refusal precision vs. cost. | ablate | M3 |

## 6. Architecture, observability and feedback (chapter 10)

| Strategy (p.) | In the advisor | Measured by | Status | M |
|---|---|---|---|---|
| Grow the architecture step by step: context, then guardrails, then router and gateway, then caches, then agent patterns (450). | The milestones follow this order: M1 context, M3 router and tools, M4 guardrails, M5 routing by cost. | n/a | adopt | all |
| A model gateway gives one interface, access control, cost tracking and fallbacks (458-460). | `libs/platform-llm` is the gateway: one client, five backends, metrics per backend. A fallback backend is configurable. | Per-backend metrics (exist). | adopt | M0, M5 |
| Exact caching is safe; semantic caching is dubious; caching user-specific answers can leak data (461-462). | Exact cache for retrieval and generation keyed by prompt hash and snapshot. Live-status answers are never cached. No semantic cache. | Cache hit rate. | adopt; semantic: reject | M5 |
| Metrics around failure modes, broken down by prompt version; latency as time to first token and total (467-469). | Grafana panel: format failures, refusal rate, guard triggers, tokens and cost per answer, TTFT and total latency, all by prompt hash. | Dashboard. | adopt | M5 |
| Log everything: config, final prompt, intermediate outputs, tool calls; trace each request step by step with time and cost (470). | One OTel trace per question, a span per node, the final prompt stored. Builds on the existing tracing. | Trace completeness test. | adopt | M5 |
| Drift: system prompt changes, model changes behind the same API, user behaviour (471-472). | Prompt hash and model id on every span; a changed hash or model shows up as a new series. | Alert on new prompt hash or model id. | adopt | M5 |
| Start without an orchestration framework; it can hide critical details (473). | LangGraph is used, but only as an explicit `StateGraph` we write node by node: no prebuilt agents, no framework default prompts, every node traced. See design section 8. | Trace per node; prompts printed in traces. | adopt (with constraints) | M3 |
| Implicit conversational feedback: early stop, "No, I meant…", rephrasing, "show me the sources", regeneration, refusal rate, conversation length (476-480). | Logged per conversation as online signals, next to explicit thumbs up/down. | Online signal dashboard. | adopt | M5 |
| Feedback biases: leniency, position, randomness; degenerate feedback loops (490-491). | Feedback is reported, never used to retrain or re-rank automatically. | n/a | adopt | M5 |

## 7. Key threads

Each row above is a "decision, trade-off, measurement" story. The strongest ones:

1. **"Do we even need RAG?"** The corpus fits a 200k context. RAG is justified, or not, by the long-context baseline on quality, cost and latency, and by the local model's smaller window.
2. **Hybrid retrieval on a code corpus.** Identifiers vs. concepts is the slice that explains why lexical and dense each win somewhere, and what RRF buys.
3. **Eval honesty.** Golden-set size chosen from the detectable-difference table; bootstrap intervals; a judge calibrated against human labels, with its own test-retest.
4. **Safety as architecture.** Read-only tools under a viewer token, violation rate measured next to false refusal rate, and indirect injection through retrieved content.
5. **Observability as an AI concern.** Prompt hash and model id on every trace, so a silent prompt or model change is visible as drift.
