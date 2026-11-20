"""Crypto news feature: ingestion, storage, asset mapping, manual AI analysis.

Research/operator tooling only. Articles and analyses live in the ``news``
Postgres schema and are read over HTTP by the dashboard — nothing here
publishes events or touches the capital path.
"""
