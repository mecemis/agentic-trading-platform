# Squeeze model artifacts

`squeeze_model_*.json` files live here. **An empty directory is a valid,
expected state**, not a missing deployment step.

`model.py` finds no artifact, the engine returns `calibrated: false`, and the
API serves the decomposed evidence vector with an explicit disclaimer that the
score orders symbols and is not a probability. The surface is designed to be
useful in exactly that mode.

An artifact appears here only when
`scripts/research/2026-08-squeeze-calibration/calibrate.py --write-artifact`
runs **and every head clears every gate** in
`docs/research/2026-08-07-squeeze-radar-h0-brief.md` §6. The script refuses to
write one otherwise; do not hand-place a file here to "enable" the probability.

A malformed artifact raises at startup rather than silently degrading to
heuristic mode — the failure people actually get bitten by is believing a model
is deployed when it is not.
