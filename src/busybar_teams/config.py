from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .models import TeamsStatus

APP_DIR_NAME = "BusyBarTeamsConnector"
_GUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?$")
_APP_NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_TENANT_RE = re.compile(r"^[A-Za-z0-9.-]{1,255}$")


class ConfigurationError(ValueError):
    """Configuration is missing, malformed, or unsafe to use."""


def app_data_dir() -> Path:
    override = os.environ.get("BUSYBAR_TEAMS_HOME")
    if override:
        return Path(override).expanduser().resolve()
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA")
        if base:
            return Path(base) / APP_DIR_NAME
        return Path.home() / "AppData" / "Local" / APP_DIR_NAME
    base = os.environ.get("XDG_CONFIG_HOME")
    return (Path(base) if base else Path.home() / ".config") / APP_DIR_NAME


def default_config_path() -> Path:
    override = os.environ.get("BUSYBAR_TEAMS_CONFIG")
    return Path(override).expanduser().resolve() if override else app_data_dir() / "config.json"


def default_token_cache_path() -> Path:
    return app_data_dir() / "token_cache.bin"


def default_log_path() -> Path:
    return app_data_dir() / "logs" / "connector.log"


def default_teams_log_dir() -> Path:
    override = os.environ.get("BUSYBAR_TEAMS_LOG_DIR")
    if override:
        return Path(os.path.expandvars(override)).expanduser().resolve()
    base = os.environ.get("LOCALAPPDATA")
    if base:
        return (
            Path(base)
            / "Packages"
            / "MSTeams_8wekyb3d8bbwe"
            / "LocalCache"
            / "Microsoft"
            / "MSTeams"
            / "Logs"
        )
    return (
        Path.home()
        / "AppData"
        / "Local"
        / "Packages"
        / "MSTeams_8wekyb3d8bbwe"
        / "LocalCache"
        / "Microsoft"
        / "MSTeams"
        / "Logs"
    )


@dataclass(frozen=True, slots=True)
class MicrosoftConfig:
    client_id: str
    tenant_id: str = "organizations"
    request_timeout_seconds: float = 10.0


@dataclass(frozen=True, slots=True)
class TeamsConfig:
    source: str = "local_logs"
    poll_interval_seconds: float = 2.0
    log_directory: str = ""
    stale_after_seconds: float = 900.0

    def resolved_log_directory(self) -> Path:
        if not self.log_directory:
            return default_teams_log_dir()
        expanded = os.path.expandvars(self.log_directory)
        return Path(expanded).expanduser().resolve()


@dataclass(frozen=True, slots=True)
class BusyBarConfig:
    address: str = "10.0.4.20"
    access_key: str = ""
    application_name: str = "teams-presence"
    compatibility_mode: str = "warn"
    displays: tuple[str, ...] = ("front",)
    priority: int = 80
    request_timeout_seconds: float = 5.0
    clear_on_exit: bool = False


@dataclass(frozen=True, slots=True)
class BehaviorConfig:
    render_heartbeat_seconds: float = 600.0
    max_backoff_seconds: float = 300.0
    display_watchdog_seconds: float = 15.0


@dataclass(frozen=True, slots=True)
class StatusStyle:
    label: str
    background_color: str
    text_color: str


def default_statuses() -> dict[str, StatusStyle]:
    return {
        TeamsStatus.AVAILABLE.value: StatusStyle("AVAILABLE", "#6BB700", "#FFFFFF"),
        TeamsStatus.BUSY.value: StatusStyle("BUSY", "#C4314B", "#FFFFFF"),
        TeamsStatus.DO_NOT_DISTURB.value: StatusStyle("DND", "#C4314B", "#FFFFFF"),
        TeamsStatus.PRESENTING.value: StatusStyle("PRESENTING", "#C4314B", "#FFFFFF"),
        TeamsStatus.IN_CALL.value: StatusStyle("IN CALL", "#C4314B", "#FFFFFF"),
        TeamsStatus.IN_MEETING.value: StatusStyle("IN MEETING", "#C4314B", "#FFFFFF"),
        TeamsStatus.AWAY.value: StatusStyle("AWAY", "#F8D22A", "#101010"),
        TeamsStatus.BE_RIGHT_BACK.value: StatusStyle("BRB", "#F8D22A", "#101010"),
        TeamsStatus.OUT_OF_OFFICE.value: StatusStyle("OOO", "#B4009E", "#FFFFFF"),
        TeamsStatus.OFFLINE.value: StatusStyle("OFFLINE", "#8A8886", "#FFFFFF"),
        TeamsStatus.UNKNOWN.value: StatusStyle("UNKNOWN", "#605E5C", "#FFFFFF"),
        "auth_required": StatusStyle("SIGN IN", "#6264A7", "#FFFFFF"),
        "source_error": StatusStyle("TEAMS UNKNOWN", "#605E5C", "#FFFFFF"),
        "error": StatusStyle("SYNC ERROR", "#CA5010", "#FFFFFF"),
    }


