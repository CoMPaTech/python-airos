"""Ubiquiti airMAX GigaBeam (GBE firmware v1.x)."""

from __future__ import annotations

from typing import Any

from aiohttp import ClientSession

from .base import AirOS
from .data import GigaBeamData
from .exceptions import AirOSNotSupportedError

GIGABEAM_DEVMODEL_PREFIX = "GigaBeam"


def is_gigabeam(devmodel: str | None) -> bool:
    """Return True when the devmodel reported by the device is a GigaBeam."""
    return bool(devmodel) and str(devmodel).strip().startswith(GIGABEAM_DEVMODEL_PREFIX)


class AirOSGigaBeam(AirOS[GigaBeamData]):
    """GigaBeam connection class.

    GigaBeam runs its own firmware line (v1.x) with a status.cgi layout close
    to airOS 8. Actions not yet verified on a GigaBeam raise
    AirOSNotSupportedError, except reboot(): it is inherited from AirOS and
    left available, but has not been verified on a device yet.
    """

    def __init__(
        self,
        host: str,
        username: str,
        password: str,
        session: ClientSession,
        use_ssl: bool = True,
    ) -> None:
        """Initialize AirOSGigaBeam class."""
        super().__init__(
            data_model=GigaBeamData,
            host=host,
            username=username,
            password=password,
            session=session,
            use_ssl=use_ssl,
        )

    async def update_check(self, force: bool = False) -> dict[str, Any]:
        """Check for firmware updates. Not supported on GigaBeam."""
        raise AirOSNotSupportedError("Firmware update check not supported on GigaBeam.")

    async def stakick(self, mac_address: str | None = None) -> bool:
        """Kick a station off the AP. Not supported on GigaBeam."""
        raise AirOSNotSupportedError("Station kick not supported on GigaBeam.")

    async def provmode(self, active: bool = False) -> bool:
        """Enable/Disable provisioning mode. Not supported on GigaBeam."""
        raise AirOSNotSupportedError("Provisioning mode not supported on GigaBeam.")

    async def warnings(self) -> dict[str, Any]:
        """Get device warnings. Not supported on GigaBeam."""
        raise AirOSNotSupportedError("Device warnings not supported on GigaBeam.")

    async def progress(self) -> dict[str, Any]:
        """Get firmware progress. Not supported on GigaBeam."""
        raise AirOSNotSupportedError("Firmware progress not supported on GigaBeam.")

    async def download(self) -> dict[str, Any]:
        """Download the device firmware. Not supported on GigaBeam."""
        raise AirOSNotSupportedError("Firmware download not supported on GigaBeam.")

    async def install(self, password: str | None = None) -> dict[str, Any]:
        """Install a firmware update. Not supported on GigaBeam."""
        raise AirOSNotSupportedError("Firmware install not supported on GigaBeam.")

    async def discard(self) -> bool:
        """Discard a staged firmware. Not supported on GigaBeam."""
        raise AirOSNotSupportedError("Firmware discard not supported on GigaBeam.")
