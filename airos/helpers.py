"""Ubiquiti AirOS firmware helpers."""

import logging
from typing import TypedDict

import aiohttp

from .airos8 import AirOS8
from .exceptions import (
    AirOSConnectionAuthenticationError,
    AirOSConnectionSetupError,
    AirOSDataMissingError,
    AirOSDeviceConnectionError,
    AirOSKeyDataMissingError,
    AirOSTLSCompatibilityError,
)
from .wave import WAVE_FAMILY, AirOSWave, async_is_wave

_LOGGER = logging.getLogger(__name__)


class DetectDeviceData(TypedDict):
    """Container for device data."""

    fw_major: int
    mac: str
    hostname: str
    devmodel: str  # Use airos.gigabeam.is_gigabeam() to detect GigaBeam devices
    family: str  # "airos" or "wave" (Wave firmware needs AirOSWave)


async def async_get_firmware_data(
    host: str,
    username: str,
    password: str,
    session: aiohttp.ClientSession,
    use_ssl: bool = True,
) -> DetectDeviceData:
    """Connect to a device and return the major firmware version.

    Wave devices (e.g. Wave Nano) reject the airOS login; they are recognised
    through their unauthenticated device endpoint and reported with
    ``family == "wave"``.
    """
    detect_device: AirOS8 = AirOS8(host, username, password, session, use_ssl)

    try:
        await detect_device.login()
        device_data = await detect_device.raw_status()
    except AirOSTLSCompatibilityError:
        _LOGGER.exception("TLS compatibility error during API call to %s", host)
        raise
    except (
        AirOSConnectionSetupError,
        AirOSDeviceConnectionError,
    ):
        _LOGGER.exception("Error connecting to device at %s", host)
        raise
    except AirOSConnectionAuthenticationError:
        if await async_is_wave(host, session, use_ssl):
            return await _async_get_wave_firmware_data(
                host, username, password, session, use_ssl
            )
        _LOGGER.exception("Authentication error connecting to device at %s", host)
        raise
    except AirOSDataMissingError:
        _LOGGER.exception("Authentication error connecting to device at %s", host)
        raise
    except AirOSKeyDataMissingError:
        _LOGGER.exception("Key data missing from device at %s", host)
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
