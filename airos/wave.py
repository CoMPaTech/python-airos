"""Ubiquiti Wave (60 GHz) devices, e.g. Wave Nano.

Wave firmware is not airOS: it serves a JSON API under ``/api/v1.0``.
Login is ``POST /user/login`` with ``{"username", "password"}``; the session
token comes back in the ``x-auth-token`` response header and is sent back in
the same request header (the device may refresh it on any response).

Verified against a Wave Nano on firmware 4.1.2 configured as PTP access point.
Point-to-point only: the status describes the single peer of the link.
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
import re
from typing import Any
from urllib.parse import urlsplit

import aiohttp

from .base import AirOS, _build_base_url
from .data import (
    DerivedWirelessMode,
    DerivedWirelessRole,
    GBEBand,
    WaveData,
    _gbe_percentage,
)
from .exceptions import (
    AirOSConnectionAuthenticationError,
    AirOSConnectionSetupError,
    AirOSDataMissingError,
    AirOSDeviceConnectionError,
    AirOSKeyDataMissingError,
    AirOSNotSupportedError,
    AirOSUrlNotFoundError,
)

_LOGGER = logging.getLogger(__name__)

WAVE_API_PATH = "/api/v1.0"
WAVE_TOKEN_HEADER = "x-auth-token"
WAVE_FAMILY = "wave"

# Wave devices have no "update available" status of their own: the web UI
# asks the device to fetch Ubiquiti's firmware list through its HTTPS proxy
# (/tools/proxy/https), as AirOSWave.update_check() does when enabled
# (online_update_check=True). The standalone async_wave_update_check()
# queries the server from the caller's host instead.
WAVE_FW_UPDATE_URL = "https://fw-update.ubnt.com/api/firmware"
WAVE_FW_UPDATE_TIMEOUT = 30
# The device fetches the list itself, allow it some extra time (web UI: 60 s)
WAVE_PROXY_TIMEOUT = 60

# Unauthenticated detection probe, kept short (runs during setup flows)
WAVE_PROBE_TIMEOUT = 10


class AirOSWave(AirOS[WaveData]):
    """Wave connection class."""

    def __init__(
        self,
        host: str,
        username: str,
        password: str,
        session: aiohttp.ClientSession,
        use_ssl: bool = True,
        *,
        online_update_check: bool = False,
    ) -> None:
        """Initialize AirOSWave class.

        ``online_update_check`` enables ``update_check()``, which has the
        device contact Ubiquiti's firmware server. Off by default, so nothing
        reaches out to the internet unless the caller asks for it.
        """
        super().__init__(
            data_model=WaveData,
            host=host,
            username=username,
            password=password,
            session=session,
            use_ssl=use_ssl,
        )
        self.api_version = 1
        self._auth_token: str | None = None

        api = f"{self.base_url}{WAVE_API_PATH}"
        self._login_url = f"{api}/user/login"
        self._device_url = f"{api}/device"
        self._statistics_url = f"{api}/statistics"
        self._configuration_url = f"{api}/system/airos/configuration"
        self._interfaces_url = f"{api}/interfaces"
        self._proxy_url = f"{api}/tools/proxy/https"
        self._online_update_check = online_update_check

    # --- Authentication ---
    def _get_authenticated_headers(
        self,
        ct_json: bool = False,
        ct_form: bool = False,
    ) -> dict[str, str]:
        """Construct headers for an authenticated request."""
        headers = {"X-Requested-With": "XMLHttpRequest"}
        if ct_json:
            headers["Content-Type"] = "application/json"
        elif ct_form:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        if self._auth_token:
            headers[WAVE_TOKEN_HEADER] = self._auth_token
        return headers

    def _from_device(self, response: aiohttp.ClientResponse) -> bool:
        """Return True when the response came straight from the device."""
        return not response.history and _origin(str(response.url)) == _origin(
            self.base_url
        )

    def _on_response(self, response: aiohttp.ClientResponse) -> None:
        """Keep the session token current, the device may refresh it."""
        token = response.headers.get(WAVE_TOKEN_HEADER)
        if token and self._from_device(response):
            self._auth_token = token

    async def login(self) -> None:
        """Login to a Wave device.

        The session (token and connected flag) is only set after the device
        itself answered with a valid login; any failure clears it.
        """
        self._auth_token = None
        self.connected = False
        token, result = await self._post_login()
        # Device answers {"readOnly": false, "error": 0, "statusCode": 200}
        error = result.get("error") if isinstance(result, dict) else None
        if not token or error not in (None, 0):
            _LOGGER.error("Wave login did not return a session token")
            raise AirOSConnectionAuthenticationError("Wave login failed")
        self._auth_token = token
        self.connected = True

    async def _post_login(self) -> tuple[str | None, Any]:
        """POST the credentials, return (token, parsed body); no redirects."""
        payload = {"username": self.username, "password": self.password}
        try:
            async with self.session.post(
                self._login_url,
                json=payload,
                headers={"X-Requested-With": "XMLHttpRequest"},
                allow_redirects=False,
            ) as response:
                if response.status in (401, 403):
                    raise AirOSConnectionAuthenticationError("Wave login rejected")
                if response.status == 404:
                    raise AirOSUrlNotFoundError("Wave login not found")
                if response.status != 200 or not self._from_device(response):
                    _LOGGER.error("Unexpected Wave login response %s", response.status)
                    raise AirOSConnectionSetupError("unexpected login response")
                token = response.headers.get(WAVE_TOKEN_HEADER)
                text = await response.text()
        except (TimeoutError, aiohttp.ClientError) as err:
            _LOGGER.error("Error during Wave login to %s: %s", self._login_url, err)
            raise AirOSDeviceConnectionError from err
        try:
            return token, json.loads(text)
        except ValueError as err:
            _LOGGER.error("Invalid JSON in the Wave login response")
            raise AirOSDataMissingError from err

    # --- Status ---
    async def raw_status(self) -> dict[str, Any]:
        """Retrieve the raw (unflattened) device state.

        Combines /device, /statistics, /interfaces and the few configuration
        fields the model needs (see _configuration_subset) into one dict.
        """
        device = await self._request_json("GET", self._device_url, authenticated=True)
        statistics = await self._request_json(
            "GET", self._statistics_url, authenticated=True
        )
        configuration = await self._request_json(
            "GET", self._configuration_url, authenticated=True
        )
        interfaces = await self._request_json(
            "GET", self._interfaces_url, authenticated=True
        )
        return {
            "device": device,
            "statistics": statistics,
            "configuration": _configuration_subset(configuration),
            "interfaces": interfaces,
        }

    @classmethod
    def derived_data(cls, response: dict[str, Any]) -> dict[str, Any]:
        """Flatten the raw Wave state and add derived data."""
        return cls._derived_data_helper(
            normalize_wave_status(response), cls._derived_wireless_data
        )

    @staticmethod
    def _derived_wireless_data(
        derived: dict[str, Any], response: dict[str, Any]
    ) -> dict[str, Any]:
        """Add derived wireless data from the (flattened) Wave state."""
        wireless = response.get("wireless") or {}
        ap_mode = wireless.get("ap_mode")
        ptp_mode = wireless.get("ptp_mode")

        if ap_mode is True:
            derived["access_point"] = True
            derived["role"] = DerivedWirelessRole.ACCESS_POINT
        elif ap_mode is False:
            derived["station"] = True

        if ptp_mode is True:
            derived["ptp"] = True
            derived["mode"] = DerivedWirelessMode.PTP
        elif ptp_mode is False:
            derived["ptmp"] = True
            derived["mode"] = DerivedWirelessMode.PTMP

        return derived

    # --- Firmware update check ---
    async def update_check(self, force: bool = False) -> dict[str, Any]:
        """Check for a newer firmware through the device (opt-in).

        Raises AirOSNotSupportedError unless the instance was created with
        ``online_update_check=True``. When enabled, the device itself fetches
        Ubiquiti's firmware list (through its HTTPS proxy), like the Wave web
        UI, so the caller's host contacts no third party. Returns the airOS
        update check keys, see async_wave_update_check. ``force`` is
        accepted for API compatibility.
        """
        if not self._online_update_check:
            raise AirOSNotSupportedError(
                "Wave firmware check is off, enable online_update_check"
            )
        device = await self._request_json("GET", self._device_url, authenticated=True)
        firmware = _dict(_dict(device).get("identification")).get("firmware")
        query, version = _firmware_query(firmware)
        try:
            reply = await self._request_json(
                "POST",
                self._proxy_url,
                authenticated=True,
                json_data={"url": f"{WAVE_FW_UPDATE_URL}?{query}", "method": "GET"},
                timeout=aiohttp.ClientTimeout(total=WAVE_PROXY_TIMEOUT),
            )
        except AirOSUrlNotFoundError as err:
            raise AirOSNotSupportedError(
                "Firmware check not supported by this Wave firmware"
            ) from err
        except AirOSConnectionSetupError as err:
            # The device answers 500 when it cannot fetch the list itself
            # (e.g. no gateway or DNS configured on it)
            _LOGGER.warning("The device could not fetch the firmware list")
            raise AirOSDeviceConnectionError(
                "firmware server unreachable from the device"
            ) from err
        return _pick_update(_proxy_body(reply), version)

    # --- Not (yet) supported on Wave ---

    async def stakick(self, mac_address: str | None = None) -> bool:
        """Kick a station off the AP. Not supported on Wave."""
        raise AirOSNotSupportedError("Station kick not supported on Wave.")

    async def reboot(self) -> bool:
        """Reboot the device. Not supported on Wave (yet)."""
        raise AirOSNotSupportedError("Reboot not supported on Wave.")

    async def provmode(self, active: bool = False) -> bool:
        """Enable/Disable provisioning mode. Not supported on Wave."""
        raise AirOSNotSupportedError("Provisioning mode not supported on Wave.")

    async def warnings(self) -> dict[str, Any]:
        """Get device warnings. Not supported on Wave."""
        raise AirOSNotSupportedError("Device warnings not supported on Wave.")

    async def progress(self) -> dict[str, Any]:
        """Get firmware progress. Not supported on Wave."""
        raise AirOSNotSupportedError("Firmware progress not supported on Wave.")

    async def firmware_staged(self) -> dict[str, Any]:
        """Get the staged firmware. Not supported on Wave."""
        raise AirOSNotSupportedError("Firmware staging not supported on Wave.")

    async def download(self) -> dict[str, Any]:
        """Download the device firmware. Not supported on Wave."""
        raise AirOSNotSupportedError("Firmware download not supported on Wave.")

    async def install(self, password: str | None = None) -> dict[str, Any]:
        """Install a firmware update. Not supported on Wave."""
        raise AirOSNotSupportedError("Firmware install not supported on Wave.")

    async def discard(self) -> bool:
        """Discard a staged firmware. Not supported on Wave."""
        raise AirOSNotSupportedError("Firmware discard not supported on Wave.")


async def async_is_wave(
    host: str, session: aiohttp.ClientSession, use_ssl: bool = True
) -> bool:
    """Return True if host answers the (unauthenticated) Wave device endpoint."""
    url = f"{_build_base_url(host, use_ssl)}{WAVE_API_PATH}/public/device"
    try:
        async with session.request(
            "GET",
            url,
            allow_redirects=False,
            timeout=aiohttp.ClientTimeout(total=WAVE_PROBE_TIMEOUT),
        ) as response:
            if response.status != 200:
                return False
            data = json.loads(await response.text())
    except (TimeoutError, aiohttp.ClientError, ValueError) as err:
        _LOGGER.debug("No Wave device at %s: %s", url, err)
        return False
    identification = data.get("identification") if isinstance(data, dict) else None
    return (
        isinstance(identification, dict) and identification.get("family") == WAVE_FAMILY
    )


# --- Firmware update check ---
# Full build string, e.g. "GMC.ipq5018.v4.1.2.df6966da.261019.0949"
_FIRMWARE_RE = re.compile(
    r"^\w+\.(?:[^.]+\.)?(v.*?)(?:\.[^.]+\.[^.]+\.[^.]+)?$", re.IGNORECASE
)
_VERSION_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:-([0-9a-z.+-]+))?$", re.IGNORECASE)
_PRERELEASE_TAGS = ("-devel", "-alpha", "-beta", "-rc")


def _firmware_version(firmware: str) -> str | None:
    """Return the version (e.g. "v4.1.2") from a full firmware build string."""
    match = _FIRMWARE_RE.match(firmware)
    return match.group(1) if match else None


def _is_final(version: str) -> bool:
    """Return True for release (not devel/alpha/beta/rc) versions."""
    lowered = version.lower()
    return not any(tag in lowered for tag in _PRERELEASE_TAGS)


def _is_cs(version: str) -> bool:
    """Return True for custom (cs) builds, which only upgrade to cs builds."""
    return bool(re.search(r"[-+]cs([-+.]|$)", version.lower()))


def _version_key(version: str) -> tuple[Any, ...] | None:
    """Semver-like sort key: releases sort after their pre-releases."""
    lowered = version.lower().removesuffix("-cs").removesuffix("+cs")
    lowered = re.sub(r"(rc|beta|alpha)(\d+)", r"\1.\2", lowered)
    match = _VERSION_RE.match(lowered)
    if match is None:
        return None
    major, minor, patch, pre = match.groups()
    if not pre:
        return (int(major), int(minor), int(patch), 1, ())
    parts = tuple(
        (0, int(p), "") if p.isdigit() else (1, 0, p) for p in re.split(r"[.-]", pre)
    )
    return (int(major), int(minor), int(patch), 0, parts)


def _is_upgrade(current: str, candidate: str) -> bool:
    """Mirror the Wave web UI's rules for offering a firmware."""
    current_key, candidate_key = _version_key(current), _version_key(candidate)
    if current_key is None or candidate_key is None:
        return False
    if _is_cs(current) != _is_cs(candidate):
        return False
    if _is_final(current) and not _is_final(candidate):
        return False
    if not _is_final(current) and not _is_final(candidate):
        # Pre-release to pre-release only within the same x.y.z
        if current_key[:3] != candidate_key[:3]:
            return False
    return candidate_key > current_key


