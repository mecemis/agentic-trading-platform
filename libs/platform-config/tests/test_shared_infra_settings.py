"""Service settings fall back to the shared PLATFORM_* infrastructure values.

Every service subclasses PlatformSettings with its own env prefix, so a
service read only ``<PREFIX>_DATABASE_URL`` and silently used the default
when just ``PLATFORM_DATABASE_URL`` was set — pointing it at whatever database
happened to listen on the default port.
"""

from __future__ import annotations

import pytest

from platform_config.settings import PlatformSettings

pytestmark = pytest.mark.unit


class _ServiceSettings(PlatformSettings):
    model_config = {"env_prefix": "EXAMPLE_SVC_"}


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("DATABASE_URL", "NATS_URL", "REDIS_URL"):
        monkeypatch.delenv(f"PLATFORM_{name}", raising=False)
        monkeypatch.delenv(f"EXAMPLE_SVC_{name}", raising=False)


def test_service_uses_platform_value_when_it_has_none_of_its_own(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PLATFORM_DATABASE_URL", "postgresql+asyncpg://u:p@db:6543/x")
    monkeypatch.setenv("PLATFORM_NATS_URL", "nats://bus:5222")
    monkeypatch.setenv("PLATFORM_REDIS_URL", "redis://cache:7379/0")

    settings = _ServiceSettings()

    assert settings.database_url == "postgresql+asyncpg://u:p@db:6543/x"
    assert settings.nats_url == "nats://bus:5222"
    assert settings.redis_url == "redis://cache:7379/0"


def test_service_specific_value_wins_over_platform_value(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PLATFORM_DATABASE_URL", "postgresql+asyncpg://u:p@shared:5432/x")
    monkeypatch.setenv("EXAMPLE_SVC_DATABASE_URL", "postgresql+asyncpg://u:p@own:5432/x")

    assert _ServiceSettings().database_url == "postgresql+asyncpg://u:p@own:5432/x"


def test_explicit_constructor_value_wins_over_both(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PLATFORM_NATS_URL", "nats://shared:4222")

    assert _ServiceSettings(nats_url="nats://explicit:4222").nats_url == "nats://explicit:4222"


def test_defaults_apply_when_nothing_is_set() -> None:
    assert _ServiceSettings().nats_url == "nats://localhost:4222"
