"""Ubiquiti Wave (60 GHz) devices, e.g. Wave Nano.

Wave firmware is not airOS: it serves a JSON API under ``/api/v1.0``.
Login is ``POST /user/login`` with ``{"username", "password"}``; the session
token comes back in the ``x-auth-token`` response header and is sent back in
the same request header (the device may refresh it on any response).

Verified against a Wave Nano on firmware 4.1.2 configured as PTP access point.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

import aiohttp

from .base import AirOS, _build_base_url
from .data import DerivedWirelessMode, DerivedWirelessRole, WaveData
from .exceptions import (
    AirOSConnectionAuthenticationError,
    AirOSDataMissingError,
    AirOSDeviceConnectionError,
    AirOSKeyDataMissingError,
    AirOSNotSupportedError,
)

_LOGGER = logging.getLogger(__name__)

WAVE_API_PATH = "/api/v1.0"
WAVE_TOKEN_HEADER = "x-auth-token"
WAVE_FAMILY = "wave"

# Wave devices do not check for updates themselves: the web UI asks
# Ubiquiti's firmware server directly (same query as below).
WAVE_FW_UPDATE_URL = "https://fw-update.ubnt.com/api/firmware"
WAVE_FW_UPDATE_TIMEOUT = 30

# Removed from the configuration before it leaves this module
_SECRET_KEYS = {"encryption", "passphrase", "password", "psk", "securitykey"}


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
        update_session: aiohttp.ClientSession | None = None,
    ) -> None:
        """Initialize AirOSWave class.

        ``update_session`` is used for Ubiquiti's firmware server (defaults to
        ``session``). Pass one that verifies certificates when ``session``
        does not (Wave devices use self-signed certificates).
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
        self._login_urls = [self._login_url]
        self._update_session = update_session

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

    def _store_auth_data(self, response: aiohttp.ClientResponse) -> None:
        """Store the session token from the login response."""
        self._auth_token = response.headers.get(WAVE_TOKEN_HEADER)

    def _on_response(self, response: aiohttp.ClientResponse) -> None:
        """Keep the session token current, the device may refresh it."""
        token = response.headers.get(WAVE_TOKEN_HEADER)
        if token:
            self._auth_token = token

    async def login(self) -> None:
        """Login to a Wave device."""
        # The login response (re)sets the token, None when the header is absent
        payload = {"username": self.username, "password": self.password}
        response = await self._request_json(
            "POST",
            self._login_url,
            json_data=payload,
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        # Device answers {"readOnly": false, "error": 0, "statusCode": 200}
        error = response.get("error") if isinstance(response, dict) else None
        if not self._auth_token or error not in (None, 0):
            self._auth_token = None
            self.connected = False
            _LOGGER.error("Wave login did not return a session token")
            raise AirOSConnectionAuthenticationError("Wave login failed")

    # --- Status ---
    async def raw_status(self) -> dict[str, Any]:
        """Retrieve the raw (unflattened) device state.

        Combines /device, /statistics, /system/airos/configuration (secrets
        removed) and /interfaces into one dict.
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
            "configuration": _strip_secrets(configuration),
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
        """Check Ubiquiti's firmware server for a newer firmware.

        Reads the running firmware from the device, then queries the server
        (see async_wave_update_check). ``force`` is accepted for API
        compatibility; there is no device-side cache to bypass.
        """
        device = await self._request_json("GET", self._device_url, authenticated=True)
        firmware = _dict(_dict(device).get("identification")).get("firmware")
        return await async_wave_update_check(
            self._update_session or self.session, firmware
        )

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
        async with session.request("GET", url, allow_redirects=False) as response:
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


async def async_wave_update_check(
    session: aiohttp.ClientSession,
    firmware: str | None,
    url: str | None = None,
) -> dict[str, Any]:
    """Ask Ubiquiti's firmware server for a newer Wave firmware.

    ``firmware`` is the full build string from the device (``host.firmware``
    in WaveData). Returns the same keys as the airOS update check:
    ``{"update": True, "version", "checksum", "date", "url", "changelog"}``
    when a newer firmware exists, otherwise ``{"update": False, "version"}``
    with the running version. Versions are returned without the "v" prefix,
    matching ``host.fwversion``.
    """
    version = _firmware_version(firmware) if isinstance(firmware, str) else None
    if not firmware or not version:
        _LOGGER.error("Cannot check for updates, unknown firmware '%s'", firmware)
        raise AirOSKeyDataMissingError("invalid firmware")
    product = firmware.split(".", 1)[0]
    final = _is_final(version)

    params = [
        ("filter", f"eq~~platform~~{WAVE_FAMILY}"),
        ("filter", f"eq~~product~~{product}"),
    ]
    if final:
        params.append(("filter", "eq~~channel~~release"))
    params += [("sort", "-version"), ("limit", "4" if final else "40")]

    try:
        async with session.get(
            url or WAVE_FW_UPDATE_URL,
            params=params,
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


# --- Flattening of the raw Wave API state ---
def _strip_secrets(data: Any) -> Any:
    """Recursively drop secret-bearing keys (e.g. the WPA passphrase)."""
    if isinstance(data, dict):
        return {
            k: _strip_secrets(v)
            for k, v in data.items()
            if not (isinstance(k, str) and k.lower() in _SECRET_KEYS)
        }
    if isinstance(data, list):
        return [_strip_secrets(v) for v in data]
    return data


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


def _wave_radio(
    radio: dict[str, Any],
    peer: dict[str, Any],
    capability_radios: list[Any],
    temperatures: Any,
) -> dict[str, Any]:
    """Build one radio entry from its statistics and the peer's link data."""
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
    return _compact(
        {
            "id": radio_id,
            "name": _find(capability_radios, "id", radio_id).get("name")
            or remote_link.get("name"),
            "link_state": radio.get("linkState") or local_link.get("linkState"),
            "active": local_link.get("active"),
            "connected": local_link.get("connected"),
            "frequency": _dict(radio.get("frequency")).get("center"),
            "channel_width": _dict(radio.get("channelWidth")).get("tx"),
            "eirp": output_power.get("eirp"),
            "tx_power": output_power.get("conducted"),
            "signal": local_quality.get("signal"),
            "ideal_signal": local_quality.get("idealSignal"),
            "remote_signal": _dict(remote_link.get("linkQuality")).get("signal"),
            "noise_floor": local_quality.get("noiseFloor"),
            "chain_signal": local_quality.get("signalPerChain"),
            "tx_mcs": mcs.get("txIdx"),
            "rx_mcs": mcs.get("rxIdx"),
            "tx_modulation": mcs.get("txLabel"),
            "rx_modulation": mcs.get("rxLabel"),
            "dl_capacity": capacity.get("dl"),
            "ul_capacity": capacity.get("ul"),
            "combined_capacity": capacity.get("combined"),
            "dl_link_score": score.get("dl"),
            "ul_link_score": score.get("ul"),
            "temperature": _radio_temperature(temperatures, radio_id),
            "service_uptime": radio.get("serviceUptime"),
            "service_downtime": radio.get("serviceDowntime"),
        }
    )


def _wave_radios(
    wireless_stats: dict[str, Any],
    peer: dict[str, Any],
    capability_radios: list[Any],
    temperatures: Any,
) -> tuple[list[dict[str, Any]], Any]:
    """Build all radio entries and the id of the first radio carrying traffic."""
    radios = []
    active_radio = None
    for item in _list(wireless_stats.get("radios")):
        radio = _dict(item)
        radio_id = radio.get("id")
        if active_radio is None and _find(peer.get("local"), "id", radio_id).get(
            "active"
        ):
            active_radio = radio_id
        radios.append(_wave_radio(radio, peer, capability_radios, temperatures))
    return radios, active_radio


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

    radios, active_radio = _wave_radios(
        wireless_stats, peer, capability_radios, device_stats.get("temperatures")
    )
    link_capacity = _dict(_dict(wireless_stats.get("linkQuality")).get("capacity"))
    wireless = {
        "ap_mode": main_cfg.get("apMode"),
        "ptp_mode": main_cfg.get("ptpMode"),
        "radios": radios,
        "country": wireless_cfg.get("country"),
        "distance": remote_common.get("distance"),
        "carrier_dropped": _dict(wireless_stats.get("carrierDrop")).get("dropped"),
        "active_radio": active_radio,
        "dl_capacity": link_capacity.get("dl"),
        "ul_capacity": link_capacity.get("ul"),
        "combined_capacity": link_capacity.get("combined"),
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
