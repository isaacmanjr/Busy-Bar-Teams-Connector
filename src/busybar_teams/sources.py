from __future__ import annotations

from .auth import MicrosoftTokenProvider
from .config import AppConfig, ConfigurationError
from .connector import PresenceReader
from .graph import TeamsGraphPresenceClient
from .local_presence import TeamsLogPresenceReader


def create_presence_reader(config: AppConfig) -> PresenceReader:
    if config.teams.source == "local_logs":
        return TeamsLogPresenceReader(config.teams)
    if config.teams.source == "graph":
        if config.microsoft is None:
            raise ConfigurationError(
                "microsoft configuration is required when teams.source is graph"
            )
        provider = MicrosoftTokenProvider(config.microsoft)
        return TeamsGraphPresenceClient(config.microsoft, provider)
    raise ConfigurationError(f"Unsupported Teams presence source: {config.teams.source}")
