"""Number entity — Set custom speed RPM — for the Jandy iQPUMP01 integration."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import measurement
from .const import (
    ALLDATA_CUSTOM_RPM,
    CONF_DEVICE_NAME,
    CONF_SERIAL,
    DOMAIN,
    PUMP_RPM_MAX,
    PUMP_RPM_MIN,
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
            IQPumpSpeedNumber(
                coordinator=data["coordinator"],
                client=data["client"],
                serial=data["serial"],
                device_name=entry.data[CONF_DEVICE_NAME],
            )
        ]
    )


class IQPumpSpeedNumber(IQPumpBaseEntity, NumberEntity):
    """Set the pump custom speed RPM.

    The pump must already be in custom mode. Changing this setting does
    not change the operating mode or any timers.
    """

    _attr_name = "Custom Speed RPM"
    _attr_icon = "mdi:gauge"
    _attr_mode = NumberMode.SLIDER
    _attr_native_min_value = float(PUMP_RPM_MIN)
    _attr_native_max_value = float(PUMP_RPM_MAX)
    _attr_native_step = 50.0
    _attr_native_unit_of_measurement = "RPM"

    def __init__(self, coordinator, client, serial, device_name) -> None:
        super().__init__(coordinator, client, serial, device_name)
        self._attr_unique_id = f"{serial}_custom_rpm"

    @property
    def native_value(self) -> float | None:
        value = measurement(self._pump.get(ALLDATA_CUSTOM_RPM))
        if value is None or not PUMP_RPM_MIN <= value <= PUMP_RPM_MAX:
            return None
        return value

    async def async_set_native_value(self, value: float) -> None:
        rpm = measurement(value)
        if rpm is None or not PUMP_RPM_MIN <= rpm <= PUMP_RPM_MAX or rpm % 50:
            raise HomeAssistantError("Invalid custom speed or step")
        await self._async_command(self._client.set_custom_rpm(self._serial, int(rpm)))