def _firmware_query(firmware: Any) -> tuple[str, str]:
    """Return (firmware server query string, running version) for a build.

    Same query as the Wave web UI: releases only for release firmware,
    every channel (and more results) for pre-release firmware.
    """
    version = _firmware_version(firmware) if isinstance(firmware, str) else None
    if not firmware or not version:
        _LOGGER.error("Cannot check for updates, unknown firmware '%s'", firmware)
        raise AirOSKeyDataMissingError("invalid firmware")
    product = firmware.split(".", 1)[0]
    final = _is_final(version)
    parts = [
        f"filter=eq~~platform~~{WAVE_FAMILY}",
        f"filter=eq~~product~~{product}",
        *(["filter=eq~~channel~~release"] if final else []),
        "sort=-version",
        f"limit={4 if final else 40}",
    ]
    return "&".join(parts), version


def _pick_update(data: Any, version: str) -> dict[str, Any]:
    """Pick the newest eligible firmware from a firmware server reply."""
    firmwares = _dict(_dict(data).get("_embedded")).get("firmware")
    if not isinstance(firmwares, list):
        raise AirOSDataMissingError("firmware list missing")

    latest = next(
        (
            fw
            for fw in firmwares
            if isinstance(fw, dict)
            and isinstance(fw.get("version"), str)
            and _is_upgrade(version, fw["version"])
        ),
        None,
    )
    if latest is None:
        return {"update": False, "version": version.removeprefix("v")}

    links = _dict(latest.get("_links"))
    return {
        "update": True,
        "version": latest["version"].removeprefix("v"),
        "checksum": latest.get("md5"),
        "date": latest.get("created"),
        "url": _dict(links.get("data")).get("href"),
        "changelog": _dict(links.get("changelog")).get("href"),
    }


