"""Switch entity — Pump on/off — for the Jandy iQPUMP01 integration."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchDeviceClass, SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    ALLDATA_RUNSTATE,
    CONF_DEVICE_NAME,
    CONF_SERIAL,
    DOMAIN,
    OPMODE_CUSTOM,
    OPMODE_STOP,
)
from .entity_base import IQPumpBaseEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    data = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [
            IQPumpSwitch(
                coordinator=data["coordinator"],
                client=data["client"],
                serial=data["serial"],
                device_name=entry.data[CONF_DEVICE_NAME],
            )
        ]
    )


class IQPumpSwitch(IQPumpBaseEntity, SwitchEntity):
    """Controls pump power (on / off).

    On requests custom-speed mode. Off requests stop mode.
    Both require a matching controller echo and a confirmed state.
    """

    _attr_device_class = SwitchDeviceClass.SWITCH
    _attr_icon = "mdi:pump"
    _attr_name = "Pump Power"

    def __init__(self, coordinator, client, serial, device_name) -> None:
        super().__init__(coordinator, client, serial, device_name)
        self._attr_unique_id = f"{serial}_pump_power"

    @property
    def is_on(self) -> bool | None:
        runstate = self._pump.get(ALLDATA_RUNSTATE)
        if runstate == "on":
            return True
        if runstate == "off":
            return False
        return None

    async def async_toggle(self, **kwargs: Any) -> None:
        if self.is_on is None:
            raise HomeAssistantError("Cannot toggle a pump with unknown state")
        if self.is_on:
            await self.async_turn_off(**kwargs)
        else:
            await self.async_turn_on(**kwargs)

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._async_command(self._client.set_opmode(self._serial, OPMODE_CUSTOM))

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._async_command(self._client.set_opmode(self._serial, OPMODE_STOP))
