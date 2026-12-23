"""Ubiquiti AirOS firmware helpers."""

import logging
from typing import TypedDict

import aiohttp

from .airos6 import AirOS6
from .airos8 import AirOS8
from .base import async_get_identification
from .exceptions import (
    AirOSConnectionAuthenticationError,
    AirOSConnectionSetupError,
    AirOSDataMissingError,
    AirOSDeviceConnectionError,
    AirOSException,
    AirOSKeyDataMissingError,
    AirOSTLSCompatibilityError,
)
from .gigabeam import AirOSGigaBeam, is_gigabeam
from .wave import WAVE_FAMILY, AirOSWave

_LOGGER = logging.getLogger(__name__)

_DETECTION_ERRORS: dict[type[Exception], str] = {
    AirOSConnectionSetupError: "Error connecting to device",
    AirOSDeviceConnectionError: "Error connecting to device",
    AirOSConnectionAuthenticationError: "Authentication error connecting to device",
    AirOSDataMissingError: "Authentication error connecting to device",
    AirOSKeyDataMissingError: "Key data missing from device",
}


class DetectDeviceData(TypedDict):
    """Container for device data."""

    fw_major: int
    mac: str
    hostname: str
    devmodel: str  # Use airos.gigabeam.is_gigabeam() to detect GigaBeam devices
    family: str  # "airos" or "wave" (Wave firmware needs AirOSWave)


type AirOSDeviceClass = type[AirOS6 | AirOS8 | AirOSGigaBeam | AirOSWave]


def get_device_class(device_data: DetectDeviceData) -> AirOSDeviceClass:
    """Return the client class for a device from its detection data."""
    if device_data["family"] == WAVE_FAMILY:
        return AirOSWave
    # GigaBeam runs its own firmware line (v1.x), detect it by model
    if is_gigabeam(device_data["devmodel"]):
        return AirOSGigaBeam
    if device_data["fw_major"] == 8:
        return AirOS8
    return AirOS6


async def async_get_firmware_data(
    host: str,
    username: str,
    password: str,
    session: aiohttp.ClientSession,
    use_ssl: bool = True,
) -> DetectDeviceData:
    """Connect to a device and return the major firmware version.

    The device's public identification picks the path: Wave devices (e.g.
    Wave Nano) are reported with ``family == "wave"``. All others, such as
    airOS 8 ("airmax-ac"), airOS 6 ("airmax-m") and devices without an
    identification, use the airOS login, which falls back to airOS 6. The
    family does not give the firmware version (M-series hardware can also
    run airOS 8), so ``fw_major`` from the login decides the class.
    """
    identification = await async_get_identification(host, session, use_ssl)
    if identification is not None and identification.get("family") == WAVE_FAMILY:
        return await _async_get_wave_firmware_data(
            host, username, password, session, use_ssl
        )
    _LOGGER.debug(
        "Detecting %s as airOS (family %s, model %s)",
        host,
        identification.get("family") if identification else None,
        identification.get("model") if identification else None,
    )

    detect_device: AirOS8 = AirOS8(host, username, password, session, use_ssl)

    try:
        await detect_device.login()
        device_data = await detect_device.raw_status()
    except AirOSTLSCompatibilityError:
        _LOGGER.exception("TLS compatibility error during API call to %s", host)
        raise
    except AirOSException as err:
        message = _DETECTION_ERRORS.get(type(err), "Error")
        _LOGGER.exception("%s at %s", message, host)
        raise

    return {
        "fw_major": AirOS8.get_fw_major(device_data.get("host", {}).get("fwversion")),
        "hostname": device_data.get("host", {}).get("hostname"),
        "devmodel": device_data.get("host", {}).get("devmodel"),
        "mac": AirOS8.get_mac(device_data.get("interfaces", []))["mac"],
        "family": "airos",
    }


async def _async_get_wave_firmware_data(
    host: str,
    username: str,
    password: str,
    session: aiohttp.ClientSession,
    use_ssl: bool,
) -> DetectDeviceData:
    """Login to a Wave device and return its detection data."""
    wave = AirOSWave(host, username, password, session, use_ssl)
    await wave.login()
    status = await wave.status()
    return {
        "fw_major": status.derived.fw_major or 0,
        "hostname": status.host.hostname,
        "devmodel": status.host.devmodel,
        "mac": status.derived.mac,
        "family": WAVE_FAMILY,
    }
