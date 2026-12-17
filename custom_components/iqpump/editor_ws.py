"""Dashboard schedule editor. Resolve the pump and enforce permissions on the server."""

from __future__ import annotations

from datetime import UTC, datetime
import hashlib
import json
from pathlib import Path
import secrets
import time

try:
    import probatio as vol
except ImportError:  # Older Core versions
    import voluptuous as vol

from homeassistant.auth.permissions.const import POLICY_CONTROL, POLICY_READ
from homeassistant.components import frontend, websocket_api
from homeassistant.components.http import StaticPathConfig
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store

from .api import IQPumpApiError, IQPumpAuthError
from .const import DOMAIN
from .schedule import parse_schedule
from .schedule_edit import program_rows

_EDITOR = "/iqpump-static/schedule-editor-1.2.0.js"
_DRAFT = {
    vol.Required("entity_id"): str,
    vol.Required("revision"): str,
    vol.Required("programs"): list,
}


async def register_editor(hass):
    """Serve only this integration's local card, without a remote script dependency."""
    js = Path(__file__).with_name("schedule-editor.js")
    await hass.http.async_register_static_paths([StaticPathConfig(_EDITOR, str(js), False)])
    frontend.add_extra_js_url(hass, _EDITOR)
    for command in (get_schedule, review_schedule, save_schedule):
        websocket_api.async_register_command(hass, command)


def _resolve(hass, connection, entity_id):
    """The caller cannot choose a serial, config entry, entity to authorize, or URL."""
    registry = er.async_get(hass)
    sensor = registry.async_get(entity_id)
    if not sensor or sensor.platform != DOMAIN or sensor.disabled:
        raise PermissionError
    data = hass.data.get(DOMAIN, {}).get(sensor.config_entry_id)
    if not data or sensor.unique_id != f"{data['serial']}_schedule":
        raise PermissionError
    switch_id = registry.async_get_entity_id("switch", DOMAIN, f"{data['serial']}_pump_power")
    switch = registry.async_get(switch_id) if switch_id else None
    allowed = connection.user.permissions.check_entity
    if (
        not switch or switch.disabled or switch.config_entry_id != sensor.config_entry_id
        or not allowed(entity_id, POLICY_READ) or not allowed(switch_id, POLICY_CONTROL)
        or not hass.states.get(switch_id)
    ):
        raise PermissionError
    return sensor.config_entry_id, data


def _store(hass, entry_id):
    return Store(hass, 1, f"iqpump.schedule.{entry_id}", private=True, atomic_writes=True)


async def _preserve(hass, entry_id, old):
    """Do not send any device write unless we can read the saved copy back."""
    store = _store(hass, entry_id)
    history = await store.async_load() or []
    if not isinstance(history, list):
        raise ValueError("The local backup history could not be read.")
    saved = [{"at": datetime.now(UTC).isoformat(), "value": old}, *history[:9]]
    await store.async_save(saved)
    # Core can log a storage error without raising it.
    if await _store(hass, entry_id).async_load() != saved:
        raise ValueError("Could not verify the local backup. No command was sent.")


def _digest(msg):
    """Bind confirmation to the exact draft and source, including program order."""
    payload = [msg["entity_id"], msg["revision"], msg["programs"]]
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).digest()


async def _process(hass, connection, msg):
    entity_id = msg["entity_id"]
    entry_id, data = _resolve(hass, connection, entity_id)
    client = data["client"]
    serial = data["serial"]
    user = connection.user.id
    approvals = data.setdefault("schedule_reviews", {})
    if msg["type"] == "iqpump/schedule/get":
        approvals.pop(user, None)
        view = await client.get_editor(serial)
        history = await _store(hass, entry_id).async_load()
        view["backup_available"] = bool(history)
        if msg.get("backup"):
            if not history:
                raise ValueError("There is no local backup yet.")
            view["programs"] = program_rows(parse_schedule(history[0]["value"]))
        return view

    revision, programs = msg["revision"], msg["programs"]
    if msg["type"] == "iqpump/schedule/review":
        approvals.pop(user, None)
        await client.review_schedule(serial, revision, programs)
        token = secrets.token_urlsafe(24)
        approvals[user] = (time.monotonic() + 180, _digest(msg), token)
        return {"confirmation": token}

    pending = approvals.pop(user, None)
    if (
        msg["type"] != "iqpump/schedule/save" or not pending
        or time.monotonic() >= pending[0] or _digest(msg) != pending[1]
        or not secrets.compare_digest(msg["confirmation"].encode(), pending[2].encode())
    ):
        raise ValueError("The review expired or the draft changed. Review it again.")

    async def backup(old):
        await _preserve(hass, entry_id, old)
        if _resolve(hass, connection, entity_id)[1] is not data:
            raise PermissionError

    try:
        result = await client.save_schedule(serial, revision, programs, backup)
    finally:
        # Refresh controller state even after an uncertain write. No write retry.
        hass.async_create_task(data["coordinator"].async_request_refresh())
    return result


async def _dispatch(hass, connection, msg):
    try:
        result = await _process(hass, connection, msg)
    except PermissionError:
        connection.send_error(msg["id"], "unauthorized", "Pump control permission is required.")
    except ValueError as error:
        connection.send_error(msg["id"], "invalid_schedule", str(error))
    except (IQPumpApiError, IQPumpAuthError, TimeoutError, OSError):
        connection.send_error(
            msg["id"], "unconfirmed",
            "Unable to verify the pump schedule. Check iAquaLink before trying again.",
        )
    except Exception:
        # Avoid logging a command message containing the owner's programs or review token.
        connection.send_error(msg["id"], "unavailable", "Schedule unavailable. Check iAquaLink.")
    else:
        connection.send_result(msg["id"], result)


@websocket_api.websocket_command({
    "type": "iqpump/schedule/get", vol.Required("entity_id"): str, vol.Optional("backup"): bool
})
@websocket_api.async_response
async def get_schedule(hass, connection, msg):
    """Open the current schedule or load a backup as an unsaved draft."""
    await _dispatch(hass, connection, msg)


@websocket_api.websocket_command({"type": "iqpump/schedule/review", **_DRAFT})
@websocket_api.async_response
async def review_schedule(hass, connection, msg):
    """Validate the owner's draft before showing confirmation."""
    await _dispatch(hass, connection, msg)


@websocket_api.websocket_command({
    "type": "iqpump/schedule/save", **_DRAFT, vol.Required("confirmation"): str
})
@websocket_api.async_response
async def save_schedule(hass, connection, msg):
    """Apply a previously reviewed draft once."""
    await _dispatch(hass, connection, msg)
