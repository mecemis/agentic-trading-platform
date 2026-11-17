"""Operator-triggered backtest jobs (durable, resumable, persisted).

Reuses the in-process engine (``backtest_engine_svc.runner.run_backtest``) and
the shared DB loader; persists to the isolated ``backtest`` schema so ad-hoc
runs never pollute the autonomous promotion gate's cohort statistics.
"""
