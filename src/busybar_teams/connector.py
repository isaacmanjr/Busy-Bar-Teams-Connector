from __future__ import annotations

import asyncio
import inspect
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Protocol

from .auth import AuthenticationError, SignInRequired
from .config import AppConfig, StatusStyle
from .device import BusyBarConnectionError
from .graph import GraphApiError
from .local_presence import LocalTeamsPresenceError
from .models import Presence, TeamsStatus

logger = logging.getLogger(__name__)


class PresenceReader(Protocol):
    async def get_presence(self) -> Presence: ...

    async def aclose(self) -> None: ...


class PresenceDisplay(Protocol):
    async def render(self, style: StatusStyle) -> None: ...

    async def battery_level(self) -> int | None: ...

    async def release(self) -> None: ...

    async def aclose(self, *, clear: bool = False) -> None: ...


class RuntimePhase(StrEnum):
    STARTING = "starting"
    SYNCED = "synced"
    PAUSED = "paused"
    AUTH_REQUIRED = "auth_required"
    SOURCE_ERROR = "source_error"
    GRAPH_ERROR = "graph_error"
    DEVICE_ERROR = "device_error"
    STOPPED = "stopped"


@dataclass(frozen=True, slots=True)
class RuntimeState:
    phase: RuntimePhase
    teams_status: TeamsStatus | None = None
    availability: str | None = None
    activity: str | None = None
    detail: str = ""
    battery_level: int | None = None
    updated_monotonic: float = 0.0

    @property
    def summary(self) -> str:
        if self.phase == RuntimePhase.PAUSED:
            return "Syncing paused — could not clear Teams" if self.detail else "Syncing paused"
        if self.phase == RuntimePhase.SYNCED and self.teams_status:
            return f"Synced: {self.teams_status.value.replace('_', ' ').title()}"
        labels = {
            RuntimePhase.STARTING: "Starting",
            RuntimePhase.AUTH_REQUIRED: "Microsoft sign-in required",
            RuntimePhase.SOURCE_ERROR: "Teams status unavailable",
            RuntimePhase.GRAPH_ERROR: "Microsoft Graph unavailable",
            RuntimePhase.DEVICE_ERROR: "BUSY Bar unavailable",
            RuntimePhase.STOPPED: "Stopped",
        }
        return labels.get(self.phase, self.phase.value)


StateCallback = Callable[[RuntimeState], None]

_BATTERY_POLL_SECONDS = 60.0


