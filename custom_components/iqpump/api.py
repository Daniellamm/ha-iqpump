"""Zodiac / iAqualink API client for the iQPUMP01 (i2d) integration."""

from __future__ import annotations

import asyncio
import base64
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from enum import Enum
import json
import math
import time
from typing import Any

import aiohttp

from .const import (
    ALLDATA_CUSTOM_RPM,
    ALLDATA_MOTOR_RPM,
    ALLDATA_MOTOR_TEMP,
    ALLDATA_MOTOR_WATTS,
    ALLDATA_OPMODE,
    ALLDATA_RPM_TARGET,
    ALLDATA_RUNSTATE,
    CONF_SERIAL,
    IAQUALINK_CONTROL_URL,
    IAQUALINK_DEVICES_URL,
    OPMODE_CUSTOM,
    OPMODE_SCHEDULE,
    OPMODE_STOP,
    PUMP_RPM_MAX,
    PUMP_RPM_MIN,
    SUPPORTED_DEVICE_TYPE,
    TOKEN_REFRESH_BUFFER,
    ZODIAC_API_KEY,
    ZODIAC_LOGIN_URL,
)
from .schedule import Program, evaluate_schedule, parse_schedule
from .schedule_edit import editor_snapshot, validate_draft

SCHEDULE_INTERVAL = 15 * 60


_CONTROL_HEADERS = {
    "api_key": ZODIAC_API_KEY,
    "user-agent": "okhttp/3.14.7",
    "Content-Type": "application/json",
}


class _Stage(Enum):
    """Only these fixed labels can enter request diagnostics."""

    LOGIN = "login"
    REFRESH = "session refresh"
    DISCOVERY = "pump discovery"
    STATUS = "pump status read"
    SCHEDULE = "schedule read"
    WRITE = "control request"


class IQPumpAuthError(Exception):
    """Authentication or device access requires attention."""


class _Unauthorized(IQPumpAuthError):
    """Only an HTTP 401 permits bounded session recovery."""


class IQPumpApiError(Exception):
    """Transport, protocol or command verification failure."""


class IQPumpNoDeviceError(Exception):
    """No supported device was found on this account."""


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def account_id(value: Any) -> str:
    """Normalize the existing API's integer/string ID without coercing nulls."""
    if type(value) is int or (_text(value) and value == value.strip()):
        return str(value)
    raise IQPumpApiError("Missing or invalid account identifier")


