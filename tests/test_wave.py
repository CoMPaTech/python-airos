"""Tests for Wave (60 GHz) devices, e.g. Wave Nano."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

from collections.abc import AsyncGenerator, Callable
import copy
from dataclasses import dataclass, field
import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import aiohttp
from aiohttp import web
import pytest

from airos.data import DerivedWirelessMode, DerivedWirelessRole, NetRole, WaveData
import airos.exceptions
from airos.helpers import async_get_firmware_data
from airos.wave import (
    AirOSWave,
    _is_upgrade,
    async_is_wave,
    async_wave_update_check,
    normalize_wave_status,
)

Handler = Callable[[web.Request], web.StreamResponse]


def reply(
    status: int = 200,
    payload: Any = None,
    body: str = "",
    headers: dict[str, str] | None = None,
) -> Handler:
    """Build a canned response handler."""

    def _handler(_request: web.Request) -> web.StreamResponse:
        text = json.dumps(payload) if payload is not None else body
        return web.Response(status=status, text=text, headers=headers)

    return _handler


@dataclass
class FakeDevice:
    """Minimal fake Wave HTTP endpoint (same approach as test_http_flows)."""

    url: str = "http://device.local"
    socket_path: str = ""
    routes: dict[tuple[str, str], Handler] = field(default_factory=dict)
    sent: dict[tuple[str, str], list[tuple[dict[str, str], str]]] = field(
        default_factory=dict
    )

    def on(self, method: str, path: str, handler: Handler) -> None:
        """Register a handler for method + path."""
        self.routes[(method, path)] = handler

    def last(self, method: str, path: str) -> tuple[dict[str, str], str]:
        """Return (headers, body) of the single request on method + path."""
        calls = self.sent.get((method, path), [])
        assert len(calls) == 1, calls
        return calls[0]

    async def handle(self, request: web.Request) -> web.StreamResponse:
        """Dispatch an incoming request."""
        key = (request.method, request.path)
        self.sent.setdefault(key, []).append(
            (dict(request.headers), await request.text())
        )
        handler = self.routes.get(key)
        return web.Response(status=404) if handler is None else handler(request)


@pytest.fixture(autouse=True)
def _allow_local_sockets() -> None:
    """Undo pytest-socket restrictions (e.g. Home Assistant's test plugin)."""
    try:
        import pytest_socket  # noqa: PLC0415  # pylint: disable=import-outside-toplevel
    except ImportError:
        return
    pytest_socket.enable_socket()
    remove = getattr(pytest_socket, "_remove_restrictions", None)
    if remove is not None:
        remove()


@pytest.fixture
async def device(tmp_path: Path) -> AsyncGenerator[FakeDevice]:
    """Run a fake device on a unix socket (TCP may be blocked by pytest-socket)."""
    fake = FakeDevice(socket_path=str(tmp_path / "dev.sock"))
    app = web.Application()
    app.router.add_route("*", "/{tail:.*}", fake.handle)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.UnixSite(runner, fake.socket_path).start()
    yield fake
    await runner.cleanup()


@pytest.fixture
async def session(device: FakeDevice) -> AsyncGenerator[aiohttp.ClientSession]:
    """Client session routed to the fake device."""
    connector = aiohttp.UnixConnector(path=device.socket_path)
    async with aiohttp.ClientSession(connector=connector) as client:
        yield client


FIXTURES = Path(__file__).parent.parent / "fixtures"
API = "/api/v1.0"


def _raw() -> dict[str, Any]:
    """Raw Wave Nano state (AP, PTP) as returned by raw_status()."""
    return json.loads(
        (FIXTURES / "userdata" / "wave_nano_ap-ptp.json").read_text(encoding="utf-8")
    )


def _serve(fake: FakeDevice, raw: dict[str, Any], token: str = "tok1") -> None:
    """Register a working Wave login and the status endpoints."""
    fake.on(
        "POST",
        f"{API}/user/login",
        reply(
            payload={"readOnly": False, "error": 0, "statusCode": 200},
            headers={"x-auth-token": token},
        ),
    )
    fake.on("GET", f"{API}/device", reply(payload=raw["device"]))
    fake.on("GET", f"{API}/statistics", reply(payload=raw["statistics"]))
    fake.on(
        "GET", f"{API}/system/airos/configuration", reply(payload=raw["configuration"])
    )
    fake.on("GET", f"{API}/interfaces", reply(payload=raw["interfaces"]))


@pytest.fixture
def wave(device: FakeDevice, session: aiohttp.ClientSession) -> AirOSWave:
    """AirOSWave client pointed at the fake device."""
    return AirOSWave(device.url, "user", "pass", session, use_ssl=False)


# --- Login / session token ---
@pytest.mark.asyncio
async def test_login_sends_credentials_and_uses_token(
    wave: AirOSWave, device: FakeDevice
) -> None:
    """Login posts JSON credentials; the x-auth-token is sent on later calls."""
    _serve(device, _raw())
    await wave.login()

    assert wave.connected is True
    _, login_body = device.last("POST", f"{API}/user/login")
    assert json.loads(login_body) == {"username": "user", "password": "pass"}

    await wave.raw_status()
    headers, _ = device.last("GET", f"{API}/device")
    assert headers["x-auth-token"] == "tok1"
    assert headers["X-Requested-With"] == "XMLHttpRequest"


@pytest.mark.asyncio
async def test_refreshed_token_is_used(wave: AirOSWave, device: FakeDevice) -> None:
    """A token returned on any response replaces the current one."""
    raw = _raw()
    _serve(device, raw)
    device.on(
        "GET",
        f"{API}/device",
        reply(payload=raw["device"], headers={"x-auth-token": "tok2"}),
    )
    await wave.login()
    await wave.raw_status()

    assert device.last("GET", f"{API}/device")[0]["x-auth-token"] == "tok1"
    assert device.last("GET", f"{API}/statistics")[0]["x-auth-token"] == "tok2"


@pytest.mark.asyncio
async def test_login_rejected(wave: AirOSWave, device: FakeDevice) -> None:
    """HTTP 401 on login raises an authentication error."""
    device.on("POST", f"{API}/user/login", reply(401, payload={"error": 1}))
    with pytest.raises(airos.exceptions.AirOSConnectionAuthenticationError):
        await wave.login()


@pytest.mark.asyncio
async def test_login_without_token(wave: AirOSWave, device: FakeDevice) -> None:
    """A 200 login without x-auth-token is treated as failed."""
    device.on("POST", f"{API}/user/login", reply(payload={"error": 0}))
    with pytest.raises(airos.exceptions.AirOSConnectionAuthenticationError):
        await wave.login()
    assert wave.connected is False


@pytest.mark.asyncio
async def test_status_when_not_connected(wave: AirOSWave) -> None:
    """status() before login raises a connection error."""
    with pytest.raises(airos.exceptions.AirOSDeviceConnectionError):
        await wave.status()


# --- Status ---
@pytest.mark.asyncio
async def test_status_wave_nano_ap_ptp(wave: AirOSWave, device: FakeDevice) -> None:
    """Status of a Wave Nano AP in PTP mode with both links up."""
    _serve(device, _raw())
    await wave.login()
    status = await wave.status()

    assert isinstance(status, WaveData)
    assert status.host.hostname == "WaveNano-AP"
    assert status.host.devmodel == "Wave Nano"
    assert status.host.fwversion == "4.1.2"
    assert status.host.netrole == NetRole.BRIDGE
    assert status.host.temperature == 38

    assert status.derived.sku == "Wave-Nano"
    assert status.derived.fw_major == 4
    assert status.derived.mac_interface == "br0"
    assert status.derived.access_point is True
    assert status.derived.ptp is True
    assert status.derived.role == DerivedWirelessRole.ACCESS_POINT
    assert status.derived.mode == DerivedWirelessMode.PTP

    wireless = status.wireless
    assert wireless.active_radio == "main"
    assert wireless.distance == 238
    assert [r.id for r in wireless.radios] == ["main", "backup"]
    main, backup = wireless.radios
    assert (main.frequency, main.signal, main.remote_signal) == (64800, -59, -57)
    assert main.active is True
    assert backup.active is False
    assert backup.noise_floor == -91
    assert wireless.remote is not None
    assert wireless.remote.hostname == "WaveNano-STA"

    eth0 = next(i for i in status.interfaces if i.ifname == "eth0")
    assert eth0.speed == "1000-full"
    assert eth0.plugged is True


@pytest.mark.asyncio
async def test_raw_status_strips_secrets(wave: AirOSWave, device: FakeDevice) -> None:
    """The WPA passphrase never leaves raw_status()."""
    raw = _raw()
    raw["configuration"]["wireless"]["interfaces"][0]["encryption"] = {
        "type": "wpa2",
        "passphrase": "supersecret",
    }
    _serve(device, raw)
    await wave.login()
    result = await wave.raw_status()

    assert "supersecret" not in json.dumps(result)
    assert "encryption" not in result["configuration"]["wireless"]["interfaces"][0]


@pytest.mark.asyncio
async def test_status_missing_key_data(wave: AirOSWave, device: FakeDevice) -> None:
    """Missing identification (firmware version) raises key data missing."""
    raw = _raw()
    del raw["device"]["identification"]
    _serve(device, raw)
    await wave.login()
    with pytest.raises(airos.exceptions.AirOSKeyDataMissingError):
        await wave.status()


def test_station_ptmp_derived() -> None:
    """apMode/ptpMode false map to station and PtMP."""
    raw = _raw()
    for interface in raw["configuration"]["wireless"]["interfaces"]:
        interface["apMode"] = False
        interface["ptpMode"] = False
    data = WaveData.from_dict(AirOSWave.derived_data(raw))

    assert data.derived.station is True
    assert data.derived.access_point is False
    assert data.derived.role == DerivedWirelessRole.STATION
    assert data.derived.ptmp is True
    assert data.derived.mode == DerivedWirelessMode.PTMP


def test_no_link_still_parses() -> None:
    """Without a peer (link down) the status still deserializes."""
    raw = copy.deepcopy(_raw())
    wireless = raw["statistics"][0]["wireless"]
    wireless["peers"] = []
    for radio in wireless["radios"]:
        radio.pop("linkQuality", None)
        radio["linkState"] = "disconnected"
    data = WaveData.from_dict(AirOSWave.derived_data(raw))

    assert data.wireless.remote is None
    assert data.wireless.active_radio is None
    assert data.wireless.distance is None
    assert {r.link_state for r in data.wireless.radios} == {"disconnected"}
    assert data.wireless.radios[0].signal is None


def test_normalize_statistics_as_dict() -> None:
    """Statistics as a bare object (not a list) are accepted."""
    raw = _raw()
    raw["statistics"] = raw["statistics"][0]
    assert normalize_wave_status(raw)["wireless"]["active_radio"] == "main"


def test_ha_fixture_up_to_date() -> None:
    """The generated fixture matches the current parser output."""
    expected = WaveData.from_dict(AirOSWave.derived_data(_raw())).to_dict()
    generated = json.loads(
        (FIXTURES / "airos_wave_nano_ap-ptp.json").read_text(encoding="utf-8")
    )
    assert generated == json.loads(json.dumps(expected))


# --- Unsupported actions ---
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "args"),
    [
        ("stakick", ("01:23:45:67:89:AB",)),
        ("reboot", ()),
        ("provmode", (True,)),
        ("warnings", ()),
        ("progress", ()),
        ("firmware_staged", ()),
        ("download", ()),
        ("install", ()),
        ("discard", ()),
    ],
)
async def test_unsupported(wave: AirOSWave, method: str, args: tuple[Any]) -> None:
    """Actions without a verified Wave endpoint raise AirOSNotSupportedError."""
    with pytest.raises(airos.exceptions.AirOSNotSupportedError):
        await getattr(wave, method)(*args)