class PresenceConnector:
    def __init__(
        self,
        config: AppConfig,
        source: PresenceReader,
        display: PresenceDisplay,
        *,
        on_state: StateCallback | None = None,
        pause_requested: Callable[[], bool] = lambda: False,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.config = config
        self.source = source
        self.display = display
        self.on_state = on_state
        self._pause_requested = pause_requested
        self.clock = clock
        self.state = RuntimeState(RuntimePhase.STARTING, updated_monotonic=clock())
        self._last_rendered: TeamsStatus | str | None = None
        self._last_rendered_at: float | None = None
        self._render_invalidated = True
        self._display_target: TeamsStatus | str | None = None
        self._last_presence: Presence | None = None
        self._source_failures = 0
        self._device_failures = 0
        self._battery_level: int | None = None
        self._last_battery_poll_at: float | None = None

    def _publish(self, state: RuntimeState) -> RuntimeState:
        # Discard a late poll result instead of showing a stale tray update during pause.
        if self._pause_requested() and state.phase not in {
            RuntimePhase.PAUSED, RuntimePhase.STOPPED
        }:
            return self.state
        if state.battery_level is None and self._battery_level is not None:
            state = replace(state, battery_level=self._battery_level)
        self.state = state
        if self.on_state:
            try:
                self.on_state(state)
            except Exception:
                logger.exception("Runtime state callback failed")
        return state

    async def _refresh_battery(self) -> None:
        now = self.clock()
        if (
            self._last_battery_poll_at is not None
            and now - self._last_battery_poll_at < _BATTERY_POLL_SECONDS
        ):
            return
        self._last_battery_poll_at = now
        read_battery = getattr(self.display, "battery_level", None)
        if read_battery is None:
            return
        try:
            level = await read_battery()
        except Exception:
            logger.debug("Could not refresh BUSY Bar battery level", exc_info=True)
            return
        if level is not None:
            self._battery_level = max(0, min(100, int(level)))

    def _backoff(self, failures: int) -> float:
        base = self.config.teams.poll_interval_seconds
        exponent = min(16, max(0, failures - 1))
        return min(self.config.behavior.max_backoff_seconds, base * (2 ** exponent))

    def _refresh_due(self) -> bool:
        interval = min(
            self.config.behavior.render_heartbeat_seconds,
            self.config.behavior.display_watchdog_seconds,
        )
        return (
            self._render_invalidated
            or self._last_rendered_at is None
            or self.clock() - self._last_rendered_at >= interval
        )

    async def _render_fallback(
        self, key: str, *, replace_existing: bool = False, force_render: bool = False
    ) -> None:
        if self._pause_requested():
            return
        # Graph outages retain the last known presence. Local-log outages must
        # replace it with TEAMS UNKNOWN. Both paths still need periodic redraws.
        target = key
        if self._last_rendered is not None and not replace_existing:
            target = self._last_rendered
        if target == self._last_rendered and not force_render and not self._refresh_due():
            return
        self._display_target = target
        try:
            await self.display.render(self.config.style_for(target))
            self._last_rendered = target
            self._last_rendered_at = self.clock()
            self._render_invalidated = False
        except BusyBarConnectionError:
            self._render_invalidated = True
            logger.warning("Could not render fallback status on BUSY Bar", exc_info=True)

    async def poll_once(self, *, force_render: bool = False) -> float:
        if self._pause_requested():
            return 0
        await self._refresh_battery()
        if self._pause_requested():
            return 0
        try:
            presence = await self.source.get_presence()
        except LocalTeamsPresenceError as exc:
            self._source_failures += 1
            self._last_presence = None
            await self._render_fallback(
                "source_error", replace_existing=True, force_render=force_render
            )
            self._publish(
                RuntimeState(
                    RuntimePhase.SOURCE_ERROR,
                    teams_status=TeamsStatus.UNKNOWN,
                    detail=str(exc),
                    updated_monotonic=self.clock(),
                )
            )
            return min(10.0, self._backoff(self._source_failures))
        except SignInRequired as exc:
            self._source_failures += 1
            await self._render_fallback("auth_required", force_render=force_render)
            self._publish(
                RuntimeState(
                    RuntimePhase.AUTH_REQUIRED,
                    teams_status=self._last_presence.to_status() if self._last_presence else None,
                    detail=str(exc),
                    updated_monotonic=self.clock(),
                )
            )
            return max(60.0, self._backoff(self._source_failures))
        except AuthenticationError as exc:
            self._source_failures += 1
            await self._render_fallback("auth_required", force_render=force_render)
            self._publish(
                RuntimeState(
                    RuntimePhase.AUTH_REQUIRED,
                    teams_status=self._last_presence.to_status() if self._last_presence else None,
                    detail=str(exc),
                    updated_monotonic=self.clock(),
                )
            )
            return max(60.0, self._backoff(self._source_failures))
        except GraphApiError as exc:
            self._source_failures += 1
            await self._render_fallback("error", force_render=force_render)
            self._publish(
                RuntimeState(
                    RuntimePhase.GRAPH_ERROR,
                    teams_status=self._last_presence.to_status() if self._last_presence else None,
                    availability=self._last_presence.availability if self._last_presence else None,
                    activity=self._last_presence.activity if self._last_presence else None,
                    detail=str(exc),
                    updated_monotonic=self.clock(),
                )
            )
            delay = self._backoff(self._source_failures)
            if exc.retry_after_seconds is not None:
                delay = max(delay, exc.retry_after_seconds)
            return min(delay, self.config.behavior.max_backoff_seconds)
        except Exception as exc:
            self._source_failures += 1
            logger.exception("Unexpected Teams presence failure")
            is_graph = self.config.teams.source == "graph"
            if is_graph:
                await self._render_fallback("error", force_render=force_render)
            else:
                self._last_presence = None
                await self._render_fallback(
                    "source_error", replace_existing=True, force_render=force_render
                )
            self._publish(
                RuntimeState(
                    RuntimePhase.GRAPH_ERROR if is_graph else RuntimePhase.SOURCE_ERROR,
                    teams_status=(
                        self._last_presence.to_status()
                        if self._last_presence
                        else TeamsStatus.UNKNOWN
                    ),
                    detail=f"Unexpected presence error: {type(exc).__name__}",
                    updated_monotonic=self.clock(),
                )
            )
            return (
                self._backoff(self._source_failures)
                if is_graph
                else min(10.0, self._backoff(self._source_failures))
            )

        if self._pause_requested():
            return 0
        self._source_failures = 0
        self._last_presence = presence
        status = presence.to_status()
        now = self.clock()
        should_render = force_render or status != self._last_rendered or self._refresh_due()
        if should_render:
            self._display_target = status
            try:
                await self.display.render(self.config.style_for(status))
            except BusyBarConnectionError as exc:
                self._device_failures += 1
                self._render_invalidated = True
                logger.warning("Display update failed; reconnecting on next attempt: %s", exc)
                self._publish(
                    RuntimeState(
                        RuntimePhase.DEVICE_ERROR,
                        teams_status=status,
                        availability=presence.availability,
                        activity=presence.activity,
                        detail=str(exc),
                        updated_monotonic=now,
                    )
                )
                return min(
                    self._backoff(self._device_failures),
                    self.config.behavior.display_watchdog_seconds,
                )
            self._last_rendered = status
            self._last_rendered_at = self.clock()
            self._render_invalidated = False
        self._device_failures = 0
        self._publish(
            RuntimeState(
                RuntimePhase.SYNCED,
                teams_status=status,
                availability=presence.availability,
                activity=presence.activity,
                detail=(
                    f"Teams local logs reported {presence.availability} / {presence.activity}"
                    if self.config.teams.source == "local_logs"
                    else f"Microsoft Graph reported {presence.availability} / {presence.activity}"
                ),
                updated_monotonic=now,
            )
        )
        return self.config.teams.poll_interval_seconds

    async def _wait_with_display_watchdog(
        self, stop_event: asyncio.Event, wake_event: asyncio.Event | None, delay: float
    ) -> bool:
        # Keep display recovery running while respecting source backoff and
        # Graph Retry-After. A redraw must never trigger an extra source request.
        deadline = self.clock() + delay
        while not stop_event.is_set() and not self._pause_requested():
            remaining = deadline - self.clock()
            if remaining <= 0:
                return False
            woke = await _wait_for_stop_or_wake(
                stop_event, wake_event,
                min(remaining, self.config.behavior.display_watchdog_seconds),
            )
            if stop_event.is_set() or woke:
                return woke
            if self.clock() < deadline and self._display_target is not None:
                await self._render_fallback(self._display_target, replace_existing=True)
        return False

    async def _pause(self) -> None:
        # Run on the same worker as draws. A draw already in flight must finish
        # before we clear so it cannot put Teams back on the bar.
        self._last_rendered = None
        self._last_rendered_at = None
        self._render_invalidated = True
        self._display_target = None
        self._last_presence = None
        self._last_battery_poll_at = None
        self._source_failures = self._device_failures = 0
        detail = ""
        try:
            await self.display.release()
            logger.info("Syncing paused and Teams display released")
        except BusyBarConnectionError as exc:
            detail = f"Syncing paused. {exc}. The last Teams status may still be visible."
            logger.warning("%s", detail)
        self._publish(
            RuntimeState(RuntimePhase.PAUSED, detail=detail, updated_monotonic=self.clock())
        )

    async def run(self, stop_event: asyncio.Event, wake_event: asyncio.Event | None = None) -> None:
        """Signal wake_event after changing the pause request or to force a refresh."""
        force_render = True
        try:
            while not stop_event.is_set():
                if self._pause_requested():
                    await self._pause()
                    # Ignore refresh and login wakeups until explicitly resumed.
                    while self._pause_requested() and not stop_event.is_set():
                        if wake_event is not None:
                            wake_event.clear()
                        await _wait_for_stop_or_wake(stop_event, wake_event, None)
                    if stop_event.is_set():
                        break
                    logger.info("Syncing resumed, reading current Teams presence")
                    force_render = True
                if wake_event is not None:
                    wake_event.clear()
                delay = await self.poll_once(force_render=force_render)
                force_render = await self._wait_with_display_watchdog(stop_event, wake_event, delay)
        finally:
            await self.close()
            self._publish(
                RuntimeState(
                    RuntimePhase.STOPPED,
                    teams_status=self._last_presence.to_status() if self._last_presence else None,
                    updated_monotonic=self.clock(),
                )
            )

    async def close(self) -> None:
        clear = self.state.phase != RuntimePhase.PAUSED and (
            self.config.busybar.clear_on_exit or self._pause_requested()
        )
        await self.display.aclose(clear=clear)
        close = getattr(self.source, "aclose", None)
        if close is not None:
            result = close()
            if inspect.isawaitable(result):
                await result


async def _wait_for_stop_or_wake(
    stop_event: asyncio.Event,
    wake_event: asyncio.Event | None,
    timeout: float | None,
) -> bool:
    stop_task = asyncio.create_task(stop_event.wait())
    tasks = {stop_task}
    wake_task: asyncio.Task[bool] | None = None
    if wake_event is not None:
        wake_task = asyncio.create_task(wake_event.wait())
        tasks.add(wake_task)
    done, pending = await asyncio.wait(tasks, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
    for task in pending:
        task.cancel()
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)
    return wake_task in done if wake_task is not None else False