def measurement(value: Any) -> float | None:
    """Never publish a placeholder, boolean or non-finite number."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        number = float(value)
    except (ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _validate_envelope(data: Any) -> None:
    """Check failure markers before trusting either state or an echoed setting."""
    if not isinstance(data, dict) or not data:
        raise IQPumpApiError("Rejected or unrecognized pump response")
    if any(data.get(k) is not None for k in ("error", "errors")):
        raise IQPumpApiError("Pump reported a failure")
    if "success" in data and data["success"] is not True:
        raise IQPumpApiError("Pump reported an unsuccessful operation")
    # A body status is optional. Treat unfamiliar codes conservatively.
    if "status" in data:
        code = data["status"]
        if type(code) not in (str, int) or str(code) != "200":
            raise IQPumpApiError("Pump returned an unsuccessful or unknown status")


def _state(data: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(data.get("alldata"), dict) or not data["alldata"]:
        raise IQPumpApiError("Missing pump state")
    state = dict(data["alldata"])
    if {"error", "errors", "success", "status"} & state.keys():
        _validate_envelope(state)
    motor = state.pop("motordata", {})
    if not isinstance(motor, dict):
        raise IQPumpApiError("Invalid motor data")
    if {"error", "errors", "success"} & motor.keys():
        _validate_envelope(motor)
    for key, value in motor.items():
        state[f"motordata_{key}"] = value
    if not state.keys() & {
        ALLDATA_RUNSTATE, ALLDATA_OPMODE, ALLDATA_CUSTOM_RPM, ALLDATA_RPM_TARGET,
        ALLDATA_MOTOR_RPM, ALLDATA_MOTOR_WATTS, ALLDATA_MOTOR_TEMP,
    }:
        raise IQPumpApiError("No recognized pump fields")
    return state


class IQPumpApiClient:
    """One serialized session per entry. Credentials and tokens stay separate."""

    def __init__(self, session: aiohttp.ClientSession) -> None:
        self._session = session
        self._lock = asyncio.Lock()
        self._email = ""
        self._password = ""
        self._serial: str | None = None
        self.user_id: str | None = None
        self._programs: tuple[Program, ...] = ()
        self._schedule_due = 0.0
        self.schedule: dict[str, Any] = {"read_status": "pending"}
        self._clear_session()

    def _clear_session(self) -> None:
        # Preserve the entry's identity pin even if its credentials are revoked.
        self._id_token: str | None = None
        self._refresh_token: str | None = None
        self._auth_token: str | None = None

    @staticmethod
    def _token_expires_soon(token: str, buffer_secs: int = TOKEN_REFRESH_BUFFER) -> bool:
        """Use JWT expiry only as a refresh hint, never as proof of identity."""
        try:
            payload = token.split(".")[1]
            claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
            expiry = measurement(claims["exp"])
            return expiry is None or expiry - time.time() <= buffer_secs
        except (ValueError, IndexError, TypeError, KeyError):
            return True

    async def _request(self, method, url: str, *, stage: _Stage, **kwargs: Any) -> Any:
        started = time.monotonic()

        def failure(reason: str) -> str:
            # Never interpolate a URL, payload, header, device ID or exception text.
            elapsed = round((time.monotonic() - started) * 1000)
            return f"iAquaLink {stage.value}: {reason} ({elapsed} ms)"

        try:
            async with method(
                url, **kwargs, raise_for_status=False, allow_redirects=False
            ) as resp:
                if resp.status == 401:
                    self._clear_session()
                    raise _Unauthorized(failure("HTTP 401"))
                if resp.status == 403:
                    self._clear_session()
                    raise IQPumpAuthError(failure("HTTP 403"))
                if resp.status != 200:
                    raise IQPumpApiError(failure(f"HTTP {resp.status}"))
                return await resp.json(content_type=None)
        except TimeoutError:
            raise IQPumpApiError(failure("timeout")) from None
        except aiohttp.ClientError:
            raise IQPumpApiError(failure("transport error")) from None
        except (ValueError, LookupError):
            raise IQPumpApiError(failure("unreadable response")) from None

    async def login(self, email: str, password: str) -> None:
        """Start a fresh discovery session, retaining no previous refresh token."""
        self._email, self._password = email, password
        await self._authenticate(refresh=False)

    async def _authenticate(self, *, refresh: bool) -> None:
        previous = self._refresh_token if refresh else None
        self._clear_session()
        payload = {
            "api_key": ZODIAC_API_KEY,
            "email": self._email,
            "password": self._password,
        }
        if previous:
            payload["refresh_token"] = previous
        data = await self._request(
            self._session.post,
            ZODIAC_LOGIN_URL,
            stage=_Stage.REFRESH if previous else _Stage.LOGIN,
            json=payload,
        )
        _validate_envelope(data)
        oauth = data.get("userPoolOAuth")
        if not isinstance(oauth, dict) or not _text(oauth.get("IdToken")):
            raise IQPumpApiError("Missing login token")
        user_id = account_id(data.get("id"))
        if self.user_id is not None and user_id != self.user_id:
            raise IQPumpAuthError("The account does not match this entry")
        auth = data.get("authentication_token")
        if not previous and not _text(auth):
            raise IQPumpApiError("Missing discovery token")
        replacement = oauth.get("RefreshToken")
        if replacement is not None and not _text(replacement):
            raise IQPumpApiError("Invalid refresh token")
        self.user_id = user_id
        self._id_token = oauth["IdToken"]
        self._refresh_token = replacement or previous
        self._auth_token = auth if _text(auth) else None

    async def get_devices(self) -> list[dict[str, Any]]:
        """Return supported devices visible to a freshly authenticated account."""
        if not self._auth_token or not self.user_id:
            raise IQPumpApiError("Missing discovery credentials")
        devices = await self._request(
            self._session.get,
            IAQUALINK_DEVICES_URL,
            stage=_Stage.DISCOVERY,
            params={
                "api_key": ZODIAC_API_KEY,
                "authentication_token": self._auth_token,
                "user_id": self.user_id,
            },
        )
        if isinstance(devices, dict):
            _validate_envelope(devices)
            devices = devices.get("devices")
        if not isinstance(devices, list) or not all(isinstance(d, dict) for d in devices):
            raise IQPumpApiError("Invalid device list")
        if devices and not any(_text(d.get("device_type")) for d in devices):
            raise IQPumpApiError("Unrecognized device list")
        pumps = [d for d in devices if d.get("device_type") == SUPPORTED_DEVICE_TYPE]
        if any(not _text(d.get(CONF_SERIAL)) for d in pumps):
            raise IQPumpApiError("Invalid pump identifier")
        if not pumps:
            raise IQPumpNoDeviceError("No supported pump on this account")
        return pumps

    def configure(self, email: str, password: str, serial: str, expected_id: str | None) -> None:
        """Bind a new runtime client to one entry before its first poll."""
        self._email, self._password = email, password
        self._serial, self.user_id = serial, expected_id
        self._programs = ()
        self._schedule_due = 0.0
        self.schedule = {"read_status": "pending"}
        self._clear_session()

    async def _ensure_authenticated(self, serial: str) -> None:
        if not self._serial or self._serial != serial:
            raise IQPumpAuthError("Pump does not match this entry")
        if self._id_token and not self._token_expires_soon(self._id_token):
            return
        if self._refresh_token:
            try:
                await self._authenticate(refresh=True)
                return
            except _Unauthorized:
                pass  # One full login, never another refresh of a rejected token.
        try:
            await self.login(self._email, self._password)
            devices = await self.get_devices()
            if not any(device[CONF_SERIAL] == serial for device in devices):
                raise IQPumpAuthError("Account cannot access the configured pump")
        except IQPumpNoDeviceError:
            self._clear_session()
            raise IQPumpAuthError("Account cannot access the configured pump") from None
        except (Exception, asyncio.CancelledError):
            # A cancelled or failed discovery must never leave a usable session.
            self._clear_session()
            raise

    async def _control(
        self, serial: str, command: str, value: str | None = None
    ) -> dict[str, Any]:
        body = {"user_id": self.user_id, "command": command}
        if value is not None:
            body["params"] = f"value={value}"
        response = await self._request(
            self._session.post,
            IAQUALINK_CONTROL_URL.format(serial=serial),
            stage={
                "/alldata/read": _Stage.STATUS,
                "/schedule/read": _Stage.SCHEDULE,
            }.get(command, _Stage.WRITE),
            headers={**_CONTROL_HEADERS, "Authorization": self._id_token},
            json=body,
        )
        try:
            _validate_envelope(response)
        except IQPumpApiError:
            # Distinguish a rejected device reply from an HTTP-level error.
            # The envelope was already rejected by the existing validation.
            if (
                command == "/alldata/read"
                and isinstance(response, dict)
                and response.get("status") in (500, "500")
            ):
                raise IQPumpApiError(
                    "iAquaLink pump status read: HTTP 200 with application status 500"
                ) from None
            raise
        return response

    async def _read(self, serial: str) -> dict[str, Any]:
        await self._ensure_authenticated(serial)
        try:
            response = await self._control(serial, "/alldata/read")
        except _Unauthorized:
            # A fresh login and one read retry are safe. No write enters this block.
            await self._ensure_authenticated(serial)
            response = await self._control(serial, "/alldata/read")
        return _state(response)

    async def _read_programs(self, serial: str) -> tuple[str, tuple[Program, ...]]:
        """Read a complete list from this authenticated pump, never a partial list."""
        async with asyncio.timeout(8):
            response = await self._control(serial, "/schedule/read")
        result = response.get("schedule")
        _validate_envelope(result)
        if result.get("operation") != "read":
            raise IQPumpApiError("Unexpected schedule operation")
        value = result.get("value")
        return value, parse_schedule(value)

    def _invalidate_schedule(self) -> None:
        self._programs = ()
        self.schedule = {"read_status": "read_failed"}
        self._schedule_due = 0.0

    async def _update_schedule(self, serial: str, zone: object) -> None:
        """Read programs sparingly, inside the same authenticated polling lock.

        A failed optional read invalidates the entire schedule, leaving the
        successful motor poll intact. Never retry or cache a raw response.
        """
        if time.monotonic() >= self._schedule_due:
            self._invalidate_schedule()
            try:
                _, self._programs = await self._read_programs(serial)
            except (IQPumpApiError, IQPumpAuthError, TimeoutError):
                # A real session rejection clears the session in _request.
                # The next ordinary poll retains its normal reauth path.
                pass
            except ValueError:
                self.schedule = {"read_status": "unsupported_format"}
            else:
                self.schedule = {
                    "read_status": "ok",
                    "fetched_at": datetime.now(UTC).isoformat(),
                }
            self._schedule_due = time.monotonic() + SCHEDULE_INTERVAL

        if self._programs:
            # ZoneInfo may load a timezone file. Keep that off HA's event loop.
            view = await asyncio.to_thread(
                evaluate_schedule, self._programs, datetime.now(UTC),
                zone if isinstance(zone, str) else None,
            )
            self.schedule = {
                "read_status": "ok",
                "fetched_at": self.schedule["fetched_at"],
                "timezone": zone if view["time_status"] != "timezone_unknown" else None,
                **view,
            }

    async def get_alldata(self, serial: str, *, with_schedule: bool = False) -> dict[str, Any]:
        async with self._lock:
            snapshot = await self._read(serial)
            if with_schedule:
                await self._update_schedule(serial, snapshot.get("timezone"))
            return snapshot

    async def get_editor(self, serial: str) -> dict:
        """Start a new draft from a fresh read, independent of the 15-minute cache."""
        async with self._lock:
            state = await self._read(serial)
            _, programs = await self._read_programs(serial)
            return editor_snapshot(state, programs)

    async def review_schedule(self, serial: str, revision: str, rows: list[dict]) -> None:
        """Validate a draft against the latest controller data without writing."""
        async with self._lock:
            state = await self._read(serial)
            _, original = await self._read_programs(serial)
            validate_draft(state, original, revision, rows)

    async def save_schedule(
        self,
        serial: str,
        revision: str,
        rows: list[dict],
        backup: Callable[[str], Awaitable[None]],
    ) -> dict:
        """Replace the full list once. Fail closed on any uncertain acknowledgement."""
        async with self._lock:
            state = await self._read(serial)
            old, original = await self._read_programs(serial)
            proposed = validate_draft(state, original, revision, rows)
            await backup(old)
            self._invalidate_schedule()
            try:
                async with asyncio.timeout(12):
                    reply = await self._control(serial, "/schedule/write", proposed)
                ack = reply.get("schedule")
                _validate_envelope(ack)
                if ack.get("operation") != "write" or ack.get("value") != proposed:
                    raise IQPumpApiError("Unrecognized schedule acknowledgement")
                _, confirmed = await self._read_programs(serial)
                if confirmed != parse_schedule(proposed):
                    raise IQPumpApiError("Schedule readback did not match")
            except (IQPumpApiError, IQPumpAuthError, ValueError, TimeoutError) as exc:
                raise IQPumpApiError(
                    "Schedule change unconfirmed. Check iAquaLink before making another change."
                ) from exc
            # Only the independently read programs can populate the cache.
            self._programs = confirmed
            self._schedule_due = time.monotonic() + SCHEDULE_INTERVAL
            self.schedule = {"read_status": "ok", "fetched_at": datetime.now(UTC).isoformat()}
            await self._update_schedule(serial, state.get("timezone"))
            return {"verified": True}

    async def _set_verified(
        self, serial: str, command: str, field: str, value: str,
        required_runstate: str | None = None,
    ) -> dict[str, Any]:
        """Serialize a state change and verify its result with a separate read."""
        async with self._lock:
            before = await self._read(serial)
            if before.get(ALLDATA_RUNSTATE) not in ("on", "off"):
                raise IQPumpApiError("Cannot confirm current pump state")
            if field == ALLDATA_OPMODE:
                if before.get(field) not in (OPMODE_CUSTOM, OPMODE_STOP, OPMODE_SCHEDULE):
                    raise IQPumpApiError("Unknown operating mode")
            else:
                if before.get(ALLDATA_OPMODE) != OPMODE_CUSTOM:
                    raise IQPumpApiError("Speed adjustments require custom mode")
                if not _valid_rpm(before.get(field)):
                    raise IQPumpApiError("Unknown speed setting")
                lower = measurement(before.get("globalrpmmin", PUMP_RPM_MIN))
                upper = measurement(before.get("globalrpmmax", PUMP_RPM_MAX))
                if lower is None or upper is None or not lower <= int(value) <= upper:
                    raise IQPumpApiError("Speed outside the reported pump limits")
            if str(before[field]) == value:
                if required_runstate and before[ALLDATA_RUNSTATE] != required_runstate:
                    raise IQPumpApiError("Mode and run state disagree")
                return before  # Already at target. Do not issue a redundant write.

            reply = await self._control(serial, command, value)
            # i2d echoes the field as {operation: "write", value: "<n>"}.
            # An HTTP status or matching post-state alone cannot confirm acceptance.
            ack = reply.get(field)
            _validate_envelope(ack)
            if ack.get("operation") != "write" or str(ack.get("value")) != value:
                raise IQPumpApiError("Pump did not acknowledge the requested setting")
            if "alldata" in reply:
                echo = _state(reply)
                if field in echo and str(echo[field]) != value:
                    raise IQPumpApiError("Pump response conflicts with the requested setting")
                if ALLDATA_RUNSTATE in echo and echo[ALLDATA_RUNSTATE] not in ("on", "off"):
                    raise IQPumpApiError("Unknown reported run state")
            after = await self._read(serial)
            if (
                str(after.get(field)) != value
                or after.get(ALLDATA_RUNSTATE) not in ("on", "off")
                or (required_runstate and after[ALLDATA_RUNSTATE] != required_runstate)
                or (field == ALLDATA_CUSTOM_RPM and after.get(ALLDATA_OPMODE) != OPMODE_CUSTOM)
            ):
                raise IQPumpApiError("Pump change could not be confirmed")
            return after

    async def set_opmode(self, serial: str, value: str) -> dict[str, Any]:
        if value not in (OPMODE_CUSTOM, OPMODE_STOP):
            raise IQPumpApiError("Unsupported switch mode")
        return await self._set_verified(
            serial, "/opmode/write", ALLDATA_OPMODE, value,
            "on" if value == OPMODE_CUSTOM else "off",
        )

    async def return_to_schedule(self, serial: str) -> dict[str, Any]:
        """Request Auto explicitly. A scheduled pump can be running or idle."""
        return await self._set_verified(
            serial, "/opmode/write", ALLDATA_OPMODE, OPMODE_SCHEDULE
        )

    async def set_custom_rpm(self, serial: str, rpm: int) -> dict[str, Any]:
        if type(rpm) is not int or not PUMP_RPM_MIN <= rpm <= PUMP_RPM_MAX:
            raise IQPumpApiError("Invalid speed setting")
        return await self._set_verified(
            serial, "/customspeedrpm/write", ALLDATA_CUSTOM_RPM, str(rpm)
        )


def _valid_rpm(value: Any) -> bool:
    return (
        (type(value) is int or isinstance(value, str) and value.isascii() and value.isdigit())
        and len(str(value)) <= 4
        and PUMP_RPM_MIN <= int(value) <= PUMP_RPM_MAX
    )