# --- Detection ---
@pytest.mark.asyncio
async def test_is_wave(device: FakeDevice, session: aiohttp.ClientSession) -> None:
    """The public device endpoint identifies the Wave family."""
    device.on(
        "GET",
        f"{API}/public/device",
        reply(payload={"identification": {"family": "wave", "model": "Wave-Nano"}}),
    )
    assert await async_is_wave(device.url, session, use_ssl=False) is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "handler",
    [
        reply(404),
        reply(body="<html>airOS</html>"),
        reply(payload={"identification": {"family": "ltu"}}),
        reply(payload=["not", "a", "dict"]),
    ],
)
async def test_is_not_wave(
    device: FakeDevice, session: aiohttp.ClientSession, handler: Any
) -> None:
    """Anything but a Wave identification is not a Wave device."""
    device.on("GET", f"{API}/public/device", handler)
    assert await async_is_wave(device.url, session, use_ssl=False) is False


@pytest.mark.asyncio
async def test_is_wave_connection_error() -> None:
    """Connection problems mean not a Wave device (no exception)."""
    async with aiohttp.ClientSession() as own_session:  # not routed to the fake
        assert await async_is_wave("http://127.0.0.1:1", own_session) is False


@pytest.mark.asyncio
async def test_get_firmware_data_wave(
    device: FakeDevice, session: aiohttp.ClientSession
) -> None:
    """Detection falls back to Wave when the airOS login is rejected."""
    raw = _raw()
    device.on("POST", "/api/auth", reply(401))
    device.on(
        "GET",
        f"{API}/public/device",
        reply(payload={"identification": {"family": "wave"}}),
    )
    _serve(device, raw)
    result = await async_get_firmware_data(
        device.url, "user", "pass", session, use_ssl=False
    )

    assert result == {
        "fw_major": 4,
        "hostname": "WaveNano-AP",
        "devmodel": "Wave Nano",
        "mac": "00:00:5E:00:00:01",
        "family": "wave",
    }


