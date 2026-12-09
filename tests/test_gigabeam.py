"""Tests for the GigaBeam module."""

import json
from pathlib import Path
from typing import Any

import pytest

from airos.data import GigaBeamData
import airos.exceptions
from airos.gigabeam import AirOSGigaBeam, is_gigabeam

USERDATA = Path(__file__).parent.parent / "fixtures/userdata"
FIXTURE = USERDATA / "GigaBeam_ap-ptp_v1.4.5.json"
FIXTURE_STA = USERDATA / "GigaBeam_sta-ptp_v1.5.1.json"


def _status(fixture: Path = FIXTURE) -> dict[str, Any]:
    """Load a GigaBeam status.cgi fixture."""
    return json.loads(fixture.read_text(encoding="utf-8"))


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
    # 60 GHz link active: AP TX (prs_sta) is downlink, peer TX is uplink
    assert data.wireless.polling.dl_capacity == 539000
    assert data.wireless.polling.ul_capacity == 1078000


def test_station_status_parses_fixture() -> None:
    """Test the GigaBeam station status.cgi uses 60 GHz capacity (dl = peer TX)."""
    status = _status(FIXTURE_STA)
    sta = status["wireless"]["sta"][0]
    sta["prs_sta"]["capacity"] = 1000
    sta["remote"]["prs_remote"]["capacity"] = 1500

    data = GigaBeamData.from_dict(AirOSGigaBeam.derived_data(status))

    assert data.host.fwversion == "v1.5.1.3f54e8e6.250725.1224"
    assert data.derived.sku == "GBE"
    assert data.derived.station is True
    assert data.wireless.polling.dl_capacity == 1500000
    assert data.wireless.polling.ul_capacity == 1000000


@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(lambda sta: sta.update(ubond_active="ath0"), id="5ghz-active"),
        pytest.param(lambda sta: sta.pop("prs_sta"), id="missing-prs-sta"),
        pytest.param(
            lambda sta: sta["remote"].pop("prs_remote"), id="missing-prs-remote"
        ),
    ],
)
def test_status_falls_back_to_5ghz_capacity(mutate: Any) -> None:
    """Test dcap/ucap are used when the 60 GHz link is not active or incomplete."""
    status = _status()
    mutate(status["wireless"]["sta"][0])

    data = GigaBeamData.from_dict(AirOSGigaBeam.derived_data(status))

    assert data.wireless.polling.dl_capacity == 359000
    assert data.wireless.polling.ul_capacity == 359000


def test_status_without_polling_capacity() -> None:
    """Test missing dcap/ucap map to None instead of failing."""
    status = _status()
    status["wireless"]["polling"] = {}
    status["wireless"]["sta"] = []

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