def _proxy_body(reply: Any) -> Any:
    """Unwrap a /tools/proxy/https reply into the fetched (JSON) body.

    The device answers {"statusCode": "HTTP/1.1 200 OK", "headers": {...},
    "base64": false, "data": <body>}; data is parsed JSON, or a string
    (base64 encoded when "base64" is true).
    """
    if not isinstance(reply, dict) or "statusCode" not in reply:
        raise AirOSDataMissingError("invalid proxy reply")
    status = str(reply.get("statusCode")).split()
    if len(status) < 2 or status[1] != "200":
        _LOGGER.warning(
            "The device could not fetch the firmware list: %s",
            str(reply.get("statusCode")).strip(),
        )
        raise AirOSDeviceConnectionError("firmware server unreachable from the device")
    body = reply.get("data")
    if not isinstance(body, str):
        return body
    try:
        if reply.get("base64"):
            body = base64.b64decode(body).decode()
        return json.loads(body)
    except (binascii.Error, UnicodeDecodeError, ValueError) as err:
        _LOGGER.error("Invalid firmware list in the proxy reply")
        raise AirOSDataMissingError("invalid firmware server response") from err


async def async_wave_update_check(
    session: aiohttp.ClientSession,
    firmware: str | None,
    url: str | None = None,
) -> dict[str, Any]:
    """Ask Ubiquiti's firmware server for a newer Wave firmware, from this host.

    Unlike AirOSWave.update_check() (which lets the device ask), this
    contacts the server from the caller's host: only call it when the user
    wants that, with a session that verifies certificates.

    ``firmware`` is the full build string from the device (``host.firmware``
    in WaveData). Returns the same keys as the airOS update check:
    ``{"update": True, "version", "checksum", "date", "url", "changelog"}``
    when a newer firmware exists, otherwise ``{"update": False, "version"}``
    with the running version. Versions are returned without the "v" prefix,
    matching ``host.fwversion``.
    """
    query, version = _firmware_query(firmware)
    try:
        async with session.get(
            f"{url or WAVE_FW_UPDATE_URL}?{query}",
            timeout=aiohttp.ClientTimeout(total=WAVE_FW_UPDATE_TIMEOUT),
        ) as response:
            response.raise_for_status()
            data = json.loads(await response.text())
    except (TimeoutError, aiohttp.ClientError) as err:
        _LOGGER.warning("Cannot reach the Ubiquiti firmware server: %s", err)
        raise AirOSDeviceConnectionError("firmware server unreachable") from err
    except ValueError as err:
        _LOGGER.error("Invalid response from the Ubiquiti firmware server")
        raise AirOSDataMissingError("invalid firmware server response") from err
    return _pick_update(data, version)


