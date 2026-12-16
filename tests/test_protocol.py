"""Mock-only i2d tests. All replies are synthetic, including the status candidates."""

import asyncio
import unittest

from _offline import (
    DEVICES, MODE, READ, RPM, SERIAL, ApiTransportError, ack, api, client, custom, login, state,
)


class ControlTests(unittest.IsolatedAsyncioTestCase):
    async def test_read_failure_never_becomes_empty_success(self):
        for reply in (
            {"status": 500}, {"status": "500", **state()}, {"error": {}, **state()},
            None, [], {}, {"status": "200"}, {"alldata": {}}, {"alldata": []},
            {"alldata": {"other": 1}}, {"alldata": {"motordata": "bad"}},
            {"alldata": {"runstate": "off", "error": "refused"}},
            {"status": [], **state()}, ValueError("private"), (503, "private"),
        ):
            with self.subTest(reply=reply):
                pump, session = client(login(), DEVICES, reply)
                with self.assertRaises(api.IQPumpApiError) as caught:
                    await pump.get_alldata(SERIAL)
                self.assertNotIn("private", str(caught.exception))
                self.assertEqual(session.commands, [READ])

    async def test_flatten_motor_fields_without_overwriting_the_run_state(self):
        pump, _ = client(login(), DEVICES, {"alldata": {
            "runstate": "on", "motordata": {"speed": "1700", "power": 321},
        }})
        snapshot = await pump.get_alldata(SERIAL)
        self.assertEqual(snapshot, {"runstate": "on", "motordata_speed": "1700",
                                    "motordata_power": 321})

    async def test_rejections_and_ambiguous_replies_fail_both_writes(self):
        for reply in (
            {"status": "500"}, {"status": 500}, {"status": 403},
            {"error": {"message": "private"}}, {"status": 200, "error": "private"},
            {"success": False}, {"status": 200, "success": False}, {"status": True},
            {"status": "OK"}, {"status": []}, {"unexpected": "data"}, {},
            {"status": 200}, {"status": "200"}, state(), {"success": True},
            {"opmode": {"operation": "read", "value": "1"}},
            {"opmode": {"value": "1"}}, {"opmode": {"operation": "write", "value": "2"}},
            {"customspeedrpm": {"operation": "write", "value": "1800", "error": "private"}},
            {**ack("opmode", 1), "status": "500"}, {**ack("customspeedrpm", 1800), "success": False},
            None, [], (302, "private"), (503, "private"), ValueError("private"),
            TimeoutError("private"), ApiTransportError("private"),
        ):
            for command in (MODE, RPM):
                with self.subTest(command=command, reply=reply):
                    before = state() if command == MODE else custom()
                    pump, session = client(login(), DEVICES, before, reply)
                    with self.assertRaises(api.IQPumpApiError) as caught:
                        if command == MODE:
                            await pump.set_opmode(SERIAL, "1")
                        else:
                            await pump.set_custom_rpm(SERIAL, 1800)
                    self.assertNotIn("private", str(caught.exception))
                    self.assertEqual(session.commands, [READ, command])

    async def test_bad_preflight_never_writes(self):
        for snapshot in (state("idle"), state(None), state(mode="unknown")):
            pump, session = client(login(), DEVICES, snapshot)
            with self.assertRaises(api.IQPumpApiError):
                await pump.set_opmode(SERIAL, "1")
            self.assertEqual(session.commands, [READ])
        pump, session = client(login(), DEVICES, custom("unknown"))
        with self.assertRaises(api.IQPumpApiError):
            await pump.set_custom_rpm(SERIAL, 1800)
        self.assertEqual(session.commands, [READ])

    async def test_already_at_target_skips_post(self):
        pump, session = client(login(), DEVICES, state(), custom())
        await pump.set_opmode(SERIAL, "2")
        await pump.set_custom_rpm(SERIAL, 1200)
        self.assertEqual(session.commands, [READ, READ])

    async def test_mode_requires_fresh_matching_setting_and_runstate(self):
        for after in (state(), state("off", "1"), state("?", "1"),
                      {"status": "500"}, TimeoutError()):
            pump, session = client(login(), DEVICES, state(), ack("opmode", 1), after)
            with self.assertRaises(api.IQPumpApiError):
                await pump.set_opmode(SERIAL, "1")
            self.assertEqual(session.commands, [READ, MODE, READ])

    async def test_start_and_stop_publish_only_verified_state(self):
        on = state("on", "1")
        pump, session = client(login(), DEVICES, state(), ack("opmode", 1), on,
                               on, ack("opmode", 2), state())
        self.assertEqual(await pump.set_opmode(SERIAL, "1"), on["alldata"])
        self.assertEqual(await pump.set_opmode(SERIAL, "2"), state()["alldata"])
        self.assertEqual(session.commands, [READ, MODE, READ, READ, MODE, READ])
        self.assertEqual(session.calls[3][2]["json"],
                         {"command": MODE, "user_id": "7", "params": "value=1"})
        self.assertEqual(session.calls[6][2]["json"]["params"], "value=2")

    async def test_rpm_never_changes_mode_or_exceeds_reported_limits(self):
        restrictive = custom()
        restrictive["alldata"]["globalrpmmax"] = "1600"
        for before in (state(mode="0"), state(), state(mode="7"), state(mode="???"), restrictive):
            pump, session = client(login(), DEVICES, before)
            with self.assertRaises(api.IQPumpApiError):
                await pump.set_custom_rpm(SERIAL, 1800)
            self.assertEqual(session.commands, [READ])

    async def test_service_mode_blocks_switch(self):
        pump, session = client(login(), DEVICES, state(mode="7"))
        with self.assertRaises(api.IQPumpApiError):
            await pump.set_opmode(SERIAL, "1")
        self.assertEqual(session.commands, [READ])

    async def test_write_echo_alone_cannot_confirm_speed(self):
        stale = custom()
        stale["alldata"].update(rpmtarget="1800", motordata={"speed": "1800"})
        pump, session = client(login(), DEVICES, custom(), ack("customspeedrpm", 1800), stale)
        with self.assertRaises(api.IQPumpApiError):
            await pump.set_custom_rpm(SERIAL, 1800)
        self.assertEqual(session.commands, [READ, RPM, READ])

    async def test_conflicting_echo_rejected(self):
        pump, session = client(login(), DEVICES, custom(), ack("customspeedrpm", 1900))
        with self.assertRaises(api.IQPumpApiError):
            await pump.set_custom_rpm(SERIAL, 1800)
        self.assertEqual(session.commands, [READ, RPM])

    async def test_concurrent_reads_cannot_interleave_write_verification(self):
        final = custom("1800")
        pump, session = client(login(), DEVICES, custom(), ack("customspeedrpm", 1800), final, final)
        changed, polled = await asyncio.gather(
            pump.set_custom_rpm(SERIAL, 1800), pump.get_alldata(SERIAL)
        )
        self.assertEqual(changed, final["alldata"])
        self.assertEqual(polled, changed)
        self.assertEqual(session.commands, [READ, RPM, READ, READ])
        self.assertEqual(session.calls[3][2]["json"],
                         {"user_id": "7", "command": RPM, "params": "value=1800"})


