"""Exercise the real schedule editing client with synthetic in-memory replies."""

import asyncio
import unittest
from unittest.mock import AsyncMock

from _offline import DEVICES, READ, SERIAL, ack, api, client, login, state

SCHEDULE_READ = "/schedule/read"
SCHEDULE_WRITE = "/schedule/write"
PREFLIGHT = [READ, SCHEDULE_READ]
ORIGINAL = "Y080010000950YNNNNNNMorning  |N213006000900NNNNNNYNight"
REPLACEMENT = ORIGINAL.replace("0950", "1050")
ROWS = [
    {"name": "Morning  ", "enabled": True, "days": ["Sun"],
     "start": "08:00", "stop": "10:00", "rpm": 950},
    {"name": "Night", "enabled": False, "days": ["Sat"],
     "start": "21:30", "stop": "06:00", "rpm": 900},
]


def pump_state(**overrides):
    snapshot = state(mode="0")
    snapshot["alldata"].update(
        globalrpmmin="750", globalrpmmax="1850", timezone="America/New_York",
        currentspan="-1",
    )
    snapshot["alldata"].update(overrides)
    return snapshot


def schedule_read(value=ORIGINAL, **extra):
    return {"schedule": {"operation": "read", "value": value, **extra}}


class ScheduleWriteTests(unittest.IsolatedAsyncioTestCase):
    async def _open(self, *responses):
        pump, session = client(login(), DEVICES, pump_state(), schedule_read(), *responses)
        editor = await pump.get_editor(SERIAL)
        self.assertEqual(session.commands, PREFLIGHT)
        return pump, session, editor

    async def _edit(self, *responses):
        pump, session, editor = await self._open(*responses)
        editor["programs"][0]["rpm"] = 1050
        return pump, session, editor["revision"], editor["programs"]

    async def test_open_only_reads_and_exposes_editable_fields(self):
        _, _, editor = await self._open()
        self.assertRegex(editor["revision"], r"^[0-9a-f]{64}$")
        self.assertEqual(editor["programs"], ROWS)
        self.assertEqual((editor["min_rpm"], editor["max_rpm"]), (750, 1850))
        self.assertEqual(editor["timezone"], "America/New_York")
        self.assertEqual(editor["mode"], "Schedule")

    async def test_unchanged_draft_never_rewrites_the_original(self):
        pump, session, editor = await self._open(pump_state(), schedule_read())
        backup = AsyncMock()
        with self.assertRaises(ValueError):
            await pump.save_schedule(SERIAL, editor["revision"], editor["programs"], backup)
        backup.assert_not_awaited()
        self.assertEqual(session.commands, PREFLIGHT * 2)

    async def test_fresh_read_then_original_backup_then_single_write_then_readback(self):
        pump, session, revision, rows = await self._edit(
            pump_state(), schedule_read(), ack("schedule", REPLACEMENT),
            schedule_read(REPLACEMENT),
        )

        async def verify_order(value):
            self.assertEqual(value, ORIGINAL)
            self.assertEqual(session.commands, PREFLIGHT * 2)

        backup = AsyncMock(side_effect=verify_order)
        result = await pump.save_schedule(SERIAL, revision, rows, backup)
        self.assertIsInstance(result, dict)
        backup.assert_awaited_once_with(ORIGINAL)
        self.assertEqual(session.commands, PREFLIGHT * 2 + [SCHEDULE_WRITE, SCHEDULE_READ])
        writes = [
            request["json"]["params"] for _, _, request in session.calls
            if request.get("json", {}).get("command") == SCHEDULE_WRITE
        ]
        self.assertEqual(writes, ["value=" + REPLACEMENT])

    async def test_another_edit_since_open_prevents_backup_and_write(self):
        changed = ORIGINAL.replace("0950", "1250")
        pump, session, revision, rows = await self._edit(pump_state(), schedule_read(changed))
        backup = AsyncMock()
        with self.assertRaises((ValueError, api.IQPumpApiError)):
            await pump.save_schedule(SERIAL, revision, rows, backup)
        backup.assert_not_awaited()
        self.assertEqual(session.commands, PREFLIGHT * 2)

    async def test_changed_limits_timezone_or_operating_mode_invalidate_old_draft(self):
        for current in (
            pump_state(globalrpmmax="1000"), pump_state(timezone="UTC"),
            pump_state(opmode="2"), pump_state(opmode="7"), pump_state(runstate="unknown"),
        ):
            with self.subTest(current=current):
                pump, session, revision, rows = await self._edit(current, schedule_read())
                backup = AsyncMock()
                with self.assertRaises((ValueError, api.IQPumpApiError)):
                    await pump.save_schedule(SERIAL, revision, rows, backup)
                backup.assert_not_awaited()
                self.assertNotIn(SCHEDULE_WRITE, session.commands)

    async def test_failure_to_back_up_original_aborts_before_write(self):
        pump, session, revision, rows = await self._edit(pump_state(), schedule_read())
        backup = AsyncMock(side_effect=OSError("Backup unavailable"))
        with self.assertRaises((OSError, api.IQPumpApiError)):
            await pump.save_schedule(SERIAL, revision, rows, backup)
        backup.assert_awaited_once_with(ORIGINAL)
        self.assertEqual(session.commands, PREFLIGHT * 2)

    async def test_nested_error_in_fresh_preflight_cannot_be_ignored(self):
        pump, session, revision, rows = await self._edit(
            pump_state(), schedule_read(error={"message": "private"}),
        )
        backup = AsyncMock()
        with self.assertRaises(api.IQPumpApiError) as error:
            await pump.save_schedule(SERIAL, revision, rows, backup)
        self.assertNotIn("private", str(error.exception))
        backup.assert_not_awaited()
        self.assertEqual(session.commands, PREFLIGHT * 2)

    async def test_bad_ack_or_interrupted_write_never_replays(self):
        for reply in (
            {"schedule": {"operation": "write", "value": REPLACEMENT, "status": "500"}},
            {"schedule": {"operation": "write", "value": REPLACEMENT, "error": "private"}},
            schedule_read(REPLACEMENT), ack("schedule", ORIGINAL), {"status": 200},
            TimeoutError("private"), (503, "private"),
        ):
            with self.subTest(reply=reply):
                pump, session, revision, rows = await self._edit(pump_state(), schedule_read(), reply)
                backup = AsyncMock()
                with self.assertRaises(api.IQPumpApiError) as error:
                    await pump.save_schedule(SERIAL, revision, rows, backup)
                self.assertNotIn("private", str(error.exception))
                backup.assert_awaited_once_with(ORIGINAL)
                self.assertEqual(session.commands, PREFLIGHT * 2 + [SCHEDULE_WRITE])

    async def test_denied_or_cancelled_write_is_never_replayed(self):
        for reply, expected in (
            ((401, {}), (api.IQPumpAuthError, api.IQPumpApiError)),
            ((403, {}), (api.IQPumpAuthError, api.IQPumpApiError)),
            (asyncio.CancelledError(), asyncio.CancelledError),
        ):
            with self.subTest(reply=reply):
                pump, session, revision, rows = await self._edit(pump_state(), schedule_read(), reply)
                backup = AsyncMock()
                with self.assertRaises(expected):
                    await pump.save_schedule(SERIAL, revision, rows, backup)
                backup.assert_awaited_once_with(ORIGINAL)
                self.assertEqual(session.commands, PREFLIGHT * 2 + [SCHEDULE_WRITE])

    async def test_matching_ack_cannot_mask_a_stale_or_failed_readback(self):
        for after in (
            schedule_read(), schedule_read(REPLACEMENT, success=False),
            schedule_read(REPLACEMENT, error="private"), ack("schedule", REPLACEMENT),
            {"status": 500}, TimeoutError("private"),
        ):
            with self.subTest(after=after):
                pump, session, revision, rows = await self._edit(
                    pump_state(), schedule_read(), ack("schedule", REPLACEMENT), after,
                )
                backup = AsyncMock()
                with self.assertRaises(api.IQPumpApiError) as error:
                    await pump.save_schedule(SERIAL, revision, rows, backup)
                self.assertNotIn("private", str(error.exception))
                backup.assert_awaited_once_with(ORIGINAL)
                self.assertEqual(session.commands, PREFLIGHT * 2 + [SCHEDULE_WRITE, SCHEDULE_READ])