# --- Flattening of the raw Wave API state ---
def _configuration_subset(configuration: Any) -> dict[str, Any]:
    """Keep only the configuration fields the model needs.

    The full configuration may hold secrets (WPA passphrase, RADIUS secret,
    SNMP community, ...), so nothing else leaves this module.
    """
    configuration = _dict(configuration)
    wireless = _dict(configuration.get("wireless"))
    return {
        "system": {"hostname": _dict(configuration.get("system")).get("hostname")},
        "network": {"mode": _dict(configuration.get("network")).get("mode")},
        "wireless": {
            "country": wireless.get("country"),
            "interfaces": [
                {k: _dict(i).get(k) for k in ("id", "apMode", "ptpMode", "ssid")}
                for i in _list(wireless.get("interfaces"))
            ],
        },
    }


def _origin(url: str) -> tuple[str, str, int | None]:
    """Return (scheme, host, port) of a URL, with the default port filled in."""
    parts = urlsplit(url)
    default = {"http": 80, "https": 443}.get(parts.scheme)
    return parts.scheme, (parts.hostname or "").lower(), parts.port or default


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _find(items: Any, key: str, value: Any) -> dict[str, Any]:
    """Return the first dict in items where item[key] == value."""
    return next(
        (i for i in _list(items) if isinstance(i, dict) and i.get(key) == value), {}
    )