class AuthTests(unittest.IsolatedAsyncioTestCase):
    async def test_bad_login_or_discovery_never_reaches_control(self):
        for response in (
            {}, [], login(uid=None), login(uid=False), login(uid=" "),
            {**login(), "userPoolOAuth": {}}, {**login(), "authentication_token": None},
            {**login(), "error": "private"},
            {**login(), "status": 500}, {**login(), "success": False},
        ):
            pump, session = client(response)
            with self.assertRaises(api.IQPumpApiError):
                await pump.get_alldata(SERIAL)
            self.assertIsNone(pump._id_token)
            self.assertFalse(session.commands)

        for devices in (None, {}, [None], [{}], [{"device_type": "i2d"}]):
            pump, session = client(login(), devices)
            with self.assertRaises(api.IQPumpApiError):
                await pump.get_alldata(SERIAL)
            self.assertIsNone(pump._id_token)
            self.assertFalse(session.commands)

    async def test_rejected_refresh_falls_back_once_and_drops_old_tokens(self):
        pump, session = client(login(expired=True), DEVICES, state(), (401, {}),
                               login(refresh=None), DEVICES, state())
        await pump.get_alldata(SERIAL)
        await pump.get_alldata(SERIAL)
        auth = [kw["json"] for _, url, kw in session.calls if url == "login"]
        self.assertEqual(len(auth), 3)
        self.assertEqual(set(auth[1]), {"email", "password", "refresh_token", "api_key"})
        self.assertNotIn("refresh_token", auth[2])
        self.assertIsNone(pump._refresh_token)
        self.assertEqual(session.commands, [READ, READ])

    async def test_successful_refresh_keeps_only_same_account_session(self):
        pump, session = client(login(expired=True), DEVICES, state(), login(refresh=None), state())
        await pump.get_alldata(SERIAL)
        await pump.get_alldata(SERIAL)
        self.assertEqual(pump._refresh_token, "refresh-a")
        self.assertEqual(len(session.calls), 5)
        pump, session = client(login(expired=True), DEVICES, state(), login(uid=8))
        await pump.get_alldata(SERIAL)
        with self.assertRaises(api.IQPumpAuthError):
            await pump.get_alldata(SERIAL)
        self.assertIsNone(pump._id_token)
        self.assertEqual(session.commands, [READ])

    async def test_rejected_refresh_and_rejected_login_stop(self):
        pump, session = client(login(expired=True), DEVICES, state(), (401, {}), (401, {}))
        await pump.get_alldata(SERIAL)
        with self.assertRaises(api.IQPumpAuthError):
            await pump.get_alldata(SERIAL)
        self.assertIsNone(pump._id_token)
        self.assertIsNone(pump._refresh_token)
        self.assertEqual(len(session.calls), 5)

    async def test_revoked_unexpired_token_retries_read_once(self):
        for final in (state(), (401, {})):
            pump, session = client(login(), DEVICES, (401, {}), login(), DEVICES, final)
            if isinstance(final, tuple):
                with self.assertRaises(api.IQPumpAuthError):
                    await pump.get_alldata(SERIAL)
                self.assertIsNone(pump._id_token)
            else:
                self.assertEqual(await pump.get_alldata(SERIAL), final["alldata"])
            self.assertEqual(session.commands, [READ, READ])

    async def test_write_401_invalidates_without_replay(self):
        pump, session = client(login(), DEVICES, state(), (401, {}), login(), DEVICES, state())
        with self.assertRaises(api.IQPumpAuthError):
            await pump.set_opmode(SERIAL, "1")
        self.assertIsNone(pump._id_token)
        self.assertIsNone(pump._refresh_token)
        self.assertEqual(session.commands, [READ, MODE])
        await pump.get_alldata(SERIAL)
        self.assertEqual(session.commands, [READ, MODE, READ])

    async def test_readback_401_never_repeats_the_write(self):
        pump, session = client(login(), DEVICES, custom(), ack("customspeedrpm", 1800),
                               (401, {}), login(), DEVICES, custom("1800"))
        await pump.set_custom_rpm(SERIAL, 1800)
        self.assertEqual(session.commands, [READ, RPM, READ, READ])

    async def test_access_denied_invalidates_without_retry(self):
        pump, session = client(login(), {"devices": DEVICES}, state(), (403, "private"))
        with self.assertRaises(api.IQPumpAuthError):
            await pump.set_opmode(SERIAL, "1")
        self.assertIsNone(pump._id_token)
        self.assertEqual(session.commands, [READ, MODE])

    async def test_no_fallback_on_ambiguous_http_or_transport_errors(self):
        for error in ((429, "private"), TimeoutError("private")):
            pump, session = client(login(expired=True), DEVICES, state(), error)
            await pump.get_alldata(SERIAL)
            with self.assertRaises(api.IQPumpApiError):
                await pump.get_alldata(SERIAL)
            self.assertFalse(session.queue)
            self.assertEqual(len(session.calls), 4)

    async def test_runtime_account_serial_and_device_type_must_match(self):
        for responses in (
            (login(uid=8),), (login(), []), (login(), (401, {})),
            (login(), [{"device_type": "i2d", "serial_number": "other"}]),
            (login(), [{"device_type": "other", "serial_number": SERIAL}]),
        ):
            pump, session = client(*responses)
            with self.assertRaises(api.IQPumpAuthError):
                await pump.set_custom_rpm(SERIAL, 1800)
            self.assertIsNone(pump._id_token)
            self.assertFalse(session.commands)
