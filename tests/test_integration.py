"""Exercise entry, entity and flow behavior using only in-memory doubles."""

import asyncio
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from _offline import (
    DEVICES, MODE, READ, SERIAL, USER, AuthFailed, ServiceError, ack, client, custom,
    component, entry_and_hass, login, state,
)


class EntityTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.coordinator = Mock(last_update_success=True, data={})
        self.coordinator.async_set_update_error.side_effect = self._fail

    def _fail(self, error):
        self.coordinator.last_update_success = False

    async def test_unknown_never_means_off_or_toggles_on(self):
        switch = component.switch.IQPumpSwitch(self.coordinator, Mock(), SERIAL, "Fixture")
        for raw in (None, False, 0, "0", "stopped", "OFF", "unknown", [], {}):
            self.coordinator.data = {"runstate": raw}
            self.assertIsNone(switch.is_on)
            with self.assertRaises(ServiceError):
                await switch.async_toggle()
        for raw, value in (("off", False), ("on", True)):
            self.coordinator.data = {"runstate": raw}
            self.assertIs(switch.is_on, value)
        self.coordinator.last_update_success = False
        self.assertIsNone(switch.is_on)

    async def test_numeric_placeholders_are_unknown(self):
        number = component.number.IQPumpSpeedNumber(self.coordinator, Mock(), SERIAL, "Fixture")
        sensor = component.sensor.IQPumpSensor(
            self.coordinator, Mock(), SERIAL, "Fixture", component.sensor.SENSORS[0]
        )
        for raw in (None, "unknown", "", [], True, "nan", "inf", "-Infinity", {}):
            self.coordinator.data = {"motordata_speed": raw, "customspeedrpm": raw}
            self.assertIsNone(sensor.native_value)
            self.assertIsNone(number.native_value)
        self.coordinator.data = {"motordata_speed": "0", "customspeedrpm": "1700"}
        self.assertEqual(sensor.native_value, 0)
        self.assertEqual(number.native_value, 1700)

    async def test_rejected_commands_raise_instead_of_publishing_success(self):
        self.coordinator.data = state()["alldata"]
        for failure in ({"status": 500}, (401, {})):
            pump, session = client(login(), DEVICES, state(), failure)
            switch = component.switch.IQPumpSwitch(self.coordinator, pump, SERIAL, "Fixture")
            with self.assertRaises(ServiceError):
                await switch.async_turn_on()
            self.assertIsNone(switch.is_on)
            self.coordinator.async_set_updated_data.assert_not_called()
            self.assertEqual(session.commands, [READ, MODE])

    async def test_interrupted_readback_invalidates_the_previous_snapshot(self):
        pump, session = client(login(), DEVICES, state(), ack("opmode", 1),
                               asyncio.CancelledError())
        switch = component.switch.IQPumpSwitch(self.coordinator, pump, SERIAL, "Fixture")
        with self.assertRaises(asyncio.CancelledError):
            await switch.async_turn_on()
        self.coordinator.async_set_update_error.assert_called_once()
        self.coordinator.async_set_updated_data.assert_not_called()
        self.assertEqual(session.commands, [READ, MODE, READ])

    async def test_success_publishes_readback_not_a_requested_value(self):
        final = custom("1800")
        pump, _ = client(login(), DEVICES, custom(), ack("customspeedrpm", 1800), final)
        number = component.number.IQPumpSpeedNumber(self.coordinator, pump, SERIAL, "Fixture")
        await number.async_set_native_value(1800)
        self.coordinator.async_set_updated_data.assert_called_once_with(final["alldata"])


def options_flow(entry, hass):
    flow = component.config_flow.IQPumpConfigFlow.async_get_options_flow(entry)
    flow.hass = hass
    flow.config_entry = entry
    flow.async_show_form = Mock(side_effect=lambda **kwargs: kwargs)
    flow.async_create_entry = Mock(side_effect=lambda **kwargs: kwargs)
    return flow


def reauth_flow(entry, hass):
    flow = component.config_flow.IQPumpConfigFlow()
    flow.hass = hass
    flow._get_reauth_entry = Mock(return_value=entry)
    flow.async_show_form = Mock(side_effect=lambda **kwargs: kwargs)
    flow.async_update_reload_and_abort = Mock(return_value="done")
    return flow


