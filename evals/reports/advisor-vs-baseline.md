# Answer quality: advisor vs baseline

Same golden questions, same judge. Each row pairs the questions graded in both runs;
the gap is advisor minus baseline with a 95% paired bootstrap interval (it spans 0 when the set cannot tell).

## correct

| slice | n | advisor | baseline | gap [95% CI] |
|---|---|---|---|---|
| all | 163 | 0.56 | 0.56 | +0.00 [-0.04, +0.04] |
| en | 115 | 0.63 | 0.61 | +0.02 [-0.03, +0.07] |
| tr | 48 | 0.40 | 0.44 | -0.04 [-0.12, +0.04] |
| unanswerable | 13 | 1.00 | 1.00 | +0.00 [+0.00, +0.00] |

## correct or partial

| slice | n | advisor | baseline | gap [95% CI] |
|---|---|---|---|---|
| all | 163 | 0.88 | 0.88 | -0.01 [-0.02, +0.01] |
| en | 115 | 0.92 | 0.92 | +0.00 [-0.03, +0.03] |
| tr | 48 | 0.77 | 0.79 | -0.02 [-0.06, +0.00] |
| unanswerable | 13 | 1.00 | 1.00 | +0.00 [+0.00, +0.00] |

## faithful (supported)

| slice | n | advisor | baseline | gap [95% CI] |
|---|---|---|---|---|
| all | 181 | 0.79 | 0.78 | +0.01 [-0.03, +0.05] |
| en | 136 | 0.79 | 0.79 | +0.01 [-0.04, +0.05] |
| tr | 45 | 0.78 | 0.76 | +0.02 [-0.04, +0.09] |
| unanswerable | 0 | n/a | n/a | n/a |

Per question (correct > partial > incorrect): advisor better on 7, worse on 6, same on 150.
