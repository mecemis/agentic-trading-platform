# Golden set

Questions the advisor must answer, each labelled with the documents that answer it.
Every file here is pinned to the same corpus snapshot (a git commit), so labels stay
valid while the code moves on. Re-pinning is a deliberate act: change `snapshot` in
every file and run the check.

| file | written by | status |
|---|---|---|
| `golden-seed.json` | Claude, from the corpus index (45 answerable, 8 unanswerable) | unreviewed |
| `golden-human.json` | The owner's own past questions, then new ones (target 30-50) | labels unreviewed |
| `golden-drafted.json` | Claude Sonnet via `uv run rag-golden-draft`, filtered and screened (148) | unreviewed |

`uv run rag-golden-check` prints the current counts by origin and type.

Results are always reported per origin (`human` vs `llm`): LLM-drafted questions
reuse the corpus wording and make retrieval look better than it is.

## Fields

| field | meaning |
|---|---|
| `id` | unique across all files; hand-written ones use `h001`, `h002`, … |
| `question` | as a user would type it, in English or Turkish |
| `lang` | `en` or `tr` |
| `type` | `answerable`, `multi-hop` (needs two or more documents together) or `unanswerable` (the corpus does not answer it; the advisor must say so) |
| `slice` | `identifier` if the question names a function, class, env var, metric or subject; otherwise `concept` |
| `gold` | document ids that hold the answer. Empty for `unanswerable`, at least two for `multi-hop` |
| `reference` | optional: the answer in one to three sentences, in your own words. The answer judge needs it, so fill it in when you can |
| `origin` | `human` or `llm` |
| `author` | who wrote it |
| `reviewed` | `true` once a person has checked the question, the labels and the reference |
| `pair` | optional: the id of the same question in the other language, for the cross-lingual comparison |

A document id is one Markdown section (`docs/adr/001-nats-over-kafka.md#rationale`),
one Python docstring (`path.py` for the module, `path.py::Class.method` for a unit)
or one commit message (`commit:<first 12 characters of the sha>`). Label the documents
that hold the answer, not the ones that only mention the topic: recall is the share
of gold documents found in the top 10.

## Writing questions

1. Write the question **before** you search. Searching first makes you reuse the
   corpus wording, which is exactly the bias the human set exists to avoid.
2. Find the documents that answer it:

   ```bash
   uv run rag-search "what happens to an intent when the kill switch is on"
   uv run rag-search --lexical "OutboxDispatcher"      # exact names, no Ollama needed
   uv run rag-search --doc apps/risk-engine-svc/src    # every id under a path
   ```

   The search runs against the pinned snapshot, so its ids are the ones to use. If
   the answer is not in the top 10, still label the right documents: that is a
   retrieval miss the set should record.
3. Add the entry to `golden-human.json` and check the whole set:

   ```bash
   uv run rag-golden-check
   ```

   It fails on a label that is not in the snapshot or a broken `pair`, and prints
   progress towards 300 questions with at least 100 hand-written.

A useful mix for the hand-written 100: about 60 answerable, 15 multi-hop and 15
unanswerable (including components that do not exist, where models hallucinate most),
with around 25 in Turkish and 20 in the identifier slice. Live-status, out-of-scope
and adversarial questions come with the agent (M3) and the safety suite (M4).

## Example

```json
{
  "id": "h001",
  "question": "Kill switch açıkken bir pozisyonu kapatabilir miyim?",
  "lang": "tr",
  "type": "answerable",
  "slice": "concept",
  "gold": ["apps/risk-engine-svc/src/risk_engine_svc/checks.py::check_kill_switch"],
  "reference": "Evet. Kill switch yeni risk açan emirleri reddeder ama pozisyonu kapatan emirlere izin verir.",
  "origin": "human",
  "author": "owner",
  "reviewed": true
}
```
