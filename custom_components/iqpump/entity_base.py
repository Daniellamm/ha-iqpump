"""Shared base entity for all iQPUMP01 entities."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
    UpdateFailed,
)

from .api import IQPumpApiClient, IQPumpApiError, IQPumpAuthError
from .const import DOMAIN


class IQPumpBaseEntity(CoordinatorEntity):
    """Base entity for all iQPUMP01 entities.

    Reads pump state from the shared DataUpdateCoordinator and exposes a
    common DeviceInfo so all entities appear under the same HA device.
    """

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: DataUpdateCoordinator,
        client: IQPumpApiClient,
        serial: str,
        device_name: str,
    ) -> None:
        super().__init__(coordinator)
        self._client = client
        self._serial = serial
        self._device_name = device_name
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, serial)},
            name=device_name,
            manufacturer="Jandy / Zodiac",
            model="iQPUMP01 (i2d)",
        )

    @property
    def _pump(self) -> dict:
        """Return the flattened alldata dict from the latest coordinator data."""
        if not self.coordinator.last_update_success:
            return {}
        return self.coordinator.data or {}

    async def _async_command(self, command: Awaitable[dict]) -> None:
        """Publish verified readback only. A failed command has an unknown outcome."""
        try:
            snapshot = await command
        except asyncio.CancelledError:
            self.coordinator.async_set_update_error(UpdateFailed("Pump change interrupted"))
            raise
        except (IQPumpApiError, IQPumpAuthError) as err:
            message = "Pump change unconfirmed. Check the pump state before retrying."
            self.coordinator.async_set_update_error(UpdateFailed(message))
            # Only the read path may recover automatically. A persistent 401
            # on a scheduled poll enters Home Assistant's reauthentication flow.
            raise HomeAssistantError(message) from err
        self.coordinator.async_set_updated_data(snapshot)