@pytest.mark.asyncio
async def test_get_firmware_data_auth_error_not_wave(
    device: FakeDevice, session: aiohttp.ClientSession
) -> None:
    """A rejected airOS login on a non-Wave device still raises."""
    device.on("POST", "/api/auth", reply(401))
    with pytest.raises(airos.exceptions.AirOSConnectionAuthenticationError):
        await async_get_firmware_data(
            device.url, "user", "pass", session, use_ssl=False
        )


@pytest.mark.asyncio
async def test_get_firmware_data_wave_bad_password(
    device: FakeDevice, session: aiohttp.ClientSession
) -> None:
    """A Wave device with wrong credentials raises an authentication error."""
    device.on("POST", "/api/auth", reply(401))
    device.on(
        "GET",
        f"{API}/public/device",
        reply(payload={"identification": {"family": "wave"}}),
    )
    device.on("POST", f"{API}/user/login", reply(401))
    with pytest.raises(airos.exceptions.AirOSConnectionAuthenticationError):
        await async_get_firmware_data(
            device.url, "user", "pass", session, use_ssl=False
        )


# --- Firmware update check ---
FW_PATH = "/api/firmware"
FW_CURRENT = "GMC.ipq5018.v4.1.2.df6966da.261019.0949"


def _fw(version: str, channel: str = "release") -> dict[str, Any]:
    """One firmware entry as returned by fw-update.ubnt.com."""
    base = f"https://fw-download.ubnt.com/data/GMC/{version}"
    return {
        "version": version,
        "channel": channel,
        "md5": f"md5-{version}",
        "created": "2026-10-21T11:46:12Z",
        "_links": {
            "data": {"href": f"{base}.bin"},
            "changelog": {"href": f"{base}.changelog"},
        },
    }


