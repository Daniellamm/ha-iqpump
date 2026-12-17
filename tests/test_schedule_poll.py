"""Scheduled reads must never write, retry a command, or break motor polling."""

import asyncio
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock

from _offline import DEVICES, READ, SERIAL, api, client, component, login, state

SCHEDULE = "/schedule/read"
OK = {"schedule": {"operation": "read", "value": (
    "Y070018001500YYYYYYYDay|N120013000900NYNNNNNDisabled"
)}}
POLL = {"alldata": {"opmode": "0", "runstate": "off", "timezone": "America/New_York",
                    "currentspan": "-1"}}


class SchedulePollTests(unittest.IsolatedAsyncioTestCase):
    async def test_programs_and_timestamps_are_refreshed_without_extra_commands(self):
        pump, transport = client(login(), DEVICES, POLL, OK, state(mode="1"), POLL)
        first = await pump.get_alldata(SERIAL, with_schedule=True)
        coord = NS(last_update_success=True, data=first)
        cfg = {"coordinator": coord, "client": pump, "serial": SERIAL}
        register = Mock()
        await component.sensor.async_setup_entry(
            NS(data={"iqpump": {"a": cfg}}), NS(entry_id="a", data={"device_name": "Test"}),
            register,
        )
        sensors = register.call_args.args[0]
        self.assertEqual(len({s._attr_unique_id for s in sensors}), 7)
        mode, schedule, start = sensors[-3:]
        self.assertEqual(mode.native_value, "Schedule")
        self.assertFalse(mode.extra_state_attributes["span_active"])
        self.assertEqual(schedule.native_value, 1)
        data = schedule.extra_state_attributes
        self.assertEqual(data["read_status"], "ok")
        self.assertEqual(len(data["programs"]), 2)
        self.assertFalse(data["programs"][1]["enabled"])
        self.assertEqual(data["next_slots"], [1])
        self.assertEqual(start.native_value.hour, 7)
        self.assertIsNotNone(start.native_value.utcoffset())
        self.assertEqual(transport.commands, [READ, SCHEDULE])
        coord.data = await pump.get_alldata(SERIAL, with_schedule=True)
        self.assertEqual(mode.native_value, "Custom")
        self.assertIsNone(start.native_value)
        self.assertEqual(schedule.extra_state_attributes["time_status"], "timezone_unknown")
        self.assertEqual(schedule.native_value, 1)
        coord.data = await pump.get_alldata(SERIAL, with_schedule=True)
        self.assertIsNotNone(start.native_value)
        self.assertEqual(transport.commands, [READ, SCHEDULE, READ, READ])
        self.assertEqual(transport.calls[3][2]["json"], {"user_id": "7", "command": SCHEDULE})
        coord.last_update_success = False
        for s in (mode, schedule, start):
            self.assertIsNone(s.native_value)
        self.assertEqual(schedule.extra_state_attributes, {})
        self.assertEqual(mode.extra_state_attributes, {})

    async def test_no_stale_schedule_on_optional_read_failure(self):
        for bad in [
            {}, {"schedule": None}, {"schedule": []}, {"alldata": {}},
            {"status": "500", **OK}, {"schedule": {**OK["schedule"], "success": False}},
            {"schedule": {**OK["schedule"], "operation": "write"}},
            {"schedule": {"operation": "read", "value": "private"}},
            {"schedule": {"operation": "read", "value": []}},
            TimeoutError("private"), (503, "private"), (401, {}), (403, {}),
        ]:
            with self.subTest(bad=bad):
                pump, transport = client(login(), DEVICES, POLL, OK, POLL, bad)
                await pump.get_alldata(SERIAL, with_schedule=True)
                self.assertIn("programs", pump.schedule)
                pump._schedule_due = 0
                self.assertEqual(await pump.get_alldata(SERIAL, with_schedule=True), POLL["alldata"])
                self.assertIn(pump.schedule["read_status"], {"read_failed", "unsupported_format"})
                self.assertEqual(set(pump.schedule), {"read_status"})
                self.assertNotIn("private", repr(pump.schedule))
                self.assertEqual(transport.commands, [READ, SCHEDULE, READ, SCHEDULE])

    async def test_no_scheduling_on_plain_reads_or_failed_identity(self):
        pump, transport = client(login(), DEVICES, POLL)
        with self.assertRaises(api.IQPumpAuthError):
            await pump.get_alldata("different", with_schedule=True)
        self.assertEqual(transport.calls, [])
        await pump.get_alldata(SERIAL)
        self.assertEqual(transport.commands, [READ])

    async def test_cancelled_optional_read_propagates(self):
        pump, transport = client(login(), DEVICES, POLL, asyncio.CancelledError())
        with self.assertRaises(asyncio.CancelledError):
            await pump.get_alldata(SERIAL, with_schedule=True)
        self.assertEqual(transport.commands, [READ, SCHEDULE])

    def test_unknown_modes_and_spans_never_default_to_idle(self):
        coord = NS(last_update_success=True, data={})
        mode = component.sensor.OperatingMode(coord, Mock(), SERIAL, "Test")
        for raw in (None, True, [], {}, "6", "unknown", -2, "100"):
            coord.data = {"opmode": raw}
            self.assertIsNone(mode.native_value)
        for span in (False, "missing", "99", {}, None):
            coord.data = {"opmode": "0", "currentspan": span}
            self.assertEqual(mode.extra_state_attributes, {})
        coord.data = {"opmode": "0", "currentspan": "0"}
        self.assertEqual(mode.extra_state_attributes, {"reported_span": 0, "span_active": True})
