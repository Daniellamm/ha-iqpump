"""Exercise explicit schedule handoff against the offline i2d transport."""

from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from _offline import (
    DEVICES, MODE, READ, SERIAL, ServiceError, ack, client, component, custom, login, state,
)


class ReturnToScheduleTests(unittest.IsolatedAsyncioTestCase):
    async def _setup(self, *responses):
        pump, session = client(login(), DEVICES, *responses)
        coordinator = Mock(last_update_success=True)
        entry = SimpleNamespace(entry_id="fixture", data={"device_name": "Fixture"})
        data = {"coordinator": coordinator, "client": pump, "serial": SERIAL}
        hass = SimpleNamespace(data={component.DOMAIN: {entry.entry_id: data}})
        entities = []
        await component.button.async_setup_entry(hass, entry, entities.extend)
        self.assertEqual(session.calls, [])
        button, = entities
        return button, coordinator, session

    async def test_setup_registers_one_button_without_commands(self):
        button, _, _ = await self._setup()
        self.assertEqual(button._attr_unique_id, f"{SERIAL}_return_to_schedule")
        self.assertEqual(button._attr_name, "Return to Schedule")
        self.assertEqual(button._attr_icon, "mdi:calendar-sync")

    async def test_press_hands_off_once_and_publishes_actual_schedule_state(self):
        for before, run in ((custom(), "off"), (state(), "on")):
            with self.subTest(run=run):
                final = state(run, "0")
                button, coordinator, session = await self._setup(before, ack("opmode", 0), final)
                await button.async_press()
                self.assertEqual(session.commands, [READ, MODE, READ])
                writes = [
                    call["json"]["params"] for _, _, call in session.calls
                    if call.get("json", {}).get("command") == MODE
                ]
                self.assertEqual(writes, ["value=0"])
                coordinator.async_set_updated_data.assert_called_once_with(final["alldata"])
                coordinator.async_set_update_error.assert_not_called()

    async def test_already_scheduled_only_reads(self):
        for run in ("off", "on"):
            with self.subTest(run=run):
                current = state(run, "0")
                button, coordinator, session = await self._setup(current)
                await button.async_press()
                self.assertEqual(session.commands, [READ])
                coordinator.async_set_updated_data.assert_called_once_with(current["alldata"])

    async def test_service_mode_and_unknown_preflight_never_write(self):
        for current in (state(mode="7"), state(mode="?"), state(run="unknown")):
            with self.subTest(current=current):
                button, coordinator, session = await self._setup(current)
                with self.assertRaises(ServiceError):
                    await button.async_press()
                self.assertEqual(session.commands, [READ])
                coordinator.async_set_updated_data.assert_not_called()
                coordinator.async_set_update_error.assert_called_once()

    async def test_refusal_or_conflicting_echo_is_not_retried(self):
        for reply in (
            (401, {}), (403, {}), {"status": "500"}, TimeoutError(),
            {"status": 200}, ack("opmode", 2), {**ack("opmode", 0), **custom()},
        ):
            with self.subTest(reply=reply):
                button, coordinator, session = await self._setup(state(), reply)
                with self.assertRaises(ServiceError):
                    await button.async_press()
                self.assertEqual(session.commands, [READ, MODE])
                coordinator.async_set_updated_data.assert_not_called()
                coordinator.async_set_update_error.assert_called_once()

    async def test_echo_cannot_substitute_for_matching_readback(self):
        for final in (custom(), state(), state("unknown", "0"), {"status": 500}, TimeoutError()):
            with self.subTest(final=final):
                button, coordinator, session = await self._setup(custom(), ack("opmode", 0), final)
                with self.assertRaises(ServiceError):
                    await button.async_press()
                self.assertEqual(session.commands, [READ, MODE, READ])
                coordinator.async_set_updated_data.assert_not_called()
                coordinator.async_set_update_error.assert_called_once()
