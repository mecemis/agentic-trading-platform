"""Ingestion adapters: structured (narrative.observations) + news feeds.

Each adapter yields :class:`~llm_research_svc.models.EventCandidate` objects.
I/O (DB session, feed parser, HTTP client) is injected so the transform logic
is unit-testable without infrastructure.
"""