def _compact(data: dict[str, Any]) -> dict[str, Any]:
    """Drop None values so dataclass defaults/required checks apply."""
    return {k: v for k, v in data.items() if v is not None}


def _max_cpu(cpus: Any) -> float | int | None:
    usages = [
        c["usage"]
        for c in _list(cpus)
        if isinstance(c, dict) and isinstance(c.get("usage"), int | float)
    ]
    return max(usages) if usages else None


def _wave_host(
    identification: dict[str, Any],
    configuration: dict[str, Any],
    device_stats: dict[str, Any],
) -> dict[str, Any]:
    """Build the host section."""
    ram = _dict(device_stats.get("ram"))
    return {
        "hostname": _dict(configuration.get("system")).get("hostname"),
        "devmodel": identification.get("product") or identification.get("model"),
        "model": identification.get("model"),
        "fwversion": identification.get("firmwareVersion"),
        "firmware": identification.get("firmware"),
        "family": identification.get("family"),
        "uptime": device_stats.get("uptime"),
        "power_time": device_stats.get("powerTime"),
        "cpuload": _max_cpu(device_stats.get("cpu")),
        "totalram": ram.get("total"),
        "freeram": ram.get("free"),
        "temperature": _find(device_stats.get("temperatures"), "type", "cpu").get(
            "value"
        ),
        "netrole": _dict(configuration.get("network")).get("mode"),
    }


