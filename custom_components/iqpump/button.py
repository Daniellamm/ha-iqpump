"""Explicit handoff to the pump's existing weekly schedule."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import CONF_DEVICE_NAME, DOMAIN
from .entity_base import IQPumpBaseEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    data = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [
            IQPumpReturnToScheduleButton(
                coordinator=data["coordinator"],
                client=data["client"],
                serial=data["serial"],
                device_name=entry.data[CONF_DEVICE_NAME],
            )
        ]
    )


class IQPumpReturnToScheduleButton(IQPumpBaseEntity, ButtonEntity):
    """Let the controller decide whether the pump should run or stop now."""

    _attr_icon = "mdi:calendar-sync"
    _attr_name = "Return to Schedule"

    def __init__(self, coordinator, client, serial, device_name) -> None:
        super().__init__(coordinator, client, serial, device_name)
        self._attr_unique_id = f"{serial}_return_to_schedule"

    async def async_press(self) -> None:
        await self._async_command(self._client.return_to_schedule(self._serial))
