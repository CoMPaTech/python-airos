"""Tests for the GigaBeam module."""

import json
from pathlib import Path
from typing import Any

import pytest

from airos.data import GBEBand, GigaBeamData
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
    # 60 GHz link active: common fields follow the 60 GHz radio
    assert data.wireless.active_band is GBEBand.GHZ_60
    assert data.wireless.frequency == 64800
    # AP TX (prs_sta) is downlink: AP TX (prs_sta) is downlink, peer TX is uplink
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


def test_status_main_radio_while_backup_carries_traffic() -> None:
    """Test the common fields keep describing the 60 GHz main radio."""
    status = _status()
    status["wireless"]["sta"][0]["ubond_active"] = "ath0"

    data = GigaBeamData.from_dict(AirOSGigaBeam.derived_data(status))

    assert data.wireless.active_band is GBEBand.GHZ_5
    assert data.wireless.frequency == 64800
    assert data.wireless.polling.dl_capacity == 539000
    assert data.wireless.polling.ul_capacity == 1078000


@pytest.mark.parametrize(
    ("mutate", "dl_capacity", "ul_capacity"),
    [
        pytest.param(
            lambda sta: sta.update(linked_60=False), None, None, id="60ghz-unlinked"
        ),
        # On the AP its own TX (prs_sta) is downlink, the peer's (prs_remote) uplink
        pytest.param(
            lambda sta: sta.pop("prs_sta"), None, 1078000, id="missing-prs-sta"
        ),
        pytest.param(
            lambda sta: sta["remote"].pop("prs_remote"),
            539000,
            None,
            id="missing-prs-remote",
        ),
    ],
)
def test_status_main_capacity_unknown(
    mutate: Any, dl_capacity: int | None, ul_capacity: int | None
) -> None:
    """Test main capacity is unknown (not the 5 GHz one) without a 60 GHz link."""
    status = _status()
    mutate(status["wireless"]["sta"][0])

    data = GigaBeamData.from_dict(AirOSGigaBeam.derived_data(status))

    assert data.wireless.frequency == 64800
    assert data.wireless.polling.dl_capacity == dl_capacity
    assert data.wireless.polling.ul_capacity == ul_capacity
    assert data.wireless.radio_5ghz.dl_capacity == 359000


def test_status_without_polling_capacity() -> None:
    """Test missing dcap/ucap map to None instead of failing."""
    status = _status()
    status["wireless"]["polling"] = {}

    data = GigaBeamData.from_dict(AirOSGigaBeam.derived_data(status))

    assert data.wireless.radio_5ghz.dl_capacity is None
    assert data.wireless.radio_5ghz.ul_capacity is None
    assert data.wireless.polling.dl_capacity == 539000


def test_status_reports_both_radios() -> None:
    """Test the 60 GHz and 5 GHz radios are reported separately."""
    data = GigaBeamData.from_dict(AirOSGigaBeam.derived_data(_status()))
    wireless = data.wireless

    radio_60 = wireless.radio_60ghz
    assert radio_60.linked is True
    assert radio_60.frequency == 64800
    assert radio_60.channel_width == 2160
    assert radio_60.signal == -61
    assert radio_60.snr == 11
    assert radio_60.dl_capacity == 539000
    assert radio_60.ul_capacity == 1078000
    assert radio_60.uptime == 195
    assert radio_60.connected_time == 19507
    assert radio_60.availability == 5.14

    radio_5 = wireless.radio_5ghz
    assert radio_5.linked is True
    assert radio_5.frequency == 5500
    assert radio_5.channel_width == 40
    assert radio_5.signal == -54
    assert radio_5.snr is None
    assert radio_5.dl_capacity == 359000
    assert radio_5.ul_capacity == 359000
    assert radio_5.uptime == 181
    assert radio_5.connected_time == 235047
    assert radio_5.availability == 61.95

    assert wireless.service_time == 379432
    assert wireless.link_time == 248873
    assert wireless.link_availability == 65.59
    assert data.ntpclient is not None
    assert data.ntpclient.last_sync == "2026-11-28 19:36:15"


def test_status_backup_link_active() -> None:
    """Test a dropped 60 GHz link: main values unknown, backup still reported."""
    status = _status(FIXTURE_STA)
    sta = status["wireless"]["sta"][0]
    sta["ubond_active"] = "ath0"
    sta["linked_60"] = False

    data = GigaBeamData.from_dict(AirOSGigaBeam.derived_data(status))

    assert data.wireless.active_band is GBEBand.GHZ_5
    assert data.wireless.frequency == 64800
    assert data.wireless.polling.dl_capacity is None
    assert data.wireless.polling.ul_capacity is None
    radio_60 = data.wireless.radio_60ghz
    assert radio_60.linked is False
    assert radio_60.frequency == 64800
    assert radio_60.signal is None
    assert radio_60.uptime is None
    assert radio_60.connected_time == 7463792
    radio_5 = data.wireless.radio_5ghz
    assert radio_5.linked is True
    assert radio_5.dl_capacity == 359000
    assert radio_5.signal == -52


def test_status_service_counter_6g_key() -> None:
    """Test the 60 GHz service counter is also read from the "6g" key."""
    status = _status()
    service = status["wireless"]["service"]
    service["6g"] = service.pop("60")

    data = GigaBeamData.from_dict(AirOSGigaBeam.derived_data(status))

    assert data.wireless.radio_60ghz.connected_time == 19507


def test_status_link_down() -> None:
    """Test no station and no counters: radios unlinked, values unknown."""
    status = _status()
    status["wireless"]["sta"] = []
    status["wireless"].pop("service")
    status.pop("ntpclient")

    data = GigaBeamData.from_dict(AirOSGigaBeam.derived_data(status))
    wireless = data.wireless

    assert wireless.active_band is None
    assert wireless.frequency == 64800
    assert wireless.polling.dl_capacity is None
    assert wireless.radio_60ghz.linked is False
    assert wireless.radio_5ghz.linked is False
    assert wireless.radio_60ghz.dl_capacity is None
    assert wireless.radio_5ghz.dl_capacity is None
    assert wireless.radio_5ghz.frequency == 5500
    assert wireless.radio_5ghz.availability is None
    assert wireless.service_time is None
    assert wireless.link_availability is None
    assert data.ntpclient is None


@pytest.mark.parametrize("fixture", [FIXTURE, FIXTURE_STA])
def test_status_round_trip(fixture: Path) -> None:
    """Test mapped data survives to_dict/from_dict (stored fixtures, diagnostics)."""
    data = GigaBeamData.from_dict(AirOSGigaBeam.derived_data(_status(fixture)))

    assert GigaBeamData.from_dict(data.to_dict()) == data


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
