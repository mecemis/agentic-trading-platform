# Retrieval ablation

- Snapshot: `49ae70b4935b` (committed 2026-12-14T18:19:35+03:00)
- Corpus: 1944 documents (commit 60, docstring 1811, markdown 73), 1987 structural chunks, 507,914 characters (~126,978 tokens at 4 chars/token)
- Golden set: n=45 (en 35, tr 10; concept 32, identifier 13); authors: claude (unreviewed) 45
- Embedding model: `nomic-embed-text`; retrieval depth 10; RRF k=60 over the top 50 of each retriever
- `chars@10` is the text the top 10 chunks put in front of the model: larger chunks raise document recall partly by spending more context, so compare recall at similar `chars@10`.
- Intervals: 95% percentile bootstrap over questions (2,000 resamples, seed 0). A difference whose interval contains 0 is not resolved by this set.

## Overall

| arm | recall@5 | recall@10 | mrr@10 | ndcg@10 | hit@5 | chars@10 |
|---|---|---|---|---|---|---|
| lexical | 0.46 [0.32, 0.60] | 0.56 [0.42, 0.69] | 0.37 [0.25, 0.48] | 0.40 [0.29, 0.51] | 0.51 [0.36, 0.67] | 3,488 [2,972, 4,015] |
| lexical+ctx | 0.52 [0.38, 0.66] | 0.64 [0.51, 0.77] | 0.48 [0.35, 0.60] | 0.49 [0.38, 0.61] | 0.58 [0.42, 0.71] | 3,056 [2,539, 3,511] |
| dense | 0.56 [0.42, 0.69] | 0.60 [0.47, 0.73] | 0.41 [0.30, 0.53] | 0.46 [0.34, 0.57] | 0.60 [0.47, 0.73] | 5,098 [4,555, 5,631] |
| dense+ctx | 0.61 [0.49, 0.73] | 0.72 [0.60, 0.84] | 0.48 [0.37, 0.61] | 0.53 [0.43, 0.65] | 0.69 [0.56, 0.82] | 3,884 [3,383, 4,400] |
| hybrid | 0.51 [0.38, 0.64] | 0.61 [0.48, 0.74] | 0.42 [0.30, 0.55] | 0.46 [0.35, 0.57] | 0.60 [0.47, 0.73] | 4,801 [4,270, 5,338] |
| hybrid+ctx | 0.58 [0.44, 0.71] | 0.71 [0.59, 0.83] | 0.49 [0.37, 0.61] | 0.52 [0.42, 0.63] | 0.62 [0.49, 0.76] | 3,566 [3,139, 4,014] |
| fixed:lexical | 0.61 [0.49, 0.73] | 0.70 [0.58, 0.82] | 0.47 [0.35, 0.59] | 0.49 [0.39, 0.60] | 0.71 [0.58, 0.84] | 6,098 [5,446, 6,690] |
| fixed:dense | 0.69 [0.56, 0.81] | 0.76 [0.63, 0.87] | 0.55 [0.44, 0.67] | 0.58 [0.47, 0.68] | 0.73 [0.60, 0.84] | 6,734 [6,425, 7,023] |
| fixed:hybrid | 0.67 [0.53, 0.79] | 0.73 [0.61, 0.84] | 0.53 [0.41, 0.65] | 0.55 [0.44, 0.66] | 0.71 [0.58, 0.84] | 6,765 [6,454, 7,046] |

## Recall@10 by slice

| slice | n | lexical | lexical+ctx | dense | dense+ctx | hybrid | hybrid+ctx | fixed:lexical | fixed:dense | fixed:hybrid |
|---|---|---|---|---|---|---|---|---|---|---|
| en | 35 | 0.67 [0.54, 0.80] | 0.74 [0.61, 0.87] | 0.74 [0.60, 0.89] | 0.86 [0.74, 0.94] | 0.73 [0.60, 0.86] | 0.84 [0.73, 0.94] | 0.83 [0.71, 0.93] | 0.86 [0.74, 0.96] | 0.83 [0.71, 0.93] |
| concept | 32 | 0.53 [0.38, 0.69] | 0.53 [0.38, 0.69] | 0.56 [0.41, 0.73] | 0.62 [0.47, 0.78] | 0.55 [0.39, 0.70] | 0.61 [0.45, 0.77] | 0.67 [0.52, 0.81] | 0.69 [0.53, 0.84] | 0.66 [0.52, 0.80] |
| identifier | 13 | 0.62 [0.38, 0.85] | 0.92 [0.77, 1.00] | 0.69 [0.46, 0.92] | 0.96 [0.88, 1.00] | 0.77 [0.54, 1.00] | 0.96 [0.88, 1.00] | 0.77 [0.54, 0.96] | 0.92 [0.77, 1.00] | 0.92 [0.77, 1.00] |
| tr | 10 | 0.15 [0.00, 0.35] | 0.30 [0.10, 0.60] | 0.10 [0.00, 0.30] | 0.25 [0.05, 0.50] | 0.20 [0.00, 0.50] | 0.25 [0.05, 0.50] | 0.25 [0.00, 0.50] | 0.40 [0.10, 0.70] | 0.40 [0.10, 0.70] |

## Paired differences vs lexical

| arm | Δ recall@10 | Δ mrr@10 |
|---|---|---|
| lexical+ctx | +0.09 [+0.00, +0.19] | +0.11 [+0.03, +0.21] |
| dense | +0.04 [-0.06, +0.14] | +0.05 [-0.06, +0.16] |
| dense+ctx | +0.17 [+0.06, +0.29] | +0.12 [+0.03, +0.22] |
| hybrid | +0.06 [-0.02, +0.13] | +0.06 [+0.01, +0.12] |
| hybrid+ctx | +0.16 [+0.06, +0.27] | +0.12 [+0.05, +0.20] |
| fixed:lexical | +0.14 [+0.07, +0.24] | +0.11 [+0.03, +0.19] |
| fixed:dense | +0.20 [+0.09, +0.32] | +0.18 [+0.06, +0.32] |
| fixed:hybrid | +0.18 [+0.08, +0.29] | +0.16 [+0.09, +0.25] |

## Cross-lingual: Turkish question minus its English twin

Recall@10 over 10 TR/EN pairs with the same gold documents. Negative means Turkish loses.

| arm | Δ recall@10 (tr - en) |
|---|---|
| lexical | -0.40 [-0.70, -0.05] |
| lexical+ctx | -0.25 [-0.60, +0.10] |
| dense | -0.65 [-0.90, -0.40] |
| dense+ctx | -0.60 [-0.85, -0.35] |
| hybrid | -0.50 [-0.75, -0.25] |
| hybrid+ctx | -0.55 [-0.85, -0.25] |
| fixed:lexical | -0.45 [-0.75, -0.20] |
| fixed:dense | -0.45 [-0.75, -0.15] |
| fixed:hybrid | -0.40 [-0.65, -0.15] |
