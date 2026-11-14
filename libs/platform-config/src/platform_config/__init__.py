"""platform-config -- Clock abstraction, database, NATS, and platform settings."""

from platform_config.clock import (
    Clock,
    SimulationClock,
    WallClock,
    get_clock,
    set_clock,
)
from platform_config.database import Base, close_db, get_engine, get_session, init_db
from platform_config.nats_client import NatsBus, get_nats
from platform_config.settings import PlatformSettings, RiskEngineSettings

__all__ = [
    "Base",
    "Clock",
    "NatsBus",
    "PlatformSettings",
    "RiskEngineSettings",
    "SimulationClock",
    "WallClock",
    "close_db",
    "get_clock",
    "get_engine",
    "get_nats",
    "get_session",
    "init_db",
    "set_clock",
]
