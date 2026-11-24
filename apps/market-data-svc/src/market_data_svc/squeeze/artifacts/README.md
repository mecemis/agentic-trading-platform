# Squeeze model artifacts

`squeeze_model_*.json` files live here. **An empty directory is a valid,
expected state**, not a missing deployment step.

`model.py` finds no artifact, the engine returns `calibrated: false`, and the
API serves the decomposed evidence vector with an explicit disclaimer that the
score orders symbols and is not a probability. The surface is designed to be
useful in exactly that mode.

An artifact appears here only when a calibration run clears every validation
gate. Without one the scanner runs in heuristic mode and reports no
probability; do not hand-place a file here to "enable" it.

A malformed artifact raises at startup rather than silently degrading to
heuristic mode — the failure people actually get bitten by is believing a model
is deployed when it is not.
