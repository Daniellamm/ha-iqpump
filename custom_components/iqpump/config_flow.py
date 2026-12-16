"""Config flow for the Jandy iQPUMP01 integration."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from . import clean_options, pinned_user
from .api import IQPumpApiClient, IQPumpApiError, IQPumpAuthError, IQPumpNoDeviceError
from .const import (
    CONF_DEVICE_NAME,
    CONF_SERIAL,
    CONF_USER_ID,
    DOMAIN,
    NAME,
)

_LOGGER = logging.getLogger(__name__)

STEP_USER_DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_EMAIL): str,
        vol.Required(CONF_PASSWORD): str,
    }
)


async def _validate_and_discover(
    hass: HomeAssistant, email: str, password: str
) -> tuple[str, list[dict]]:
    """Use a separate client so a failed validation cannot change the running session."""
    session = async_get_clientsession(hass)
    client = IQPumpApiClient(session)
    await client.login(email, password)
    devices = await client.get_devices()
    if client.user_id is None:
        raise IQPumpApiError("Missing account identifier")
    return client.user_id, devices


async def _replacement(
    hass: HomeAssistant, entry: config_entries.ConfigEntry, user_input: dict[str, Any]
) -> tuple[dict | None, str | None]:
    """Validate both the existing account and serial before saving anything."""
    email = user_input[CONF_EMAIL].strip()
    password = user_input[CONF_PASSWORD]
    try:
        expected = pinned_user(entry)
    except (IQPumpApiError, IQPumpAuthError):
        return None, "wrong_account"
    # A legacy entry may only identify its account by the original email.
    if expected is None and email != entry.data[CONF_EMAIL].strip():
        return None, "wrong_account"
    try:
        user_id, devices = await _validate_and_discover(hass, email, password)
    except IQPumpAuthError:
        return None, "invalid_auth"
    except IQPumpNoDeviceError:
        return None, "wrong_account"
    except IQPumpApiError:
        return None, "cannot_connect"
    if expected is not None and user_id != expected:
        return None, "wrong_account"
    if not any(d[CONF_SERIAL] == entry.data[CONF_SERIAL] for d in devices):
        return None, "wrong_account"
    return {
        **entry.data, CONF_EMAIL: email, CONF_PASSWORD: password, CONF_USER_ID: user_id,
    }, None


class IQPumpConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Config flow for iQPUMP01."""

    VERSION = 1

    def __init__(self) -> None:
        self._email: str = ""
        self._password: str = ""
        self._user_id: str | None = None
        self._devices: list[dict] = []

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Step 1: collect credentials and discover devices."""
        errors: dict[str, str] = {}

        if user_input is not None:
            email = user_input[CONF_EMAIL].strip()
            password = user_input[CONF_PASSWORD]

            try:
                self._user_id, devices = await _validate_and_discover(self.hass, email, password)
            except IQPumpAuthError:
                errors["base"] = "invalid_auth"
            except IQPumpNoDeviceError:
                errors["base"] = "no_device"
            except IQPumpApiError:
                errors["base"] = "cannot_connect"
            except Exception:  # noqa: BLE001
                _LOGGER.error("Unexpected error during iQPump setup")
                errors["base"] = "unknown"
            else:
                self._email = email
                self._password = password
                self._devices = devices

                if len(devices) == 1:
                    # Only one device — skip the picker
                    return await self._create_entry(devices[0])

                # Multiple i2d devices — let the user pick
                return await self.async_step_pick_device()

        return self.async_show_form(
            step_id="user",
            data_schema=STEP_USER_DATA_SCHEMA,
            errors=errors,
            description_placeholders={"name": NAME},
        )

    async def async_step_pick_device(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        """Step 2 (optional): pick which i2d device to use."""
        if user_input is not None:
            serial = user_input[CONF_SERIAL]
            device = next(d for d in self._devices if d["serial_number"] == serial)
            return await self._create_entry(device)

        device_options = {
            d["serial_number"]: f"{d.get('name') or 'iQPUMP01'} ({d['serial_number']})"
            for d in self._devices
        }

        return self.async_show_form(
            step_id="pick_device",
            data_schema=vol.Schema(
                {vol.Required(CONF_SERIAL): vol.In(device_options)}
            ),
        )

    async def _create_entry(self, device: dict) -> config_entries.FlowResult:
        """Create the config entry for a chosen device."""
        serial = device["serial_number"]
        # name is null for devices that have never been named in the app
        device_name = device.get("name") or f"iQPUMP01 ({serial})"

        # Prevent duplicate entries for the same device
        await self.async_set_unique_id(serial)
        self._abort_if_unique_id_configured()

        return self.async_create_entry(
            title=device_name,
            data={
                CONF_EMAIL: self._email,
                CONF_PASSWORD: self._password,
                CONF_USER_ID: self._user_id,
                CONF_SERIAL: serial,
                CONF_DEVICE_NAME: device_name,
            },
        )

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> config_entries.FlowResult:
        """Handle ConfigEntryAuthFailed without creating a new entry."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        entry = self._get_reauth_entry()
        errors = {}
        if user_input is not None:
            data, error = await _replacement(self.hass, entry, user_input)
            if error is None:
                return self.async_update_reload_and_abort(
                    entry, data=data, options=clean_options(entry),
                    reload_even_if_entry_is_unchanged=True,
                )
            errors["base"] = error
        return self.async_show_form(
            step_id="reauth_confirm", data_schema=STEP_USER_DATA_SCHEMA, errors=errors
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: config_entries.ConfigEntry):
        return IQPumpOptionsFlow()


class IQPumpOptionsFlow(config_entries.OptionsFlow):
    """Options flow — allows re-entering credentials after auth failure."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.FlowResult:
        errors: dict[str, str] = {}

        if user_input is not None:
            entry = self.config_entry
            data, error = await _replacement(self.hass, entry, user_input)
            if error is None:
                options = clean_options(entry)
                self.hass.config_entries.async_update_entry(
                    entry, data=data, options=options,
                )
                self.hass.config_entries.async_schedule_reload(entry.entry_id)
                return self.async_create_entry(title="", data=options)
            errors["base"] = error

        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_EMAIL, default=self.config_entry.data.get(CONF_EMAIL, "")): str,
                    vol.Required(CONF_PASSWORD): str,
                }
            ),
            errors=errors,
        )