@dataclass(frozen=True, slots=True)
class AppConfig:
    microsoft: MicrosoftConfig | None = None
    teams: TeamsConfig = field(default_factory=TeamsConfig)
    busybar: BusyBarConfig = field(default_factory=BusyBarConfig)
    behavior: BehaviorConfig = field(default_factory=BehaviorConfig)
    statuses: dict[str, StatusStyle] = field(default_factory=default_statuses)

    def style_for(self, status: TeamsStatus | str) -> StatusStyle:
        key = status.value if isinstance(status, TeamsStatus) else status
        return self.statuses.get(key, self.statuses[TeamsStatus.UNKNOWN.value])


def _mapping(value: Any, path: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ConfigurationError(f"{path} must be a JSON object")
    return value


def _number(value: Any, path: str, *, minimum: float, maximum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigurationError(f"{path} must be a number")
    number = float(value)
    if not minimum <= number <= maximum:
        raise ConfigurationError(f"{path} must be between {minimum:g} and {maximum:g}")
    return number


def _style(key: str, raw: Mapping[str, Any], fallback: StatusStyle) -> StatusStyle:
    label = raw.get("label", fallback.label)
    background = raw.get("background_color", fallback.background_color)
    text = raw.get("text_color", fallback.text_color)
    if not isinstance(label, str) or not label.strip() or len(label) > 32:
        raise ConfigurationError(f"statuses.{key}.label must contain 1-32 characters")
    if any(ord(char) < 32 for char in label):
        raise ConfigurationError(f"statuses.{key}.label contains control characters")
    for field_name, color in (("background_color", background), ("text_color", text)):
        if not isinstance(color, str) or not _COLOR_RE.fullmatch(color):
            raise ConfigurationError(
                f"statuses.{key}.{field_name} must be #RRGGBB or #RRGGBBAA"
            )
    return StatusStyle(label.strip().upper(), background.upper(), text.upper())


def parse_config(raw: Mapping[str, Any]) -> AppConfig:
    microsoft_value = raw.get("microsoft")
    microsoft_raw: Mapping[str, Any] | None = None
    microsoft: MicrosoftConfig | None = None
    if microsoft_value is not None:
        microsoft_raw = _mapping(microsoft_value, "microsoft")
        client_id = microsoft_raw.get("client_id")
        tenant_id = microsoft_raw.get("tenant_id", "organizations")
        if not isinstance(client_id, str) or not _GUID_RE.fullmatch(client_id):
            raise ConfigurationError("microsoft.client_id must be an application GUID")
        if not isinstance(tenant_id, str) or not _TENANT_RE.fullmatch(tenant_id):
            raise ConfigurationError(
                "microsoft.tenant_id must be a tenant GUID, domain, or organizations"
            )
        graph_timeout = _number(
            microsoft_raw.get("request_timeout_seconds", 10),
            "microsoft.request_timeout_seconds",
            minimum=1,
            maximum=120,
        )
        microsoft = MicrosoftConfig(client_id, tenant_id, graph_timeout)

    teams_value = raw.get("teams")
    teams_raw = _mapping(teams_value, "teams") if teams_value is not None else {}
    # Configurations written by v0.1.0 had only a microsoft block. Preserve their
    # behavior until the setup command explicitly changes the source.
    source_default = "graph" if teams_value is None and microsoft is not None else "local_logs"
    source = teams_raw.get("source", source_default)
    if not isinstance(source, str) or source not in {"local_logs", "graph"}:
        raise ConfigurationError("teams.source must be local_logs or graph")
    if source == "graph" and microsoft is None:
        raise ConfigurationError("microsoft configuration is required when teams.source is graph")

    legacy_poll = microsoft_raw.get("poll_interval_seconds") if microsoft_raw else None
    poll_default = legacy_poll if legacy_poll is not None else (15 if source == "graph" else 2)
    poll = _number(
        teams_raw.get("poll_interval_seconds", poll_default),
        "teams.poll_interval_seconds",
        minimum=1,
        maximum=300,
    )
    log_directory = teams_raw.get("log_directory", "")
    if not isinstance(log_directory, str) or any(ord(char) < 32 for char in log_directory):
        raise ConfigurationError("teams.log_directory must be a path string or empty")
    stale_after = _number(
        teams_raw.get("stale_after_seconds", 900),
        "teams.stale_after_seconds",
        minimum=60,
        maximum=86400,
    )
    teams = TeamsConfig(
        source=source,
        poll_interval_seconds=poll,
        log_directory=log_directory.strip(),
        stale_after_seconds=stale_after,
    )

    busybar_raw = _mapping(raw.get("busybar", {}), "busybar")
    address = busybar_raw.get("address", "10.0.4.20")
    access_key = busybar_raw.get("access_key", "")
    app_name = busybar_raw.get("application_name", "teams-presence")
    compatibility = busybar_raw.get("compatibility_mode", "warn")
    displays_raw = busybar_raw.get("displays", ["front"])
    if not isinstance(address, str) or not address.strip() or any(c.isspace() for c in address):
        raise ConfigurationError("busybar.address must be a hostname or IP address without spaces")
    if not isinstance(access_key, str):
        raise ConfigurationError("busybar.access_key must be a string")
    if access_key and (not access_key.isdigit() or not 4 <= len(access_key) <= 10):
        raise ConfigurationError("busybar.access_key must be a 4-10 digit PIN or empty for USB")
    if not isinstance(app_name, str) or not _APP_NAME_RE.fullmatch(app_name):
        raise ConfigurationError(
            "busybar.application_name must contain 1-64 letters, numbers, dots, "
            "dashes, or underscores"
        )
    if compatibility not in {"warn", "strict", "none"}:
        raise ConfigurationError("busybar.compatibility_mode must be warn, strict, or none")
    if not isinstance(displays_raw, list) or not displays_raw:
        raise ConfigurationError("busybar.displays must be a non-empty array")
    if any(item not in {"front", "back"} for item in displays_raw):
        raise ConfigurationError("busybar.displays may only contain front and back")
    displays = tuple(dict.fromkeys(displays_raw))
    priority_raw = busybar_raw.get("priority", 80)
    if (
        isinstance(priority_raw, bool)
        or not isinstance(priority_raw, int)
        or not 1 <= priority_raw <= 100
    ):
        raise ConfigurationError("busybar.priority must be an integer between 1 and 100")
    device_timeout = _number(
        busybar_raw.get("request_timeout_seconds", 5),
        "busybar.request_timeout_seconds",
        minimum=1,
        maximum=120,
    )
    clear_on_exit = busybar_raw.get("clear_on_exit", False)
    if not isinstance(clear_on_exit, bool):
        raise ConfigurationError("busybar.clear_on_exit must be true or false")
    busybar = BusyBarConfig(
        address=address.strip(),
        access_key=access_key,
        application_name=app_name,
        compatibility_mode=compatibility,
        displays=displays,
        priority=priority_raw,
        request_timeout_seconds=device_timeout,
        clear_on_exit=clear_on_exit,
    )

    behavior_raw = _mapping(raw.get("behavior", {}), "behavior")
    heartbeat = _number(
        behavior_raw.get("render_heartbeat_seconds", 600),
        "behavior.render_heartbeat_seconds",
        minimum=60,
        maximum=86400,
    )
    max_backoff = _number(
        behavior_raw.get("max_backoff_seconds", 300),
        "behavior.max_backoff_seconds",
        minimum=teams.poll_interval_seconds,
        maximum=1800,
    )
    watchdog = _number(
        behavior_raw.get("display_watchdog_seconds", 15),
        "behavior.display_watchdog_seconds",
        minimum=5,
        maximum=300,
    )
    behavior = BehaviorConfig(heartbeat, max_backoff, watchdog)

    statuses = default_statuses()
    statuses_raw = _mapping(raw.get("statuses", {}), "statuses")
    for key, value in statuses_raw.items():
        if key not in statuses:
            raise ConfigurationError(f"statuses contains unsupported key: {key}")
        statuses[key] = _style(key, _mapping(value, f"statuses.{key}"), statuses[key])
    return AppConfig(
        microsoft=microsoft,
        teams=teams,
        busybar=busybar,
        behavior=behavior,
        statuses=statuses,
    )


def load_config(path: Path | None = None) -> AppConfig:
    target = path or default_config_path()
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConfigurationError(
            f"Configuration not found at {target}. Run 'busybar-teams setup'."
        ) from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigurationError(f"Could not read configuration at {target}: {exc}") from exc
    return parse_config(_mapping(raw, "configuration"))


def config_as_dict(config: AppConfig, *, redact: bool = False) -> dict[str, Any]:
    data = asdict(config)
    if config.microsoft is None:
        data.pop("microsoft", None)
    data["busybar"]["displays"] = list(config.busybar.displays)
    if redact and data["busybar"]["access_key"]:
        data["busybar"]["access_key"] = "********"
    return data


def save_config(config: AppConfig, path: Path | None = None) -> Path:
    target = path or default_config_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(config_as_dict(config), indent=2) + "\n"
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=target.parent, delete=False, newline="\n"
        ) as handle:
            handle.write(payload)
            temp_path = Path(handle.name)
        os.replace(temp_path, target)
    except OSError as exc:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
        raise ConfigurationError(f"Could not save configuration at {target}: {exc}") from exc
    return target
