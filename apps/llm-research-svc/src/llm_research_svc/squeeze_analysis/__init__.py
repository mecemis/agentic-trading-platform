"""AI interpretation of the Squeeze Radar's evidence for one symbol.

Advisory narration of a surface that is itself advisory: it reads the scorer's
own output (never recomputing it) and explains what the evidence supports. The
output schema cannot express a trade instruction, and the prompt is handed the
calibration numbers precisely so the narrative cannot quietly upgrade an
ordering score into a forecast.

Same posture as ``market_analysis`` and ``narrative_analysis``: synchronous,
ephemeral, no persistence, nothing on the capital path.
"""