def _fw_server(fake: FakeDevice, firmwares: list[dict[str, Any]]) -> list[str]:
    """Serve a firmware list; returns the received query strings."""
    queries: list[str] = []

    def _handler(request: web.Request) -> web.StreamResponse:
        queries.append(request.query_string)
        return web.json_response({"_embedded": {"firmware": firmwares}})

    fake.on("GET", FW_PATH, _handler)
    return queries


@pytest.mark.asyncio
async def test_update_check_newer_release(
    device: FakeDevice, session: aiohttp.ClientSession
) -> None:
    """A newer release is reported like the airOS update check."""
    queries = _fw_server(device, [_fw("v4.2.0"), _fw("v4.1.2"), _fw("v4.1.1")])
    result = await async_wave_update_check(
        session, FW_CURRENT, url=f"{device.url}{FW_PATH}"
    )
    assert result == {
        "update": True,
        "version": "4.2.0",
        "checksum": "md5-v4.2.0",
        "date": "2026-10-21T11:46:12Z",
        "url": "https://fw-download.ubnt.com/data/GMC/v4.2.0.bin",
        "changelog": "https://fw-download.ubnt.com/data/GMC/v4.2.0.changelog",
    }
    assert queries == [
        (
            "filter=eq~~platform~~wave&filter=eq~~product~~GMC"
            "&filter=eq~~channel~~release&sort=-version&limit=4"
        )
    ]


