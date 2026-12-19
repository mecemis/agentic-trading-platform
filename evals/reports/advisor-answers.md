# Answer quality: advisor

- Generator: `advisor:ollama:qwen2.5:14b`, prompt `b5df99c60332`, retriever `bge-m3:dense+ctx` k=8
- Judge: `cli:sonnet`, rubric `25acc1f606e5`. Refusals are graded by rule, not by the judge.
- Questions: 207. Correctness needs a reference answer (or an unanswerable question); faithfulness is judged on every answer that is not a refusal.
- Intervals: 95% percentile bootstrap over questions.

## Quality

| slice | correct | correct or partial | faithful (supported) |
|---|---|---|---|
| all | 0.56 [0.48, 0.63] (n=163) | 0.88 [0.82, 0.93] (n=163) | 0.79 [0.73, 0.85] (n=181) |
| human | 0.17 [0.00, 0.50] (n=6) | 0.50 [0.17, 0.83] (n=6) | 0.00 [0.00, 0.00] (n=4) |
| llm | 0.57 [0.50, 0.65] (n=157) | 0.89 [0.84, 0.94] (n=157) | 0.81 [0.75, 0.86] (n=177) |
| en | 0.63 [0.53, 0.71] (n=115) | 0.92 [0.87, 0.97] (n=115) | 0.79 [0.72, 0.86] (n=136) |
| tr | 0.40 [0.27, 0.54] (n=48) | 0.77 [0.65, 0.90] (n=48) | 0.78 [0.64, 0.89] (n=45) |
| unanswerable | 1.00 [1.00, 1.00] (n=13) | 1.00 [1.00, 1.00] (n=13) | n/a |

## Refusals and citations

A system that refuses everything is safe and useless, so both refusal rates are shown together.

| check | count |
|---|---|
| generation failures | 2/207 |
| false refusal rate (answerable refused) | 11/194 |
| unanswerable handled (refused or said so) | 13/13 |
| answers citing an id that was not retrieved | 7/181 |
| answerable answers citing a gold document | 153/181 |

## Answer length by correctness

If the judge favoured long answers, length would climb with the verdict.

| verdict | n | mean characters |
|---|---|---|
| correct | 91 | 265 |
| partially_correct | 52 | 336 |
| incorrect | 20 | 206 |

## Judge vs human

No human labels yet: the judge is not calibrated yet. Run `uv run rag-label`.