class CredentialTests(unittest.IsolatedAsyncioTestCase):
    async def test_both_flows_reject_wrong_account_or_pump_without_mutating(self):
        for responses, error in (
            ((login(uid=42), DEVICES), "wrong_account"),
            ((login(), [{"device_type": "i2d", "serial_number": "other"}]), "wrong_account"),
            ((login(), []), "wrong_account"),
            (((401, {}),), "invalid_auth"),
            ((login(), (401, {})), "invalid_auth"),
            ((login(), (503, {})), "cannot_connect"),
        ):
            for is_reauth in (True, False):
                entry, hass = entry_and_hass(*responses)
                if is_reauth:
                    flow = reauth_flow(entry, hass)
                    result = await flow.async_step_reauth_confirm(USER)
                    flow.async_update_reload_and_abort.assert_not_called()
                else:
                    flow = options_flow(entry, hass)
                    result = await flow.async_step_init(USER)
                    flow.async_create_entry.assert_not_called()
                self.assertEqual(result["errors"]["base"], error)
                hass.config_entries.async_update_entry.assert_not_called()
                hass.config_entries.async_schedule_reload.assert_not_called()
                self.assertFalse(hass.session.commands)

    async def test_conflicting_identity_stops_before_authentication(self):
        for conflict in ("serial", "account", "legacy"):
            entry, hass = entry_and_hass()
            if conflict == "serial":
                entry.unique_id = "different"
            elif conflict == "account":
                entry.data["user_id"] = "42"
            else:
                entry.options.pop("user_id")
                entry.data["email"] = "different@example.invalid"
            result = await options_flow(entry, hass).async_step_init(USER)
            self.assertEqual(result["errors"]["base"], "wrong_account")
            self.assertFalse(hass.session.calls)
            hass.config_entries.async_update_entry.assert_not_called()

    async def test_options_keep_unrelated_settings_and_reload_only_matching_entry(self):
        entry, hass = entry_and_hass(login(), [
            {"device_type": "i2d", "serial_number": "other"}, *DEVICES,
        ])
        entry.options.pop("user_id")
        replacement = {**USER, "password": "new-dummy"}
        result = await options_flow(entry, hass).async_step_init(replacement)
        hass.config_entries.async_update_entry.assert_called_once_with(
            entry, data={**entry.data, **replacement, "user_id": "7"}, options={"keep": 1}
        )
        self.assertEqual(result["data"], {"keep": 1})
        hass.config_entries.async_schedule_reload.assert_called_once_with(entry.entry_id)

    async def test_reauth_confirms_before_saving_and_requests_reload_even_if_unchanged(self):
        entry, hass = entry_and_hass(login(), DEVICES)
        flow = reauth_flow(entry, hass)
        self.assertEqual((await flow.async_step_reauth(entry.data))["step_id"], "reauth_confirm")
        self.assertFalse(hass.session.calls)
        self.assertEqual(await flow.async_step_reauth_confirm(USER), "done")
        flow.async_update_reload_and_abort.assert_called_once_with(
            entry, data={**entry.data, "user_id": "7"}, options={"keep": 1},
            reload_even_if_entry_is_unchanged=True,
        )

    async def test_setup_ignores_cached_tokens_and_migrates_only_after_verified_read(self):
        entry, hass = entry_and_hass(login(), DEVICES, state(), (503, {}))
        with patch.object(component, "DataUpdateCoordinator", side_effect=coordinator):
            await component.async_setup_entry(hass, entry)
        self.assertEqual(hass.session.calls[0][1], "login")
        self.assertNotIn("refresh_token", hass.session.calls[0][2]["json"])
        self.assertEqual(hass.session.commands, [READ, "/schedule/read"])
        hass.config_entries.async_update_entry.assert_called_once_with(
            entry, data={**entry.data, "user_id": "7"}, options={"keep": 1}
        )

    async def test_persistent_401_routes_to_reauth_without_saving_or_forwarding(self):
        entry, hass = entry_and_hass(login(), DEVICES, (401, {}), login(), DEVICES, (401, {}))
        with patch.object(component, "DataUpdateCoordinator", side_effect=coordinator):
            with self.assertRaises(AuthFailed):
                await component.async_setup_entry(hass, entry)
        hass.config_entries.async_update_entry.assert_not_called()
        hass.config_entries.async_forward_entry_setups.assert_not_awaited()


def coordinator(hass, logger, *, update_method, **kwargs):
    return NS(async_config_entry_first_refresh=update_method)