def _radio_temperature(temperatures: Any, radio_id: Any) -> Any:
    """Return the temperature reported for one radio, None when absent."""
    return next(
        (
            t.get("value")
            for t in _list(temperatures)
            if isinstance(t, dict)
            and t.get("type") == "radio"
            and t.get("name") == radio_id
        ),
        None,
    )


# Wave radio id -> WaveWireless field and GigaBeam band
_RADIO_SLOTS = {
    "main": ("radio_60ghz", GBEBand.GHZ_60.value),
    "backup": ("radio_5ghz", GBEBand.GHZ_5.value),
}


def _wave_radio(
    radio: dict[str, Any],
    peer: dict[str, Any],
    capability_radios: list[Any],
    temperatures: Any,
) -> dict[str, Any]:
    """Build one radio (GigaBeam layout plus Wave extras)."""
    radio_id = radio.get("id")
    local_link = _find(peer.get("local"), "id", radio_id)
    remote_link = _find(peer.get("remote"), "id", radio_id)
    local_quality = _dict(local_link.get("linkQuality"))
    mcs = _dict(local_quality.get("mcs"))
    capacity = _dict(local_quality.get("capacity")) or _dict(
        _dict(radio.get("linkQuality")).get("capacity")
    )
    score = _dict(local_quality.get("linkScore"))
    output_power = _dict(radio.get("outputPower"))
    link_state = radio.get("linkState") or local_link.get("linkState")
    connected = local_link.get("connected")
    return _compact(
        {
            # GigaBeam (RadioGBE) fields
            "linked": connected
            if isinstance(connected, bool)
            else link_state == "connected",
            "frequency": _dict(radio.get("frequency")).get("center"),
            "channel_width": _dict(radio.get("channelWidth")).get("tx"),
            "signal": local_quality.get("signal"),
            "dl_capacity": capacity.get("dl"),
            "ul_capacity": capacity.get("ul"),
            "uptime": local_link.get("connectionTime"),
            "connected_time": radio.get("serviceUptime"),
            "availability": _gbe_percentage(
                radio.get("serviceUptime"), radio.get("serviceTime")
            ),
            # Wave-only extras
            "name": _find(capability_radios, "id", radio_id).get("name")
            or remote_link.get("name"),
            "link_state": link_state,
            "active": local_link.get("active"),
            "eirp": output_power.get("eirp"),
            "tx_power": output_power.get("conducted"),
            "ideal_signal": local_quality.get("idealSignal"),
            "remote_signal": _dict(remote_link.get("linkQuality")).get("signal"),
            "noise_floor": local_quality.get("noiseFloor"),
            "chain_signal": local_quality.get("signalPerChain"),
            "tx_mcs": mcs.get("txIdx"),
            "rx_mcs": mcs.get("rxIdx"),
            "tx_modulation": mcs.get("txLabel"),
            "rx_modulation": mcs.get("rxLabel"),
            "combined_capacity": capacity.get("combined"),
            "dl_link_score": score.get("dl"),
            "ul_link_score": score.get("ul"),
            "temperature": _radio_temperature(temperatures, radio_id),
            "service_downtime": radio.get("serviceDowntime"),
        }
    )


def _wave_radios(
    wireless_stats: dict[str, Any],
    peer: dict[str, Any],
    capability_radios: list[Any],
    temperatures: Any,
) -> dict[str, Any]:
    """Build radio_60ghz / radio_5ghz, active_band and antenna_gain."""
    result: dict[str, Any] = {}
    for item in _list(wireless_stats.get("radios")):
        radio = _dict(item)
        slot = _RADIO_SLOTS.get(str(radio.get("id")))
        if slot is None or slot[0] in result:
            continue
        field_name, band = slot
        result[field_name] = _wave_radio(radio, peer, capability_radios, temperatures)
        if "active_band" not in result and _find(
            peer.get("local"), "id", radio.get("id")
        ).get("active"):
            result["active_band"] = band
        if band == GBEBand.GHZ_60.value:
            result["antenna_gain"] = _dict(radio.get("antenna")).get("gain")
    return result