@pytest.mark.asyncio
async def test_update_check_up_to_date(
    device: FakeDevice, session: aiohttp.ClientSession
) -> None:
    """No newer firmware returns the running version."""
    _fw_server(device, [_fw("v4.1.2"), _fw("v4.1.1")])
    result = await async_wave_update_check(
        session, FW_CURRENT, url=f"{device.url}{FW_PATH}"
    )
    assert result == {"update": False, "version": "4.1.2"}


@pytest.mark.parametrize(
    ("current", "candidate", "expected"),
    [
        ("v4.1.2", "v4.1.10", True),
        ("v4.1.2", "v4.1.1", False),
        ("v4.1.2", "v4.2.0-beta1", False),  # release only moves to releases
        ("v4.1.2-beta2", "v4.1.2-beta10", True),
        ("v4.1.2-beta2", "v4.1.2", True),
        ("v4.1.2-beta2", "v4.1.3-beta1", False),  # pre-release within x.y.z only
        ("v4.1.2-beta2", "v4.1.3", True),
        ("v4.1.2-cs", "v4.1.3", False),  # custom builds stay custom
        ("v4.1.2", "garbage", False),
    ],
)
def test_is_upgrade(current: str, candidate: str, expected: bool) -> None:
    """Upgrade rules follow the Wave web UI."""
    assert _is_upgrade(current, candidate) is expected


@pytest.mark.asyncio
async def test_update_check_prerelease_queries_all_channels(
    device: FakeDevice, session: aiohttp.ClientSession
) -> None:
    """Pre-release firmware also sees beta builds."""
    queries = _fw_server(device, [_fw("v4.1.3-beta4", "beta")])
    result = await async_wave_update_check(
        session,
        "GMC.ipq5018.v4.1.3-beta1.0edad4ab.251212.0922",
        url=f"{device.url}{FW_PATH}",
    )
    assert result["update"] is True
    assert result["version"] == "4.1.3-beta4"
    assert "channel" not in queries[0]
    assert queries[0].endswith("limit=40")


@pytest.mark.asyncio
@pytest.mark.parametrize("firmware", [None, "", "not-a-build"])
async def test_update_check_invalid_firmware(
    session: aiohttp.ClientSession, firmware: str | None
) -> None:
    """An unknown running firmware cannot be checked."""
    with pytest.raises(airos.exceptions.AirOSKeyDataMissingError):
        await async_wave_update_check(session, firmware)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("handler", "error"),
    [
        (reply(503), airos.exceptions.AirOSDeviceConnectionError),
        (reply(body="not json"), airos.exceptions.AirOSDataMissingError),
        (reply(payload={"update": "error"}), airos.exceptions.AirOSDataMissingError),
    ],
)
async def test_update_check_server_errors(
    device: FakeDevice, session: aiohttp.ClientSession, handler: Any, error: type
) -> None:
    """Server problems raise library exceptions."""
    device.on("GET", FW_PATH, handler)
    with pytest.raises(error):
        await async_wave_update_check(session, FW_CURRENT, url=f"{device.url}{FW_PATH}")


@pytest.mark.asyncio
async def test_device_update_check(
    device: FakeDevice, session: aiohttp.ClientSession
) -> None:
    """AirOSWave.update_check reads the firmware from the device first."""
    _serve(device, _raw())
    _fw_server(device, [_fw("v4.2.0")])
    wave = AirOSWave(device.url, "user", "pass", session, use_ssl=False)
    await wave.login()
    with patch("airos.wave.WAVE_FW_UPDATE_URL", f"{device.url}{FW_PATH}"):
        result = await wave.update_check()
    assert result["update"] is True
    assert result["version"] == "4.2.0"
