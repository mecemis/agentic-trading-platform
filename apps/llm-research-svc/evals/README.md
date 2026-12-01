# LLM layer: before/after measurement

The service's LLM calls moved from hand-written `httpx` clients (one per
provider) to `LangChainClient`, a LangChain chat model plus JSON-schema
validation and one retry with the validation error fed back. This directory
measures what that change did, on the real classifier and real models.

## What is measured

`before_after.py` runs `EventClassifier` (classify, then self-critique) over
[`classify_events.json`](classify_events.json): 24 synthetic, hand-labelled
crypto events (13 that should lower risk, 11 routine ones). Every project,
venue and stablecoin in it is invented. Each event goes through two pipelines
that differ only in the LLM layer:

- **Before**: the pre-LangChain client, frozen in
  [`baseline_ollama_client.py`](baseline_ollama_client.py) and
  [`baseline_cloudflare_client.py`](baseline_cloudflare_client.py). It returns
  whatever the model sent, unchecked, with no retry.
- **After**: the current `LangChainClient` with the backend's profile.

Same model, same prompts (apart from one formatting sentence the old clients
appended), same `max_tokens` (the classifier's 1024). The pipeline order
alternates per event so neither always gets a warm cache.

The metrics:

- **Events with a signal draft**: the classifier drops an event when the
  model's answer cannot be used.
- **Schema-valid answers**: on the first try, and after the client's own
  handling (only the new client retries).
- **Direction / event-type accuracy** against the labels; a dropped event
  counts as a miss.
- **Latency per event** (both passes) and **tokens per event**.

## Results

Run on 2026-12-02, one run per model: temperature 0 on Ollama, the provider default on Workers AI.

**ollama / `qwen2.5:7b`**, 24 events

| | Before (httpx) | After (LangChain) |
|---|---|---|
| Events with a signal draft | 100% | 100% |
| Schema-valid answers, first try | 100% | 100% |
| Schema-valid answers, final | 100% | 100% |
| Direction accuracy | 79% | 67% |
| Event-type accuracy | 71% | 75% |
| Latency per event, p50 | 9.6 s | 10.1 s |
| Latency per event, p95 | 11.0 s | 12.7 s |
| Input tokens per event | 561 | 535 |
| Output tokens per event | 165 | 175 |

**cloudflare / `@cf/meta/llama-3.3-70b-instruct-fp8-fast`**, 24 events

| | Before (httpx) | After (LangChain) |
|---|---|---|
| Events with a signal draft | 100% | 100% |
| Schema-valid answers, first try | 100% | 100% |
| Schema-valid answers, final | 100% | 100% |
| Direction accuracy | 100% | 96% |
| Event-type accuracy | 100% | 100% |
| Latency per event, p50 | 3.4 s | 2.8 s |
| Latency per event, p95 | 8.3 s | 4.9 s |
| Input tokens per event | 979 | 969 |
| Output tokens per event | 128 | 121 |

**cloudflare / `@cf/openai/gpt-oss-120b`**, 24 events

| | Before (httpx) | After (LangChain) |
|---|---|---|
| Events with a signal draft | 96% | 100% |
| Schema-valid answers, first try | 98% | 100% |
| Schema-valid answers, final | 98% | 100% |
| Direction accuracy | 88% | 96% |
| Event-type accuracy | 96% | 100% |
| Latency per event, p50 | 9.0 s | 7.3 s |
| Latency per event, p95 | 15.3 s | 14.3 s |
| Input tokens per event | 1015 | 1058 |
| Output tokens per event | 612 | 627 |

**Workers AI / `@cf/qwen/qwen3.8-27b`** (partial). The run stopped on the
account's daily Workers AI limit after 7 events had gone through both
pipelines. Of those 7, the old client produced a signal for 3 and the new one
for 6. On those 7 events the new client rejected 6 first answers, and its
retry turned 5 of them into a valid answer. This model reasons before it answers.
When the reasoning runs long, it fills the classifier's 1024-token output
budget and no JSON is left in the reply.

Raw per-event data for the complete runs is in [`results/`](results/).

## Reading the numbers

- **Where the model already keeps to the schema, the layer changes little.**
  Ollama constrains decoding to the schema (`format`), and Llama 3.3 follows
  it on its own, so both clients got 100% valid answers on those models.
  Latency and tokens are within run-to-run noise.
- **Where it does not, validation plus one retry is the difference.**
  gpt-oss-120b sent malformed JSON once: the old client raised and the event
  was dropped, while the new client's run had no failures. On qwen3.8 the gap
  is larger (3 of 7 against 6 of 7).
- **Accuracy differences between the two columns are noise, not the layer.**
  24 events is a small set, and the prompts differ by one sentence. On
  qwen2.5:7b, 6 events changed direction between the runs, 3 each way, while
  the rest of the pipeline was identical.
- **Reasoning models need a larger output budget.** The truncation seen on
  qwen3.8 comes from `max_tokens`, not from the client. A higher floor for
  models that reason, like the one the Claude backend already sets, would
  remove most of those retries.

## Run it

```bash
# Ollama (free, local); pull the model first
PYTHONPATH=apps/llm-research-svc/src uv run python apps/llm-research-svc/evals/before_after.py \
    --backend ollama --model qwen2.5:7b

# Workers AI: spends neurons from the account's daily allowance
LLM_RESEARCH_CLOUDFLARE_ACCOUNT_ID=... LLM_RESEARCH_CLOUDFLARE_API_TOKEN=... \
PYTHONPATH=apps/llm-research-svc/src uv run python apps/llm-research-svc/evals/before_after.py \
    --backend cloudflare --model @cf/openai/gpt-oss-120b
```

`--limit N` runs only the first N events. Each run writes
`results/<backend>-<model>.json` and prints the table.
