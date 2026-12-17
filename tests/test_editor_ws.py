"""Validate the dashboard boundary with no HA instance or real pump."""

import asyncio
from copy import deepcopy
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch

from _offline import component, SERIAL

ws = component.editor_ws
SENSOR = "sensor.fixture_schedule"
POWER = "switch.fixture_power"
OLD = "Y080011002500YYYYYYYMornings "
ROWS = [{"name": "Day", "enabled": True, "start": "08:00", "stop": "10:00",
         "rpm": 2500, "days": ["Mon"]}]


class ScheduleAccess(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.entry = NS(platform="iqpump", disabled=False,
                        unique_id=f"{SERIAL}_schedule", config_entry_id="entry")
        self.switch = NS(config_entry_id="entry", disabled=False)
        self.permissions = {(SENSOR, "read"), (POWER, "control")}
        self.user = NS(id="user", permissions=NS(check_entity=lambda *p: p in self.permissions))
        self.connection = NS(user=self.user, send_error=Mock(), send_result=Mock())
        self.history = []
        self.store = NS(async_load=AsyncMock(side_effect=lambda: deepcopy(self.history)),
                        async_save=AsyncMock(side_effect=self.save))
        self.enterContext(patch.object(ws, "_store", return_value=self.store))
        self.client = NS(
            get_editor=AsyncMock(return_value={"revision": "v1", "programs": []}),
            review_schedule=AsyncMock(),
            save_schedule=AsyncMock(side_effect=self.write),
        )
        self.coord = NS(async_request_refresh=AsyncMock())
        self.registry = NS(
            async_get={SENSOR: self.entry, POWER: self.switch}.get,
            async_get_entity_id=Mock(return_value=POWER),
        )
        self.hass = NS(
            registry=self.registry, states={POWER: object()}, async_create_task=asyncio.create_task,
            data={"iqpump": {"entry": {"client": self.client, "serial": SERIAL,
                                         "coordinator": self.coord}}},
        )
        self.writes = 0

    def save(self, rows):
        self.history = deepcopy(rows)

    async def write(self, serial, revision, programs, backup):
        await backup(OLD)
        self.assertEqual(self.history[0]["value"], OLD)
        self.writes += 1
        return {"verified": True}

    async def call(self, action, **params):
        msg = {"id": 1, "type": "iqpump/schedule/" + action, "entity_id": SENSOR}
        if action != "get":
            msg.update(revision="v1", programs=deepcopy(ROWS))
        return await ws._process(self.hass, self.connection, {**msg, **params})

    async def test_no_access_without_read_and_control_on_matched_device(self):
        for permission in self.permissions.copy():
            self.permissions.remove(permission)
            for action in ("get", "review", "save"):
                with self.assertRaises(PermissionError):
                    await self.call(action)
            self.permissions.add(permission)
        for obj, key, value in [
            (self.entry, "platform", "test"), (self.entry, "unique_id", "unrelated"),
            (self.switch, "config_entry_id", "other"), (self.switch, "disabled", True),
        ]:
            with patch.object(obj, key, value), self.assertRaises(PermissionError):
                await self.call("get")
        self.client.get_editor.assert_not_called()
        self.client.review_schedule.assert_not_called()
        self.client.save_schedule.assert_not_called()
        self.registry.async_get_entity_id.assert_called_with("switch", "iqpump", f"{SERIAL}_pump_power")

    async def test_review_is_read_only_and_confirmation_bound_to_exact_changes(self):
        for change in ({"revision": "v2"}, {"programs": [{**ROWS[0], "rpm": 2400}]}):
            token = await self.call("review")
            with self.assertRaises(ValueError):
                await self.call("save", **token, **change)
            with self.assertRaises(ValueError):
                await self.call("save", **token)
        self.client.save_schedule.assert_not_called()
        self.assertFalse(self.history)

    async def test_confirmation_is_single_use_and_bound_to_user(self):
        token = await self.call("review")
        self.user.id = "someone_else"
        with self.assertRaises(ValueError):
            await self.call("save", **token)
        self.user.id = "user"
        self.assertEqual(await self.call("save", **token), {"verified": True})
        with self.assertRaises(ValueError):
            await self.call("save", **token)
        self.assertEqual(self.writes, 1)
        self.assertEqual(set(self.history[0]), {"at", "value"})
        draft = await self.call("get", backup=True)
        self.assertEqual(draft["programs"][0]["name"], "Mornings ")
        self.assertTrue(draft["backup_available"])
        self.assertEqual(draft["revision"], "v1")
        self.assertEqual(self.writes, 1)

    async def test_expired_review_and_permission_revocation(self):
        with patch.object(ws, "time", NS(monotonic=lambda: 0)):
            token = await self.call("review")
        with patch.object(ws, "time", NS(monotonic=lambda: 181)), self.assertRaises(ValueError):
            await self.call("save", **token)
        token = await self.call("review")
        self.permissions.clear()
        with self.assertRaises(PermissionError):
            await self.call("save", **token)
        self.client.save_schedule.assert_not_called()

    async def test_silent_disk_failure_blocks_write_and_does_not_falsely_confirm(self):
        self.store.async_save.side_effect = None
        with self.assertRaisesRegex(ValueError, "local backup"):
            await self.call("save", **await self.call("review"))
        self.assertEqual(self.writes, 0)

    async def test_storage_keeps_ten_snapshots(self):
        for i in range(12):
            await ws._preserve(self.hass, "entry", f"{OLD}{i}")
        self.assertEqual(len(self.history), 10)
        self.assertEqual(self.history[0]["value"], OLD + "11")
        self.assertEqual(self.history[-1]["value"], OLD + "2")

    async def test_unexpected_error_never_echoes_sensitive_data(self):
        self.client.get_editor.side_effect = RuntimeError("do-not-display")
        await ws._dispatch(self.hass, self.connection, {
            "id": 1, "type": "iqpump/schedule/get", "entity_id": SENSOR
        })
        self.connection.send_error.assert_called_once()
        self.assertNotIn("do-not-display", repr(self.connection.send_error.call_args))
        self.connection.send_result.assert_not_called()
