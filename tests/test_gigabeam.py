"""Tests for the GigaBeam module."""

import json
from pathlib import Path
from typing import Any

import pytest

from airos.data import GigaBeamData
import airos.exceptions
from airos.gigabeam import AirOSGigaBeam, is_gigabeam

FIXTURE = Path(__file__).parent.parent / "fixtures/userdata/GigaBeam_ap-ptp_v1.4.5.json"


def _status() -> dict[str, Any]:
    """Load the GigaBeam status.cgi fixture."""
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    ("devmodel", "expected"),
    [
        ("GigaBeam", True),
        (" GigaBeam Plus", True),
        ("NanoStation 5AC loco", False),
        ("", False),
        (None, False),
    ],
)
def test_is_gigabeam(devmodel: str | None, expected: bool) -> None:
    """Test GigaBeam detection by devmodel."""
    assert is_gigabeam(devmodel) is expected


def test_status_parses_fixture() -> None:
    """Test the GigaBeam status.cgi parses with derived data and mapped polling."""
    data = GigaBeamData.from_dict(AirOSGigaBeam.derived_data(_status()))

    assert data.host.devmodel == "GigaBeam"
    assert data.derived.sku == "GBE"
    assert data.derived.fw_major == 1
    assert data.derived.access_point is True
    assert data.wireless.frequency == 5500
    assert data.wireless.polling.dl_capacity == 359000
    assert data.wireless.polling.ul_capacity == 359000


def test_status_without_polling_capacity() -> None:
    """Test missing dcap/ucap map to None instead of failing."""
    status = _status()
    status["wireless"]["polling"] = {}

    data = GigaBeamData.from_dict(AirOSGigaBeam.derived_data(status))

    assert data.wireless.polling.dl_capacity is None
    assert data.wireless.polling.ul_capacity is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "method",
    [
        "update_check",
        "stakick",
        "provmode",
        "warnings",
        "progress",
        "download",
        "install",
        "discard",
    ],
)
async def test_methods_not_supported(
    gigabeam_device: AirOSGigaBeam, method: str
) -> None:
    """Test unverified actions raise not supported on GigaBeam."""
    with pytest.raises(airos.exceptions.AirOSNotSupportedError):
        await getattr(gigabeam_device, method)()