def _wave_remote(remote_common: dict[str, Any]) -> dict[str, Any] | None:
    """Build the remote (peer) device section, None without a peer."""
    if not remote_common:
        return None
    remote_identification = _dict(remote_common.get("identification"))
    return _compact(
        {
            "hostname": remote_common.get("hostname"),
            "devmodel": remote_identification.get("product"),
            "model": remote_identification.get("model"),
            "fwversion": remote_identification.get("firmwareVersion"),
            "mac": remote_identification.get("mac"),
            "uptime": remote_common.get("uptime"),
            "cpuload": _max_cpu(remote_common.get("cpu")),
            "ram_usage": _dict(remote_common.get("ram")).get("usage"),
        }
    )


def _wave_interfaces(raw_interfaces: Any, interface_stats: Any) -> list[dict[str, Any]]:
    """Build the interface list with their traffic counters."""
    interfaces = []
    for item in _list(raw_interfaces):
        interface = _dict(item)
        ident = _dict(interface.get("identification"))
        status = _dict(interface.get("status"))
        counters = _dict(
            _find(interface_stats, "id", ident.get("id")).get("statistics")
        )
        interfaces.append(
            _compact(
                {
                    "ifname": ident.get("id"),
                    "name": ident.get("name"),
                    "type": ident.get("type"),
                    "hwaddr": ident.get("mac"),
                    "enabled": status.get("enabled"),
                    "plugged": status.get("plugged"),
                    "speed": status.get("currentSpeed") or status.get("speed"),
                    "mtu": status.get("mtu"),
                    "rx_bytes": counters.get("rxBytes"),
                    "tx_bytes": counters.get("txBytes"),
                    "rx_rate": counters.get("rxRate"),
                    "tx_rate": counters.get("txRate"),
                }
            )
        )
    return interfaces


def normalize_wave_status(raw: dict[str, Any]) -> dict[str, Any]:
    """Flatten the combined raw Wave state into the WaveData layout."""
    device = _dict(raw.get("device"))
    identification = _dict(device.get("identification"))
    capability_radios = _list(_dict(device.get("capabilities")).get("radios"))

    statistics = raw.get("statistics")
    if isinstance(statistics, list):
        statistics = statistics[0] if statistics else {}
    statistics = _dict(statistics)

    configuration = _dict(raw.get("configuration"))
    wireless_cfg = _dict(configuration.get("wireless"))
    main_cfg = _find(wireless_cfg.get("interfaces"), "id", "main")

    wireless_stats = _dict(statistics.get("wireless"))
    device_stats = _dict(statistics.get("device"))

    peers = _list(wireless_stats.get("peers"))
    peer = _dict(peers[0]) if peers else {}
    remote_common = _dict(peer.get("common"))

    radios = _wave_radios(
        wireless_stats, peer, capability_radios, device_stats.get("temperatures")
    )
    link_quality = _dict(wireless_stats.get("linkQuality"))
    link_capacity = _dict(link_quality.get("capacity"))
    counters = _dict(link_quality.get("counters"))
    wireless = {
        "essid": main_cfg.get("ssid"),
        "ap_mode": main_cfg.get("apMode"),
        "ptp_mode": main_cfg.get("ptpMode"),
        "polling": _compact(
            {
                "dl_capacity": link_capacity.get("dl"),
                "ul_capacity": link_capacity.get("ul"),
            }
        ),
        "frequency": _dict(radios.get("radio_60ghz")).get("frequency"),
        "distance": remote_common.get("distance"),
        **radios,
        "service_time": wireless_stats.get("serviceTime"),
        "link_time": wireless_stats.get("serviceUptime"),
        "link_availability": _gbe_percentage(
            wireless_stats.get("serviceUptime"), wireless_stats.get("serviceTime")
        ),
        "country": wireless_cfg.get("country"),
        "carrier_dropped": _dict(wireless_stats.get("carrierDrop")).get("dropped"),
        "combined_capacity": link_capacity.get("combined"),
        "rx_rate": counters.get("rxRate"),
        "tx_rate": counters.get("txRate"),
        "remote": _wave_remote(remote_common),
    }

    result: dict[str, Any] = {
        "host": _compact(_wave_host(identification, configuration, device_stats)),
        "wireless": _compact(wireless),
        "interfaces": _wave_interfaces(
            raw.get("interfaces"), statistics.get("interfaces")
        ),
    }
    gps = _dict(device_stats.get("gps"))
    if gps:
        result["gps"] = _compact(
            {k: gps.get(k) for k in ("fix", "sats", "dop", "dim", "lat", "lon", "alt")}
        )
    return result
