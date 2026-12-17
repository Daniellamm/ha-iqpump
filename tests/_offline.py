"""Tiny stand-ins for import-time HA types and the API transport.

Use only with unittest discovery in this directory. No HA, aiohttp or network.
"""

import asyncio
import base64
from collections import deque
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch


class ApiTransportError(Exception):
    pass


class AuthFailed(Exception):
    pass


class ServiceError(Exception):
    pass


class PollFailed(Exception):
    pass


class ConfigFlow:
    def __init_subclass__(cls, **kwargs):
        pass


class CoordinatorEntity:
    def __init__(self, coordinator):
        self.coordinator = coordinator


@dataclass(frozen=True)
class Description:
    key: str
    name: str
    native_unit_of_measurement: str
    state_class: str
    icon: str
    device_class: str | None = None


def _load():
    """Exercise the actual source against stubbed imports, never real sessions."""
    modules = {}

    def stub(path, **fields):
        if path not in modules:
            module = modules[path] = ModuleType(path)
            if "." in path:
                parent, name = path.rsplit(".", 1)
                setattr(stub(parent), name, module)
        vars(modules[path]).update(fields)
        return modules[path]

    stub("aiohttp", ClientError=ApiTransportError)
    stub("voluptuous", Schema=lambda x: x, Required=lambda x, **kw: x)
    stub("probatio", Required=lambda x: x, Optional=lambda x: x)
    stub("homeassistant.auth.permissions.const", POLICY_READ="read", POLICY_CONTROL="control")
    stub("homeassistant.helpers.entity_registry", async_get=lambda hass: hass.registry)
    stub("homeassistant.helpers.storage", Store=object)
    stub("homeassistant.components.http", StaticPathConfig=lambda *args: args)
    stub("homeassistant.components.frontend", add_extra_js_url=Mock())
    stub("homeassistant.components.websocket_api", websocket_command=lambda schema: lambda f: f,
         async_response=lambda f: f, async_register_command=Mock())
    stub("homeassistant.config_entries", ConfigFlow=ConfigFlow, OptionsFlow=object,
         ConfigEntry=object)
    stub("homeassistant.core", HomeAssistant=object, callback=lambda fn: fn)
    stub("homeassistant.const", CONF_EMAIL="email", CONF_PASSWORD="password",
         Platform=NS(SWITCH="switch", NUMBER="number", SENSOR="sensor", BUTTON="button"),
         UnitOfPower=NS(WATT="W"), UnitOfTemperature=NS(CELSIUS="C"),
         REVOLUTIONS_PER_MINUTE="rpm")
    stub("homeassistant.exceptions", ConfigEntryAuthFailed=AuthFailed,
         HomeAssistantError=ServiceError)
    stub("homeassistant.helpers.aiohttp_client", async_get_clientsession=lambda hass: hass.session)
    stub("homeassistant.helpers.update_coordinator", CoordinatorEntity=CoordinatorEntity,
         DataUpdateCoordinator=Mock, UpdateFailed=PollFailed)
    stub("homeassistant.helpers.entity_platform", AddEntitiesCallback=object)
    stub("homeassistant.helpers.device_registry", DeviceInfo=dict)
    stub("homeassistant.components.button", ButtonEntity=object)
    stub("homeassistant.components.switch", SwitchDeviceClass=NS(SWITCH="switch"),
         SwitchEntity=object)
    stub("homeassistant.components.number", NumberEntity=object, NumberMode=NS(SLIDER="slider"))
    stub("homeassistant.components.sensor", SensorEntity=object,
         SensorEntityDescription=Description, SensorStateClass=NS(MEASUREMENT="measurement"),
         SensorDeviceClass=NS(POWER="power", TEMPERATURE="temperature", TIMESTAMP="timestamp"))
    package = stub("_offline_components")
    package.__path__ = [str(Path(__file__).resolve().parents[1] / "custom_components")]
    with patch.dict(sys.modules, modules):
        path = "_offline_components.iqpump"
        component = import_module(path)
        for name in ("api", "config_flow", "switch", "sensor", "number", "button"):
            import_module(f"{path}.{name}")
        # No real endpoint or shared application key should reach even a mock call.
        api = component.api
        api.ZODIAC_API_KEY = "dummy"
        api._CONTROL_HEADERS = {"api_key": "dummy"}
        api.ZODIAC_LOGIN_URL = "login"
        api.IAQUALINK_DEVICES_URL = "discovery"
        api.IAQUALINK_CONTROL_URL = "control/{serial}"
        return component


component = _load()
api = component.api
SERIAL = "pump-a"
USER = {"email": "owner@example.invalid", "password": "dummy"}
DEVICES = [{"device_type": "i2d", "serial_number": SERIAL}]
READ = "/alldata/read"
MODE = "/opmode/write"
RPM = "/customspeedrpm/write"


def login(uid=7, *, expired=False, refresh="refresh-a"):
    payload = b'{"exp":0}' if expired else b'{"exp":4102444800}'
    encoded = base64.urlsafe_b64encode(payload).decode().rstrip("=")
    oauth = {"IdToken": f"fixture.{encoded}.fixture"}
    if refresh is not None:
        oauth["RefreshToken"] = refresh
    return {"id": uid, "userPoolOAuth": oauth, "authentication_token": "discovery-a"}


def state(run="off", mode="2", speed="1200"):
    return {"alldata": {"runstate": run, "opmode": mode, "customspeedrpm": speed}}


def custom(speed="1200"):
    return state("on", "1", speed)


def ack(field, value):
    return {field: {"operation": "write", "value": str(value)}}


class Response:
    def __init__(self, item):
        self.status, self.body = item if isinstance(item, tuple) else (200, item)

    async def __aenter__(self):
        await asyncio.sleep(0)  # Allow competing tasks to interleave.
        return self

    async def __aexit__(self, *args):
        return False

    async def json(self, **kwargs):
        if isinstance(self.body, BaseException):  # Includes asyncio.CancelledError.
            raise self.body
        return self.body


class Session:
    def __init__(self, *responses):
        self.queue = deque(responses)
        self.calls = []
        self.commands = []

    def _take(self, method, url, **kwargs):
        if not self.queue:
            raise AssertionError("Unexpected extra request")
        if kwargs.get("allow_redirects") is not False:
            raise AssertionError("Automatic redirects must be disabled")
        self.calls.append((method, url, kwargs))
        body = kwargs.get("json", {})
        if "command" in body:
            self.commands.append(body["command"])
        return Response(self.queue.popleft())

    def get(self, url, **kwargs):
        return self._take("GET", url, **kwargs)

    def post(self, url, **kwargs):
        return self._take("POST", url, **kwargs)


def client(*responses):
    session = Session(*responses)
    pump = api.IQPumpApiClient(session)
    pump.configure(USER["email"], USER["password"], SERIAL, "7")
    return pump, session


def entry_and_hass(*responses):
    entry = NS(entry_id="example", unique_id=SERIAL, data={**USER, "serial_number": SERIAL},
               options={"user_id": "7", "refresh_token": "old-refresh",
                        "id_token": "old-id", "authentication_token": "old-auth", "keep": 1})
    manager = Mock()
    manager.async_forward_entry_setups = AsyncMock()
    return entry, NS(session=Session(*responses), config_entries=manager, data={})
