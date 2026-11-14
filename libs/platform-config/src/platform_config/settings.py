"""Platform-wide configuration via pydantic-settings.

Environment variables are read with the ``PLATFORM_`` prefix by default.
"""

from __future__ import annotations

import os
from typing import Any, Literal

from pydantic import model_validator
from pydantic_settings import BaseSettings

#: Infrastructure every service shares. A service subclass reads them with its
#: own prefix (``PAPER_EXECUTION_DATABASE_URL``); when that is unset the shared
#: ``PLATFORM_*`` value applies before the built-in default.
_SHARED_INFRA_FIELDS: tuple[str, ...] = ("nats_url", "database_url", "redis_url")


class PlatformSettings(BaseSettings):
    """Core infrastructure settings shared by every service."""

    model_config = {"env_prefix": "PLATFORM_"}

    nats_url: str = "nats://localhost:4222"
    database_url: str = "postgresql+asyncpg://platform:platform@localhost:5432/platform"
    redis_url: str = "redis://localhost:6379/0"
    platform_env: Literal["dev", "staging", "prod"] = "dev"
    trading_env: Literal["live", "paper", "backtest", "shadow"] = "paper"
    log_level: str = "INFO"
    log_format: Literal["json", "console"] = "json"

    @model_validator(mode="before")
    @classmethod
    def _fall_back_to_shared_infra(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        for field in _SHARED_INFRA_FIELDS:
            shared = os.environ.get(f"PLATFORM_{field.upper()}")
            if shared is not None and field not in data:
                data[field] = shared
        return data


class RiskEngineSettings(BaseSettings):
    """Settings for communicating with the risk engine."""

    model_config = {"env_prefix": "RISK_ENGINE_"}

    url: str = "http://localhost:8100"
    timeout_ms: int = 500
