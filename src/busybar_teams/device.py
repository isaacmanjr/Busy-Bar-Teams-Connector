from __future__ import annotations

import logging
from typing import Any

from .config import BusyBarConfig, StatusStyle

logger = logging.getLogger(__name__)

_DISPLAY_LAYOUTS = {
    "front": {"width": 72, "height": 16, "center_x": 36, "center_y": 8, "font": "small"},
    "back": {"width": 160, "height": 80, "center_x": 80, "center_y": 40, "font": "large"},
}


class BusyBarConnectionError(RuntimeError):
    """BUSY Bar connection or rendering failed."""


def build_display_spec(style: StatusStyle, config: BusyBarConfig) -> dict[str, Any]:
    elements: list[dict[str, Any]] = []
    for display_name in config.displays:
        layout = _DISPLAY_LAYOUTS[display_name]
        background = style.background_color if display_name == "front" else "#000000"
        text_color = style.text_color if display_name == "front" else "#FFFFFF"
        elements.append(
            {
                "id": f"teams-background-{display_name}",
                "type": "rectangle",
                "x": 0,
                "y": 0,
                "width": layout["width"],
                "height": layout["height"],
                "display": display_name,
                "fill": "solid",
                "fill_colors": [background],
                "border_width": 0,
            }
        )
        elements.append(
            {
                "id": f"teams-status-{display_name}",
                "type": "text",
                "x": layout["center_x"],
                "y": layout["center_y"],
                "align": "center",
                "text": style.label,
                "font": layout["font"],
                "color": text_color,
                "display": display_name,
            }
        )
        # Version 0.2.1 briefly created this second persistent text element.
        # Replace it with empty content so upgraded devices do not retain an old
        # status label. This avoids a full display clear and its visible flash.
        elements.append(
            {
                "id": f"teams-status-{display_name}-bold-1",
                "type": "text",
                "x": 0,
                "y": 0,
                "align": "center",
                "text": "",
                "font": layout["font"],
                "color": background,
                "display": display_name,
            }
        )
    return {
        "application_name": config.application_name,
        "priority": config.priority,
        "led_notification_color": style.background_color,
        "elements": elements,
    }


class BusyBarDisplay:
    """Thin, reconnecting adapter around the official asynchronous busylib client."""

    def __init__(self, config: BusyBarConfig) -> None:
        self.config = config
        self._client: Any | None = None
        self._version: Any | None = None

    async def _connect(self) -> Any:
        if self._client is not None:
            return self._client
        try:
            from busylib import AsyncBusyBar
        except ImportError as exc:  # pragma: no cover - packaged installation
            raise BusyBarConnectionError(
                "busylib is not installed. Re-run setup_windows.ps1."
            ) from exc
        client = AsyncBusyBar(
            self.config.address,
            token=self.config.access_key or None,
            timeout=self.config.request_timeout_seconds,
            max_retries=2,
            compatibility_mode=self.config.compatibility_mode,
        )
        try:
            self._version = await client.version()
        except Exception as exc:
            await client.aclose()
            raise BusyBarConnectionError(
                f"Could not connect to the BUSY Bar at {self.config.address}"
            ) from exc
        self._client = client
        logger.info("Connected to BUSY Bar at %s", self.config.address)
        return client

    async def probe(self) -> Any:
        await self._connect()
        return self._version

    async def battery_level(self) -> int | None:
        """Return the BUSY Bar battery charge percentage when reported by firmware."""
        try:
            client = await self._connect()
            power = await client.status_power()
            return power.battery_charge
        except BusyBarConnectionError:
            raise
        except Exception as exc:
            await self._discard_client()
            raise BusyBarConnectionError("Could not read BUSY Bar battery status") from exc

    async def render(self, style: StatusStyle) -> None:
        spec = build_display_spec(style, self.config)
        try:
            from busylib import types
        except ImportError as exc:  # pragma: no cover - packaged installation
            raise BusyBarConnectionError(
                "busylib is not installed. Re-run setup_windows.ps1."
            ) from exc
        try:
            client = await self._connect()
            payload = types.DisplayElements.model_validate(spec)
            await client.display_draw(payload, sanitize_text=True)
        except BusyBarConnectionError:
            raise
        except Exception as exc:
            await self._discard_client()
            raise BusyBarConnectionError("BUSY Bar display update failed") from exc

    async def clear(self) -> None:
        if self._client is None:
            return
        try:
            await self._client.display_clear(application_name=self.config.application_name)
        except Exception as exc:
            raise BusyBarConnectionError(
                "Could not clear the connector's BUSY Bar display"
            ) from exc

    async def _discard_client(self) -> None:
        client, self._client = self._client, None
        self._version = None
        if client is not None:
            try:
                await client.aclose()
            except Exception:
                logger.debug("BUSY Bar client close failed", exc_info=True)

    async def aclose(self, *, clear: bool = False) -> None:
        if clear:
            try:
                await self.clear()
            except BusyBarConnectionError:
                logger.warning("Could not clear BUSY Bar content during shutdown", exc_info=True)
        await self._discard_client()
