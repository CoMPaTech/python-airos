"""Tests for Wave (60 GHz) devices, e.g. Wave Nano."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import base64
from collections.abc import AsyncGenerator, Callable
import copy
from dataclasses import dataclass, field
import json
from pathlib import Path
from typing import Any

import aiohttp
from aiohttp import web
import pytest

from airos.data import (
    DerivedWirelessMode,
    DerivedWirelessRole,
    GBEBand,
    NetRole,
    WaveData,
)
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


def _raw(name: str = "wave_nano_ap-ptp") -> dict[str, Any]:
    """Raw Wave Nano state as returned by raw_status() (default: AP, PTP)."""
    return json.loads(
        (FIXTURES / "userdata" / f"{name}.json").read_text(encoding="utf-8")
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
async def test_login_invalid_json_not_connected(
    wave: AirOSWave, device: FakeDevice
) -> None:
    """A 200 login with a token but no valid JSON leaves the client disconnected."""
    device.on(
        "POST",
        f"{API}/user/login",
        reply(body="<html>", headers={"x-auth-token": "tok1"}),
    )
    with pytest.raises(airos.exceptions.AirOSDataMissingError):
        await wave.login()
    assert wave.connected is False
    with pytest.raises(airos.exceptions.AirOSDeviceConnectionError):
        await wave.raw_status()


@pytest.mark.asyncio
async def test_failed_relogin_clears_session(
    wave: AirOSWave, device: FakeDevice
) -> None:
    """A rejected relogin drops the previous token and connected flag."""
    _serve(device, _raw())
    await wave.login()
    device.on("POST", f"{API}/user/login", reply(401))
    with pytest.raises(airos.exceptions.AirOSConnectionAuthenticationError):
        await wave.login()
    assert wave.connected is False
    assert "x-auth-token" not in wave._get_authenticated_headers()  # noqa: SLF001


@pytest.mark.asyncio
async def test_login_redirect_rejected(wave: AirOSWave, device: FakeDevice) -> None:
    """A redirected login is not followed and does not log in."""
    device.on(
        "POST",
        f"{API}/user/login",
        reply(302, headers={"Location": "http://elsewhere.local/login"}),
    )
    with pytest.raises(airos.exceptions.AirOSConnectionSetupError):
        await wave.login()
    assert wave.connected is False


@pytest.mark.asyncio
async def test_token_from_redirected_response_ignored(
    wave: AirOSWave, device: FakeDevice
) -> None:
    """A token on a response reached through a redirect is not adopted."""
    raw = _raw()
    _serve(device, raw)
    device.on("GET", f"{API}/device", reply(302, headers={"Location": f"{API}/moved"}))
    device.on(
        "GET",
        f"{API}/moved",
        reply(payload=raw["device"], headers={"x-auth-token": "other"}),
    )
    await wave.login()
    await wave.raw_status()
    assert device.last("GET", f"{API}/statistics")[0]["x-auth-token"] == "tok1"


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
    assert wireless.essid == "REDACTED"
    assert wireless.active_band == GBEBand.GHZ_60
    assert (wireless.frequency, wireless.distance, wireless.antenna_gain) == (
        64800,
        238,
        41,
    )
    assert wireless.polling.dl_capacity == 1000000
    assert wireless.polling.ul_capacity == 1000000
    assert (wireless.rx_rate, wireless.tx_rate) == (137892, 80510)
    assert (wireless.service_time, wireless.link_time) == (179753, 179753)
    assert wireless.link_availability == 100.0

    main, backup = wireless.radio_60ghz, wireless.radio_5ghz
    assert (main.linked, main.frequency, main.channel_width) == (True, 64800, 2160)
    assert (main.signal, main.remote_signal, main.snr) == (-59, -57, None)
    assert (main.uptime, main.connected_time, main.availability) == (
        179659,
        179671,
        100.0,
    )
    assert main.active is True
    assert (backup.linked, backup.frequency, backup.active) == (True, 5765, False)
    assert (backup.dl_capacity, backup.ul_capacity) == (401450, 96320)
    assert backup.noise_floor == -91
    assert wireless.remote is not None
    assert wireless.remote.hostname == "WaveNano-STA"

    eth0 = next(i for i in status.interfaces if i.ifname == "eth0")
    assert eth0.speed == "1000-full"
    assert eth0.plugged is True


@pytest.mark.asyncio
async def test_raw_status_keeps_only_needed_configuration(
    wave: AirOSWave, device: FakeDevice
) -> None:
    """Only the configuration fields the model uses leave raw_status()."""
    raw = _raw()
    configuration = raw["configuration"]
    configuration["wireless"]["interfaces"][0]["encryption"] = {
        "type": "wpa2",
        "passphrase": "supersecret",
    }
    configuration["services"] = {"snmp": {"community": "alsosecret"}}
    configuration["network"]["radius"] = {"secret": "thirdsecret"}
    _serve(device, raw)
    await wave.login()
    result = await wave.raw_status()

    dumped = json.dumps(result)
    for secret in ("supersecret", "alsosecret", "thirdsecret"):
        assert secret not in dumped
    assert result["configuration"] == {
        "system": {"hostname": "WaveNano-AP"},
        "network": {"mode": "bridge"},
        "wireless": {
            "country": "US",
            "interfaces": [
                {"id": "main", "apMode": True, "ptpMode": True, "ssid": "REDACTED"},
                {"id": "backup", "apMode": True, "ptpMode": True, "ssid": "REDACTED"},
            ],
        },
    }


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

    wireless = data.wireless
    assert wireless.remote is None
    assert wireless.active_band is None
    assert wireless.distance is None
    for radio in (wireless.radio_60ghz, wireless.radio_5ghz):
        assert radio.linked is False
        assert radio.link_state == "disconnected"
        assert radio.signal is None
        assert radio.uptime is None


def test_zero_traffic_rates_kept() -> None:
    """Idle link rates of 0 are reported as 0, not as missing."""
    raw = copy.deepcopy(_raw())
    raw["statistics"][0]["wireless"]["linkQuality"]["counters"] = {
        "rxRate": 0,
        "txRate": 0,
    }
    data = WaveData.from_dict(AirOSWave.derived_data(raw))
    assert (data.wireless.rx_rate, data.wireless.tx_rate) == (0, 0)


def test_backup_active_band() -> None:
    """Traffic on the backup radio reports the 5 GHz band."""
    raw = copy.deepcopy(_raw())
    for link in raw["statistics"][0]["wireless"]["peers"][0]["local"]:
        link["active"] = link["id"] == "backup"
    data = WaveData.from_dict(AirOSWave.derived_data(raw))
    assert data.wireless.active_band == GBEBand.GHZ_5


def test_normalize_statistics_as_dict() -> None:
    """Statistics as a bare object (not a list) are accepted."""
    raw = _raw()
    raw["statistics"] = raw["statistics"][0]
    assert normalize_wave_status(raw)["wireless"]["active_band"] == "60ghz"


@pytest.mark.parametrize("name", ["wave_nano_ap-ptp", "wave_nano_sta-ptp"])
def test_ha_fixture_up_to_date(name: str) -> None:
    """The generated fixtures match the current parser output."""
    expected = WaveData.from_dict(AirOSWave.derived_data(_raw(name))).to_dict()
    generated = json.loads(
        (FIXTURES / f"airos_{name}.json").read_text(encoding="utf-8")
    )
    assert generated == json.loads(json.dumps(expected))


def test_station_end_of_link() -> None:
    """The station end reports link capacity like the AP (no dl/ul swap).

    Wave reports downlink as AP to station on both ends: the asymmetric
    5 GHz backup has the same dl/ul on the AP and the station.
    """
    station = WaveData.from_dict(AirOSWave.derived_data(_raw("wave_nano_sta-ptp")))
    ap = WaveData.from_dict(AirOSWave.derived_data(_raw()))

    assert station.host.hostname == "WaveNano-STA"
    assert station.derived.station is True
    assert station.derived.role == DerivedWirelessRole.STATION
    assert station.derived.mode == DerivedWirelessMode.PTP
    assert station.wireless.active_band == GBEBand.GHZ_60
    assert station.wireless.remote is not None
    assert station.wireless.remote.hostname == "WaveNano-AP"

    backup_sta, backup_ap = station.wireless.radio_5ghz, ap.wireless.radio_5ghz
    assert (backup_sta.dl_capacity, backup_sta.ul_capacity) == (401450, 96320)
    assert (backup_sta.dl_capacity, backup_sta.ul_capacity) == (
        backup_ap.dl_capacity,
        backup_ap.ul_capacity,
    )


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
@pytest.mark.parametrize(
    "auth_handler",
    [
        None,  # 404: airOS takes the v6 path and fails on /status.cgi
        reply(body="<html>Wave</html>"),  # 200 HTML page
    ],
)
async def test_get_firmware_data_wave_any_airos_failure(
    device: FakeDevice, session: aiohttp.ClientSession, auth_handler: Any
) -> None:
    """Wave detection does not depend on how the airOS login fails."""
    if auth_handler is not None:
        device.on("POST", "/api/auth", auth_handler)
    device.on(
        "GET",
        f"{API}/public/device",
        reply(payload={"identification": {"family": "wave"}}),
    )
    _serve(device, _raw())
    result = await async_get_firmware_data(
        device.url, "user", "pass", session, use_ssl=False
    )
    assert result["family"] == "wave"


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


# --- Firmware update check through the device ---
PROXY = f"{API}/tools/proxy/https"


def _proxy_reply() -> dict[str, Any]:
    """Real /tools/proxy/https reply of a Wave Nano on 4.1.2 (4.1.3 available)."""
    return json.loads((FIXTURES / "wave_fw_proxy_reply.json").read_text("utf-8"))


@pytest.fixture
def wave_fw(device: FakeDevice, session: aiohttp.ClientSession) -> AirOSWave:
    """AirOSWave client with the (opt-in) firmware check enabled."""
    return AirOSWave(
        device.url, "user", "pass", session, use_ssl=False, online_update_check=True
    )


async def _logged_in(wave: AirOSWave, device: FakeDevice, proxy: Handler) -> None:
    _serve(device, _raw())
    device.on("POST", PROXY, proxy)
    await wave.login()


@pytest.mark.asyncio
async def test_device_update_check_off_by_default(
    wave: AirOSWave, device: FakeDevice
) -> None:
    """Without the opt-in the device is not asked to contact Ubiquiti."""
    await _logged_in(wave, device, reply(payload=_proxy_reply()))
    with pytest.raises(airos.exceptions.AirOSNotSupportedError):
        await wave.update_check()
    assert ("POST", PROXY) not in device.sent


@pytest.mark.asyncio
async def test_device_update_check(wave_fw: AirOSWave, device: FakeDevice) -> None:
    """update_check asks the device to fetch the firmware list."""
    await _logged_in(wave_fw, device, reply(payload=_proxy_reply()))
    result = await wave_fw.update_check()

    assert result["update"] is True
    assert result["version"] == "4.1.3"
    assert result["checksum"] == "e03697dedaceaf3db9c55247b114716d"
    assert result["url"].endswith(".bin")
    assert result["changelog"].startswith("https://fw-download.ubnt.com/changelog/")

    headers, body = device.last("POST", PROXY)
    assert headers["x-auth-token"] == "tok1"
    assert json.loads(body) == {
        "url": (
            "https://fw-update.ubnt.com/api/firmware?filter=eq~~platform~~wave"
            "&filter=eq~~product~~GMC&filter=eq~~channel~~release"
            "&sort=-version&limit=4"
        ),
        "method": "GET",
    }


@pytest.mark.asyncio
async def test_device_update_check_up_to_date(
    wave_fw: AirOSWave, device: FakeDevice
) -> None:
    """Without a newer firmware the running version is returned."""
    proxy = _proxy_reply()
    proxy["data"]["_embedded"]["firmware"] = [_fw("v4.1.2"), _fw("v4.1.1")]
    await _logged_in(wave_fw, device, reply(payload=proxy))
    assert await wave_fw.update_check() == {"update": False, "version": "4.1.2"}


@pytest.mark.asyncio
@pytest.mark.parametrize("encode", [False, True])
async def test_device_update_check_string_body(
    wave_fw: AirOSWave, device: FakeDevice, encode: bool
) -> None:
    """A body passed as text, or base64 encoded, is decoded too."""
    proxy = _proxy_reply()
    text = json.dumps(proxy["data"])
    proxy["data"] = base64.b64encode(text.encode()).decode() if encode else text
    proxy["base64"] = encode
    await _logged_in(wave_fw, device, reply(payload=proxy))
    assert (await wave_fw.update_check())["version"] == "4.1.3"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("proxy", "error"),
    [
        (
            {"statusCode": "HTTP/1.1 503 Service Unavailable\r\n", "data": ""},
            airos.exceptions.AirOSDeviceConnectionError,
        ),
        ({"statusCode": "", "data": None}, airos.exceptions.AirOSDeviceConnectionError),
        ({"unexpected": True}, airos.exceptions.AirOSDataMissingError),
        (
            {"statusCode": "HTTP/1.1 200 OK", "data": "not json"},
            airos.exceptions.AirOSDataMissingError,
        ),
        (
            {"statusCode": "HTTP/1.1 200 OK", "data": {"update": "error"}},
            airos.exceptions.AirOSDataMissingError,
        ),
    ],
)
async def test_device_update_check_bad_replies(
    wave_fw: AirOSWave, device: FakeDevice, proxy: dict[str, Any], error: type
) -> None:
    """Failed or malformed proxy replies raise library exceptions."""
    await _logged_in(wave_fw, device, reply(payload=proxy))
    with pytest.raises(error):
        await wave_fw.update_check()


@pytest.mark.asyncio
async def test_device_update_check_device_offline(
    wave_fw: AirOSWave, device: FakeDevice
) -> None:
    """A device that cannot reach the server answers 500: connection error."""
    await _logged_in(wave_fw, device, reply(500))
    with pytest.raises(airos.exceptions.AirOSDeviceConnectionError):
        await wave_fw.update_check()


@pytest.mark.asyncio
async def test_device_update_check_proxy_missing(
    wave_fw: AirOSWave, device: FakeDevice
) -> None:
    """Firmware without the proxy endpoint reports the check as not supported."""
    await _logged_in(wave_fw, device, reply(404))
    with pytest.raises(airos.exceptions.AirOSNotSupportedError):
        await wave_fw.update_check()
