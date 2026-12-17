"""Request labels only. All responses and sessions are in-memory doubles."""

import asyncio
import traceback
import unittest
from unittest.mock import patch

from _offline import (
    DEVICES, MODE, READ, SERIAL, ApiTransportError, PollFailed, api, client,
    component, entry_and_hass, login, state,
)
from test_integration import coordinator

PRIVATE = "sensitive-fixture-value"
FAILURE = (500, {"error": PRIVATE})


class DiagnosticTests(unittest.IsolatedAsyncioTestCase):
    async def test_stage_reaches_first_refresh_without_extra_requests(self):
        for stage, prefix in (
            ("login", []),
            ("pump discovery", [login()]),
            ("pump status read", [login(), DEVICES]),
        ):
            with self.subTest(stage=stage):
                entry, hass = entry_and_hass(*prefix, FAILURE)
                with patch.object(component, "DataUpdateCoordinator", side_effect=coordinator):
                    with self.assertRaises(PollFailed) as caught:
                        await component.async_setup_entry(hass, entry)
                self.assertRegex(
                    str(caught.exception),
                    rf"^Error fetching pump data: iAquaLink {stage}: HTTP 500 \([0-9]+ ms\)$",
                )
                self.assertEqual(len(hass.session.calls), len(prefix) + 1)
                self.assertTrue(all("stage" not in call[2] for call in hass.session.calls))
                hass.config_entries.async_forward_entry_setups.assert_not_awaited()
                hass.config_entries.async_update_entry.assert_not_called()

    async def test_refresh_failure_does_not_replay_login(self):
        pump, session = client(login(expired=True), DEVICES, state(), FAILURE)
        await pump.get_alldata(SERIAL)
        with self.assertRaisesRegex(api.IQPumpApiError, "session refresh: HTTP 500"):
            await pump.get_alldata(SERIAL)
        self.assertEqual(len(session.calls), 4)
        self.assertEqual(session.commands, [READ])

    async def test_poll_failure_recovers_only_on_later_poll(self):
        pump, session = client(login(), DEVICES, FAILURE, FAILURE, state())
        for expected in (1, 2):
            with self.assertRaisesRegex(api.IQPumpApiError, "pump status read: HTTP 500"):
                await pump.get_alldata(SERIAL)
            self.assertEqual(session.commands, [READ] * expected)
        self.assertTrue(await pump.get_alldata(SERIAL))
        self.assertEqual(session.commands, [READ] * 3)

    async def test_private_details_and_application_errors_stay_separate(self):
        for response, reason in (
            (TimeoutError(PRIVATE), "timeout"),
            (ApiTransportError(PRIVATE), "transport error"),
            (ValueError(PRIVATE), "unreadable response"),
            ((429, PRIVATE), "HTTP 429"),
            ({"status": "500", "error": PRIVATE}, "HTTP 200 with application status 500"),
            ({"status": 500, **state()}, "HTTP 200 with application status 500"),
        ):
            with self.subTest(reason=reason):
                pump, session = client(login(), DEVICES, response)
                try:
                    await pump.get_alldata(SERIAL)
                except api.IQPumpApiError as err:
                    self.assertIn("pump status read: " + reason, str(err))
                    self.assertNotIn(PRIVATE, traceback.format_exc())
                    self.assertNotIn(SERIAL, str(err))
                else:
                    self.fail("Rejected response accepted")
                self.assertEqual(session.commands, [READ])

    async def test_unsuccessful_command_is_never_replayed_or_logged(self):
        pump, session = client(login(), DEVICES, state(), FAILURE)
        with self.assertRaisesRegex(api.IQPumpApiError, "control request: HTTP 500") as caught:
            await pump.set_opmode(SERIAL, "1")
        self.assertNotIn(MODE, str(caught.exception))
        self.assertNotIn(PRIVATE, str(caught.exception))
        self.assertEqual(session.commands, [READ, MODE])

    async def test_optional_read_is_still_isolated(self):
        pump, session = client(login(), DEVICES, state(), FAILURE)
        self.assertTrue(await pump.get_alldata(SERIAL, with_schedule=True))
        self.assertEqual(session.commands, [READ, "/schedule/read"])
        self.assertEqual(pump.schedule, {"read_status": "read_failed"})

    async def test_cancellation_is_not_reclassified(self):
        pump, session = client(login(), DEVICES, asyncio.CancelledError())
        with self.assertRaises(asyncio.CancelledError):
            await pump.get_alldata(SERIAL)
        self.assertEqual(session.commands, [READ])
