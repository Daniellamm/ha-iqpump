"""Jandy iQPUMP01 Home Assistant integration."""

from __future__ import annotations

import logging
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import IQPumpApiClient, IQPumpApiError, IQPumpAuthError, account_id
from .editor_ws import register_editor
from .const import (
    CONF_AUTH_TOKEN,
    CONF_EMAIL,
    CONF_ID_TOKEN,
    CONF_PASSWORD,
    CONF_REFRESH_TOKEN,
    CONF_SERIAL,
    CONF_USER_ID,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.SWITCH, Platform.SENSOR, Platform.NUMBER, Platform.BUTTON]


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Register the dashboard editor once, independently of pump polling."""
    await register_editor(hass)
    return True


def pinned_user(entry: ConfigEntry) -> str | None:
    """Check the original unique ID and any existing account pins."""
    serial = entry.data.get(CONF_SERIAL)
    if not isinstance(serial, str) or not serial.strip() or entry.unique_id != serial:
        raise IQPumpAuthError("Invalid pump identity")
    pins = {
        account_id(value)
        for value in (entry.data.get(CONF_USER_ID), entry.options.get(CONF_USER_ID))
        if value is not None and value != ""
    }
    if len(pins) > 1:
        raise IQPumpAuthError("Conflicting saved account identifiers")
    return next(iter(pins), None)


def clean_options(entry: ConfigEntry) -> dict:
    """Keep unrelated options. Session tokens now live only in memory."""
    session_keys = {CONF_ID_TOKEN, CONF_REFRESH_TOKEN, CONF_AUTH_TOKEN, CONF_USER_ID}
    return {key: value for key, value in entry.options.items() if key not in session_keys}


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up iQPUMP from a config entry."""
    session = async_get_clientsession(hass)
    client = IQPumpApiClient(session)

    email = entry.data[CONF_EMAIL]
    password = entry.data[CONF_PASSWORD]

    serial = entry.data[CONF_SERIAL]
    try:
        client.configure(email, password, serial, pinned_user(entry))
    except (IQPumpApiError, IQPumpAuthError) as err:
        raise ConfigEntryAuthFailed("Invalid saved pump or account identity") from err

    async def _async_update_data() -> dict:
        """Fetch latest pump alldata — called by the coordinator."""
        try:
            alldata = await client.get_alldata(serial, with_schedule=True)
        except IQPumpAuthError as err:
            raise ConfigEntryAuthFailed(err) from err
        except IQPumpApiError as err:
            raise UpdateFailed(f"Error fetching pump data: {err}") from err

        return alldata

    coordinator = DataUpdateCoordinator(
        hass,
        _LOGGER,
        name=DOMAIN,
        config_entry=entry,
        update_method=_async_update_data,
        update_interval=timedelta(seconds=DEFAULT_SCAN_INTERVAL),
    )

    # Initial data fetch — raises ConfigEntryNotReady on failure
    await coordinator.async_config_entry_first_refresh()

    # Never restore old session tokens, including after a rejected login.
    # Migrate legacy options once, after verifying both account and pump.
    options = clean_options(entry)
    if options != entry.options or entry.data.get(CONF_USER_ID) != client.user_id:
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_USER_ID: client.user_id}, options=options
        )

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = {
        "coordinator": coordinator,
        "client": client,
        "serial": serial,
    }

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id)
    return unload_ok
