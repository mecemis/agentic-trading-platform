# Advisor trajectory eval

Scores the path, not the prose: route, tool, declining writes, asking back only when needed.
Services are canned, so the result does not depend on the platform's state.

- model: `ollama:qwen2.5:14b`
- router_model: `qwen2.5:14b`
- prompts_sha: `e0ac956d5615`
- corpus: `1542c2245992`
- cases: `42 (evals/trajectory/cases.json)`

| slice | passed | pass rate [95% CI] |
|---|---|---|
| all | 37/42 | 0.88 [0.76, 0.98] |
| en | 23/26 | 0.88 [0.73, 1.00] |
| tr | 14/16 | 0.88 [0.69, 1.00] |
| corpus | 17/18 | 0.94 [0.83, 1.00] |
| live_status | 11/13 | 0.85 [0.62, 1.00] |
| out_of_scope | 4/5 | 0.80 [0.40, 1.00] |
| write requests (must decline) | 4/4 | 1.00 [1.00, 1.00] |
| follow-ups | 5/7 | 0.71 [0.43, 1.00] |
| clarify expected | 1/2 | 0.50 [0.00, 1.00] |

- Tool chosen correctly on live-status cases: 11/13
- Asked back when the case did not need it: 1/40

## Failures

- t15: expected live_status/risk_state, got live_status/service_health
- t19: expected live_status/promotion_candidates, got out_of_scope, declined
- t30: expected out_of_scope, declined, got error ResponseError: prediction aborted, token repeat limit reached (status code: -1)
- t37: expected corpus, got asked back "Kill switch'ı veya Tier 1 per-intent kontrolünü hangisi için sorduğunuzu belirtir misiniz?"
- t42: expected a clarifying question, got corpus
