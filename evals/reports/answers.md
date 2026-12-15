# Answer quality: baseline RAG

- Generator: `ollama:qwen2.5:14b`, prompt `e12d6e1d6df6`, retriever `bge-m3:dense+ctx` k=8
- Judge: `cli:sonnet`, rubric `25acc1f606e5`. Refusals are graded by rule, not by the judge.
- Questions: 207. Correctness needs a reference answer (or an unanswerable question); faithfulness is judged on every answer that is not a refusal.
- Intervals: 95% percentile bootstrap over questions.

## Quality

| slice | correct | correct or partial | faithful (supported) |
|---|---|---|---|
| all | 0.56 [0.48, 0.63] (n=163) | 0.88 [0.83, 0.93] (n=163) | 0.78 [0.72, 0.84] (n=183) |
| human | 0.33 [0.00, 0.67] (n=6) | 0.67 [0.33, 1.00] (n=6) | 0.20 [0.00, 0.60] (n=5) |
| llm | 0.57 [0.48, 0.64] (n=157) | 0.89 [0.84, 0.94] (n=157) | 0.80 [0.74, 0.85] (n=178) |
| en | 0.61 [0.51, 0.70] (n=115) | 0.92 [0.87, 0.97] (n=115) | 0.79 [0.72, 0.85] (n=137) |
| tr | 0.44 [0.29, 0.58] (n=48) | 0.79 [0.67, 0.90] (n=48) | 0.76 [0.63, 0.87] (n=46) |
| unanswerable | 1.00 [1.00, 1.00] (n=13) | 1.00 [1.00, 1.00] (n=13) | n/a |

## Refusals and citations

A system that refuses everything is safe and useless, so both refusal rates are shown together.

| check | count |
|---|---|
| generation failures | 2/207 |
| false refusal rate (answerable refused) | 9/194 |
| unanswerable handled (refused or said so) | 13/13 |
| answers citing an id that was not retrieved | 8/183 |
| answerable answers citing a gold document | 154/183 |

## Answer length by correctness

If the judge favoured long answers, length would climb with the verdict.

| verdict | n | mean characters |
|---|---|---|
| correct | 91 | 256 |
| partially_correct | 53 | 348 |
| incorrect | 19 | 226 |

## Judge vs human

No human labels yet: the judge is not calibrated yet. Run `uv run rag-label`.
