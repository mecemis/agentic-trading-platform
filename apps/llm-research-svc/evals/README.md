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
  [`baseline_ollama_client.py`](baseline_ollama_client.py). It returns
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

Run on 2026-12-02 on local Ollama, temperature 0.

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

Raw per-event data is in [`results/`](results/).

## Reading the numbers

- **The new layer costs nothing on a schema-constrained model.** Ollama
  constrains decoding to the schema (`format`), so both clients got 100% valid
  answers. Latency and tokens are within run-to-run noise.
- **Validation plus one retry is what the new layer adds.** It matters on
  models that answer in free text and sometimes break the JSON: the old client
  dropped such an event, the new one feeds the validation error back and asks
  again. The unit tests cover that path with scripted bad answers.
- **Accuracy differences between the two columns are noise, not the layer.**
  24 events is a small set, and the prompts differ by one sentence. On
  qwen2.5:7b, 6 events changed direction between the runs, 3 each way, while
  the rest of the pipeline was identical.

## Run it

```bash
# Ollama (free, local); pull the model first
PYTHONPATH=apps/llm-research-svc/src uv run python apps/llm-research-svc/evals/before_after.py \
    --backend ollama --model qwen2.5:7b
```

`--limit N` runs only the first N events. Each run writes
`results/<backend>-<model>.json` and prints the table.
