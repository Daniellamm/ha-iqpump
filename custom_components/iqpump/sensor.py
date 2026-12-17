"""Sensor entities for the Jandy iQPUMP01 integration."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfPower, UnitOfTemperature, REVOLUTIONS_PER_MINUTE
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import measurement
from .const import (
    ALLDATA_MOTOR_RPM,
    ALLDATA_MOTOR_TEMP,
    ALLDATA_MOTOR_WATTS,
    ALLDATA_OPMODE,
    ALLDATA_RPM_TARGET,
    CONF_DEVICE_NAME,
    CONF_SERIAL,
    DOMAIN,
)
from .entity_base import IQPumpBaseEntity


@dataclass(frozen=True)
class IQPumpSensorDescription(SensorEntityDescription):
    """Describes an iQPUMP sensor, including the alldata field key."""

    alldata_key: str = ""


SENSORS: tuple[IQPumpSensorDescription, ...] = (
    IQPumpSensorDescription(
        key="rpm",
        alldata_key=ALLDATA_MOTOR_RPM,
        name="Pump RPM",
        native_unit_of_measurement=REVOLUTIONS_PER_MINUTE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:rotate-right",
    ),
    IQPumpSensorDescription(
        key="watts",
        alldata_key=ALLDATA_MOTOR_WATTS,
        name="Power Draw",
        device_class=SensorDeviceClass.POWER,
        native_unit_of_measurement=UnitOfPower.WATT,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:lightning-bolt",
    ),
    IQPumpSensorDescription(
        key="temperature",
        alldata_key=ALLDATA_MOTOR_TEMP,
        name="Motor Temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:thermometer",
    ),
    IQPumpSensorDescription(
        key="rpm_target",
        alldata_key=ALLDATA_RPM_TARGET,
        name="Target RPM",
        native_unit_of_measurement=REVOLUTIONS_PER_MINUTE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:speedometer",
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    data = hass.data[DOMAIN][entry.entry_id]
    args = (data["coordinator"], data["client"], data["serial"], entry.data[CONF_DEVICE_NAME])
    async_add_entities(
        [
            *(IQPumpSensor(*args, description=desc) for desc in SENSORS),
            OperatingMode(*args),
            PumpSchedule(*args),
            NextScheduledStart(*args),
        ]
    )


class IQPumpSensor(IQPumpBaseEntity, SensorEntity):
    """A read-only sensor reading a single field from the pump alldata response."""

    entity_description: IQPumpSensorDescription

    def __init__(self, coordinator, client, serial, device_name, description: IQPumpSensorDescription) -> None:
        super().__init__(coordinator, client, serial, device_name)
        self.entity_description = description
        self._attr_unique_id = f"{serial}_{description.key}"
        self._attr_name = description.name

    @property
    def native_value(self) -> float | None:
        return measurement(self._pump.get(self.entity_description.alldata_key))


_MODES = {
    "0": "Schedule", "1": "Custom", "2": "Stop", "3": "Quick clean",
    "4": "Timed run", "5": "Timeout", "7": "Service",
}


class OperatingMode(IQPumpBaseEntity, SensorEntity):
    """Report the controller's mode separately from motor activity."""

    _attr_name = "Operating Mode"
    _attr_icon = "mdi:state-machine"

    def __init__(self, coordinator, client, serial, device_name) -> None:
        super().__init__(coordinator, client, serial, device_name)
        self._attr_unique_id = f"{serial}_operating_mode"

    @property
    def native_value(self) -> str | None:
        raw = self._pump.get(ALLDATA_OPMODE)
        return _MODES.get(str(raw)) if type(raw) in (str, int) else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        # The controller's span numbering is not necessarily the UI slot number.
        raw = self._pump.get("currentspan")
        span = str(raw) if type(raw) in (str, int) else None
        if span not in {str(i) for i in range(-1, 11)}:
            return {}
        return {"reported_span": int(span), "span_active": span != "-1"}


class PumpSchedule(IQPumpBaseEntity, SensorEntity):
    """Enabled program count and the validated, ordered program list."""

    _attr_name = "Pump Schedule"
    _attr_icon = "mdi:calendar-clock"

    def __init__(self, coordinator, client, serial, device_name) -> None:
        super().__init__(coordinator, client, serial, device_name)
        self._attr_unique_id = f"{serial}_schedule"

    @property
    def native_value(self) -> int | None:
        programs = self._client.schedule.get("programs") if self._pump else None
        return sum(p["enabled"] for p in programs) if programs is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        if not self._pump:
            return {}
        return {k: v for k, v in self._client.schedule.items() if k != "next_start"}


class NextScheduledStart(IQPumpBaseEntity, SensorEntity):
    """Next program boundary in pump time, even during a manual override."""

    _attr_name = "Next Scheduled Start"
    _attr_icon = "mdi:calendar-start"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, coordinator, client, serial, device_name) -> None:
        super().__init__(coordinator, client, serial, device_name)
        self._attr_unique_id = f"{serial}_next_scheduled_start"

    @property
    def native_value(self) -> datetime | None:
        return self._client.schedule.get("next_start") if self._pump else None
