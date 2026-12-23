"""Provide mashumaro data object for AirOSData."""

from dataclasses import dataclass, field
from enum import Enum
import ipaddress
import logging
import re
from typing import Any

from mashumaro import DataClassDictMixin
from mashumaro.config import BaseConfig

logger = logging.getLogger(__name__)

# Regex for a standard MAC address format (e.g., 01:23:45:67:89:AB)
# This handles both colon and hyphen separators.
MAC_ADDRESS_REGEX = re.compile(r"^([0-9a-fA-F]{2}[:-]){5}([0-9a-fA-F]{2})$")

# Regex for a MAC address mask (e.g., the redacted format 00:00:00:00:89:AB)
MAC_ADDRESS_MASK_REGEX = re.compile(r"^(00:){4}[0-9a-fA-F]{2}[:-][0-9a-fA-F]{2}$")


# Helper functions
def is_mac_address(value: str) -> bool:
    """Check if a string is a valid MAC address."""
    return bool(MAC_ADDRESS_REGEX.match(value))


def is_mac_address_mask(value: str) -> bool:
    """Check if a string is a valid MAC address mask (e.g., the redacted format)."""
    return bool(MAC_ADDRESS_MASK_REGEX.match(value))


def is_ip_address(value: str) -> bool:
    """Check if a string is a valid IPv4 or IPv6 address."""
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return False
    return True  # pragma: no cover


def redact_data_smart(data: dict[str, Any]) -> dict[str, Any]:
    """Recursively redacts sensitive keys in a dictionary."""
    sensitive_keys = {
        "hostname",
        "essid",
        "mac",
        "apmac",
        "hwaddr",
        "lastip",
        "ipaddr",
        "ip6addr",
        "device_id",
        "sys_id",
        "station_id",
        "platform",
    }

    def _redact(d: dict[str, Any]) -> dict[str, Any]:
        redacted_d = {}
        for k, v in d.items():
            if k in sensitive_keys:
                if isinstance(v, str) and (is_mac_address(v) or is_mac_address_mask(v)):
                    # Redact only the last part of a MAC address to a dummy value
                    redacted_d[k] = "00:11:22:33:" + v.replace("-", ":").upper()[-5:]
                elif isinstance(v, str) and is_ip_address(v):  # pragma: no cover
                    # Redact to a dummy local IP address
                    redacted_d[k] = "127.0.0.3"
                elif isinstance(v, list) and all(
                    isinstance(i, str) and is_ip_address(i) for i in v
                ):  # pragma: no cover
                    # Redact list of IPs to a dummy list
                    redacted_d[k] = ["127.0.0.3"]  # type: ignore[assignment]
                elif isinstance(v, list) and all(
                    isinstance(i, dict) and "addr" in i and is_ip_address(i["addr"])
                    for i in v
                ):  # pragma: no cover
                    # Redact list of dictionaries with IP addresses to a dummy list
                    redacted_list = []
                    for item in v:
                        redacted_item = item.copy()
                        redacted_item["addr"] = (
                            "127.0.0.3"
                            if ipaddress.ip_address(redacted_item["addr"]).version == 4
                            else "::1"
                        )
                        redacted_list.append(redacted_item)
                    redacted_d[k] = redacted_list  # type: ignore[assignment]
                else:
                    redacted_d[k] = "REDACTED"
            elif isinstance(v, dict):
                redacted_d[k] = _redact(v)  # type: ignore[assignment]
            elif isinstance(v, list):
                redacted_d[k] = [
                    _redact(item) if isinstance(item, dict) else item for item in v
                ]  # type: ignore[assignment]
            else:
                redacted_d[k] = v
        return redacted_d

    return _redact(data)


class AirOSDataClass(DataClassDictMixin):
    """A base class for all mashumaro dataclasses."""


@dataclass
class AirOSDataBaseClass(AirOSDataClass):
    """Base class for all AirOS data models."""

    class Config(BaseConfig):
        """Create base class for multiple version support."""

        alias_generator = str.upper


def _check_and_log_unknown_enum_value(
    data_dict: dict[str, Any],
    key: str,
    enum_class: type[Enum],
    dataclass_name: str,
    field_name: str,
) -> None:
    """Clean unsupported parameters with logging."""
    value = data_dict.get(key)
    if value is not None and isinstance(value, str):
        if value not in [e.value for e in enum_class]:
            logger.warning(
                "Unknown value '%s' for %s.%s. Please report at "
                "https://github.com/CoMPaTech/python-airos/issues so we can add support.",
                value,
                dataclass_name,
                field_name,
            )
            del data_dict[key]


class IeeeMode(Enum):
    """Enum definition."""

    AUTO = "AUTO"
    _11ACVHT80 = "11ACVHT80"  # On a NanoStation
    _11ACVHT60 = "11ACVHT60"
    _11ACVHT50 = "11ACVHT50"
    _11ACVHT40 = "11ACVHT40"
    _11ACVHT20 = "11ACVHT20"  # On a LiteBeam
    _11NAHT40MINUS = "11NAHT40MINUS"  # On a v6 XM
    _11NAHT40PLUS = "11NAHT40PLUS"  # On a v6 XW
    _11NGHT20 = "11NGHT20"  # On a v6 XM 900 MHz device (NanoStation loco M900)
    _11NAHT20 = "11NAHT20"  # On a PowerBeam M5 400 running v6
    _11NGHT40MINUS = "11NGHT40MINUS"  # On a v6 XM NanoStation loco M2 (2.4 GHz, HT40-)
    # More to be added when known


class DerivedWirelessRole(Enum):
    """Enum definition."""

    STATION = "station"
    ACCESS_POINT = "access_point"


class DerivedWirelessMode(Enum):
    """Enum definition."""

    PTP = "point_to_point"
    PTMP = "point_to_multipoint"


class WirelessMode(Enum):
    """Enum definition."""

    PTMP_ACCESSPOINT = "ap-ptmp"
    PTMP_STATION = "sta-ptmp"
    PTP_ACCESSPOINT = "ap-ptp"
    PTP_STATION = "sta-ptp"
    UNKNOWN = "unknown"  # Reported on v8.7.18 NanoBeam 5AC for remote.mode
    # More to be added when known


class Wireless6Mode(Enum):
    """Enum definition."""

    STATION = "sta"
    ACCESSPOINT = "ap"
    # More to be added when known


class Security(Enum):
    """Enum definition."""

    NONE = "none"
    WPA2 = "WPA2"
    # More to be added when known


class NetRole(Enum):
    """Enum definition."""

    BRIDGE = "bridge"
    ROUTER = "router"
    # More to be added when known


@dataclass
class ChainName(AirOSDataClass):
    """Leaf definition."""

    number: int
    name: str


@dataclass
class Host(AirOSDataClass):
    """Leaf definition."""

    hostname: str
    uptime: int
    power_time: int
    time: str
    timestamp: int
    fwversion: str
    devmodel: str
    netrole: NetRole
    loadavg: float | int | None
    totalram: int
    freeram: int
    temperature: int
    cpuload: float | int | None
    device_id: str
    height: int | None  # Reported none on LiteBeam 5AC

    @classmethod
    def __pre_deserialize__(cls, d: dict[str, Any]) -> dict[str, Any]:
        """Pre-deserialize hook for Host."""
        _check_and_log_unknown_enum_value(d, "netrole", NetRole, "Host", "netrole")
        return d


@dataclass
class Host6(AirOSDataClass):
    """Leaf definition."""

    hostname: str
    uptime: int
    fwversion: str
    fwprefix: str
    devmodel: str
    netrole: NetRole
    totalram: int
    freeram: int
    cpuload: float | int | None
    cputotal: float | int | None  # Reported on XM firmware
    cpubusy: float | int | None  # Reported on XM firmware

    @classmethod
    def __pre_deserialize__(cls, d: dict[str, Any]) -> dict[str, Any]:
        """Pre-deserialize hook for Host."""
        _check_and_log_unknown_enum_value(d, "netrole", NetRole, "Host", "netrole")

        # Calculate cpufloat from actuals instead on relying on near 100% value
        if (
            all(isinstance(d.get(k), (int, float)) for k in ("cpubusy", "cputotal"))
            and d["cputotal"] > 0
        ):
            d["cpuload"] = round((d["cpubusy"] / d["cputotal"]) * 100, 2)
        return d


@dataclass
class Services(AirOSDataClass):
    """Leaf definition."""

    dhcpc: bool
    dhcpd: bool
    dhcp6d_stateful: bool
    pppoe: bool
    airview: int


@dataclass
class Services6(AirOSDataClass):
    """Leaf definition."""

    dhcpc: bool
    dhcpd: bool
    pppoe: bool


@dataclass
class Airview6(AirOSDataClass):
    """Leaf definition."""

    enabled: int


@dataclass
class Firewall(AirOSDataClass):
    """Leaf definition."""

    iptables: bool
    ebtables: bool
    ip6tables: bool
    eb6tables: bool


@dataclass
class Throughput(AirOSDataClass):
    """Leaf definition."""

    tx: int
    rx: int


@dataclass
class ServiceTime(AirOSDataClass):
    """Leaf definition."""

    time: int
    link: int


@dataclass
class Polling(AirOSDataClass):
    """Leaf definition."""

    cb_capacity: int
    dl_capacity: int
    ul_capacity: int
    use: int
    tx_use: int
    rx_use: int
    atpc_status: int
    fixed_frame: bool
    gps_sync: bool
    ff_cap_rep: bool
    flex_mode: int | None = None  # Not present in all devices


@dataclass
class Polling6(AirOSDataClass):
    """Leaf definition."""

    dl_capacity: int | None = None  # New
    ul_capacity: int | None = None  # New


@dataclass
class Stats(AirOSDataClass):
    """Leaf definition."""

    rx_bytes: int
    rx_packets: int
    rx_pps: int
    tx_bytes: int
    tx_packets: int
    tx_pps: int


@dataclass
class EvmData(AirOSDataClass):
    """Leaf definition."""

    usage: int
    cinr: int
    evm: list[list[int]]


@dataclass
class Airmax(AirOSDataClass):
    """Leaf definition."""

    actual_priority: int
    beam: int
    desired_priority: int
    cb_capacity: int
    dl_capacity: int
    ul_capacity: int
    atpc_status: int
    rx: EvmData
    tx: EvmData


@dataclass
class EthList(AirOSDataClass):
    """Leaf definition."""

    ifname: str
    enabled: bool
    plugged: bool
    duplex: bool
    speed: int
    snr: list[int]
    cable_len: int


@dataclass
class GPSData(AirOSDataClass):
    """Leaf definition."""

    lat: float | int | None = None
    lon: float | int | None = None
    fix: int | None = None
    sats: int | None = None  # LiteAP GPS
    dim: int | None = None  # LiteAP GPS
    dop: float | int | None = None  # LiteAP GPS
    alt: float | int | None = None  # LiteAP GPS
    time_synced: int | None = None  # LiteAP GPS


@dataclass
class UnmsStatus(AirOSDataClass):
    """Leaf definition."""

    status: int
    timestamp: str | None = None


@dataclass
class Remote(AirOSDataClass):
    """Leaf definition."""

    device_id: str
    hostname: str
    platform: str
    version: str
    time: str
    cpuload: float | int | None
    temperature: int
    totalram: int
    freeram: int
    netrole: str
    sys_id: str
    tx_throughput: int
    rx_throughput: int
    uptime: int
    power_time: int
    compat_11n: int
    signal: int
    rssi: int
    noisefloor: int
    tx_power: int
    distance: int  # In meters
    rx_chainmask: int
    chainrssi: list[int]
    tx_ratedata: list[int]
    tx_bytes: int
    rx_bytes: int
    cable_loss: int
    ethlist: list[EthList]
    ipaddr: list[str]
    oob: bool
    unms: UnmsStatus
    airview: int
    service: ServiceTime
    mode: WirelessMode | None = None  # Investigate why remotes can have no mode set
    ip6addr: list[str] | None = None  # For v4 only devices
    height: int | None = None
    age: int | None = None  # At least not present on 8.7.11
    gps: GPSData | None = (
        None  # Reported NanoStation 5AC 8.7.18 without GPS Core 150491
    )
    antenna_gain: int | None = None  # Reported on Prism 6.3.5? and LiteBeam 8.7.8

    @classmethod
    def __pre_deserialize__(cls, d: dict[str, Any]) -> dict[str, Any]:
        """Pre-deserialize hook for Wireless."""
        _check_and_log_unknown_enum_value(d, "mode", WirelessMode, "Remote", "mode")
        return d


@dataclass
class Disconnected(AirOSDataClass):
    """Leaf definition for disconnected devices."""

    mac: str
    lastip: str
    hostname: str
    platform: str
    reason_code: int
    disconnect_duration: int
    airos_connected: bool = False  # Mock add to determine Disconnected vs Station
    signal: int | None = None  # Litebeam 5AC can have no signal


@dataclass
class Station(AirOSDataClass):
    """Leaf definition for connected/active devices."""

    mac: str
    lastip: str
    signal: int
    rssi: int
    noisefloor: int
    chainrssi: list[int]
    tx_idx: int
    rx_idx: int
    tx_nss: int
    rx_nss: int
    tx_latency: int
    distance: int  # In meters
    tx_packets: int
    tx_lretries: int
    tx_sretries: int
    uptime: int
    dl_signal_expect: int
    ul_signal_expect: int
    cb_capacity_expect: int
    dl_capacity_expect: int
    ul_capacity_expect: int
    dl_rate_expect: int
    ul_rate_expect: int
    dl_linkscore: int
    ul_linkscore: int
    dl_avg_linkscore: int
    ul_avg_linkscore: int
    tx_ratedata: list[int]
    stats: Stats
    airmax: Airmax
    last_disc: int
    remote: Remote
    airos_connected: bool = True  # Mock add to determine Disconnected vs Station


@dataclass
class Wireless(AirOSDataClass):
    """Leaf definition."""

    essid: str
    band: int
    compat_11n: int
    hide_essid: int
    apmac: str
    frequency: int
    center1_freq: int
    dfs: int
    distance: int  # In meters
    security: Security
    noisef: int
    txpower: int
    aprepeater: bool
    rstatus: int
    chanbw: int
    rx_chainmask: int
    tx_chainmask: int
    cac_state: int
    cac_timeout: int
    rx_idx: int
    rx_nss: int
    tx_idx: int
    tx_nss: int
    throughput: Throughput
    service: ServiceTime
    polling: Polling
    count: int
    sta: list[Station]
    sta_disconnected: list[Disconnected]
    ieeemode: IeeeMode
    mode: WirelessMode | None = None  # Investigate further (see WirelessMode in Remote)
    nol_state: int | None = None  # Reported on Prism 6.3.5? and LiteBeam 8.7.8
    nol_timeout: int | None = None  # Reported on Prism 6.3.5? and LiteBeam 8.7.8
    antenna_gain: int | None = None  # Reported on Prism 6.3.5? and LiteBeam 8.7.8

    @classmethod
    def __pre_deserialize__(cls, d: dict[str, Any]) -> dict[str, Any]:
        """Pre-deserialize hook for Wireless."""

        _check_and_log_unknown_enum_value(d, "mode", WirelessMode, "Wireless", "mode")

        _check_and_log_unknown_enum_value(
            d, "security", Security, "Wireless", "security"
        )

        # Ensure ieeemode/opmode are in uppercase and map opmode back into ieeemode
        d["ieeemode"] = d["ieeemode"].upper() or None
        _check_and_log_unknown_enum_value(
            d, "ieeemode", IeeeMode, "Wireless", "ieeemode"
        )

        return d


@dataclass
class Wireless6(AirOSDataClass):
    """Leaf definition."""

    essid: str
    hide_essid: int
    apmac: str
    countrycode: int
    channel: int
    frequency: int
    dfs: int
    opmode: str
    antenna: str
    chains: str
    signal: int
    rssi: int
    noisef: int
    txpower: int
    ack: int
    distance: int  # In meters
    ccq: int
    txrate: str
    rxrate: str
    security: Security
    qos: str
    rstatus: int
    cac_nol: int
    nol_chans: int
    wds: int
    aprepeater: int  # Not bool as v8
    chanbw: int
    polling: Polling6
    ieeemode: IeeeMode  # Virtual to match base/v8
    mode: Wireless6Mode | None = None
    antenna_gain: int | None = None  # Virtual to match base/v8

    @classmethod
    def __pre_deserialize__(cls, d: dict[str, Any]) -> dict[str, Any]:
        """Pre-deserialize hook for Wireless6."""
        _check_and_log_unknown_enum_value(d, "mode", Wireless6Mode, "Wireless6", "mode")
        _check_and_log_unknown_enum_value(
            d, "security", Security, "Wireless", "security"
        )

        freq = d.get("frequency")
        if isinstance(freq, str) and "MHz" in freq:
            d["frequency"] = int(freq.split()[0])

        rxrate = d.get("rxrate")
        txrate = d.get("txrate")
        d["polling"] = {  # Map to Polling6 as MBPS strings to int kbps
            "dl_capacity": int(float(rxrate) * 1000) if rxrate else 0,
            "ul_capacity": int(float(txrate) * 1000) if txrate else 0,
        }

        d["ieeemode"] = d["opmode"].upper() or None
        _check_and_log_unknown_enum_value(
            d, "ieeemode", IeeeMode, "Wireless", "ieeemode"
        )
        match = re.search(r"(\d++)\s*+dBi", d["antenna"])
        d["antenna_gain"] = int(match.group(1)) if match else None

        return d


@dataclass
class InterfaceStatus(AirOSDataClass):
    """Leaf definition."""

    plugged: bool
    tx_bytes: int
    rx_bytes: int
    tx_packets: int
    rx_packets: int
    tx_errors: int
    rx_errors: int
    tx_dropped: int
    rx_dropped: int
    ipaddr: str
    speed: int
    duplex: bool
    snr: list[int] | None = None
    cable_len: int | None = None
    ip6addr: list[dict[str, Any]] | None = None


@dataclass
class Interface6Status(AirOSDataClass):
    """Leaf definition."""

    duplex: bool
    plugged: bool
    speed: int
    snr: list[int] | None = None
    cable_len: int | None = None
    ip6addr: list[dict[str, Any]] | None = None


@dataclass
class Interface(AirOSDataClass):
    """Leaf definition."""

    ifname: str
    hwaddr: str
    enabled: bool
    status: InterfaceStatus
    mtu: int


@dataclass
class Interface6(AirOSDataClass):
    """Leaf definition."""

    ifname: str
    hwaddr: str
    enabled: bool
    status: Interface6Status
    mtu: int | None = None  # Reported unpresent on v6


@dataclass
class ProvisioningMode(AirOSDataClass):
    """Provisioning mode (local provisioning WiFi) state, empty when off.

    Observed on a NanoStation 5AC loco (v8.7.25): ``status`` goes 0 -> 1 -> 2
    while starting up, ``timeout`` counts down the seconds left (900 max).
    """

    status: int | None = None
    timeout: int | None = None

    @property
    def active(self) -> bool:
        """Return True when provisioning mode is (being) enabled."""
        return self.status is not None


@dataclass
class NtpClient(AirOSDataClass):
    """Leaf definition."""


@dataclass
class GPSMain(AirOSDataClass):
    """Leaf definition."""

    lat: float | int | None
    lon: float | int | None
    fix: int


@dataclass
class Derived(AirOSDataClass):
    """Contain custom data generated by this module."""

    mac: str  # Base device MAC address (i.e. eth0)
    mac_interface: str  # Interface derived from

    # Split for WirelessMode
    station: bool
    access_point: bool

    # Split for WirelessMode
    ptp: bool
    ptmp: bool

    role: DerivedWirelessRole
    mode: DerivedWirelessMode

    # Lookup of model_id (presumed via SKU)
    sku: str

    # Firmware major version
    fw_major: int | None = None


@dataclass
class AirOS8Data(AirOSDataBaseClass):
    """Dataclass for AirOS v8 devices."""

    chain_names: list[ChainName]
    host: Host
    genuine: str
    services: Services
    firewall: Firewall
    portfw: bool
    wireless: Wireless
    interfaces: list[Interface]
    provmode: ProvisioningMode
    ntpclient: Any
    unms: UnmsStatus
    derived: Derived
    gps: GPSData | None = (
        None  # Reported NanoStation 5AC 8.7.18 without GPS Core 150491
    )


@dataclass
class AirOS6Data(AirOSDataBaseClass):
    """Dataclass for AirOS v6 devices."""

    airview: Airview6
    host: Host6
    genuine: str
    services: Services6
    firewall: Firewall
    wireless: Wireless6
    interfaces: list[Interface6]
    unms: UnmsStatus
    derived: Derived


# GigaBeam (GBE firmware v1.x)
# Own firmware line with a status.cgi layout close to airOS 8. Kept minimal:
# only what is needed to identify the device, feed the common sensors and
# report both radios.

# 60 GHz radio. ath0 is the regular 5 GHz airMAX radio (as on airOS 8), which
# stays linked alongside it as backup; ubond0 bonds both and reports the
# active one in sta[].ubond_active.
GBE_60GHZ_IFNAME = "wlan0"
GBE_5GHZ_IFNAME = "ath0"


class GBEBand(Enum):
    """GigaBeam radio band."""

    GHZ_5 = "5ghz"
    GHZ_60 = "60ghz"


def _gbe_number(value: Any) -> int | float | None:
    """Return value when it is a (non-bool) number, else None."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return value


def _gbe_kbps(value: Any) -> int | None:
    """Convert a GigaBeam capacity in Mbps to kbps."""
    number = _gbe_number(value)
    return int(number * 1000) if number is not None else None


def _gbe_percentage(part: Any, total: Any) -> float | None:
    """Return part of total as a percentage, None when unknown."""
    numerator, denominator = _gbe_number(part), _gbe_number(total)
    if numerator is None or not denominator:
        return None
    return round(min(numerator / denominator, 1.0) * 100, 2)


@dataclass
class RadioGBE(AirOSDataClass):
    """One GigaBeam radio: the 60 GHz primary or the 5 GHz backup link.

    ``uptime`` is the current link session in seconds. ``connected_time`` is
    the device's cumulative per-band counter (wireless.service, persists over
    reboots) and ``availability`` that counter as a percentage of
    ``WirelessGBE.service_time``.
    """

    linked: bool = False
    frequency: int | None = None  # MHz
    channel_width: int | None = None  # MHz
    signal: int | None = None  # dBm
    snr: int | None = None  # dB, 60 GHz only
    dl_capacity: int | None = None  # kbps, AP to station
    ul_capacity: int | None = None  # kbps, station to AP
    uptime: int | None = None  # seconds
    connected_time: int | None = None  # seconds
    availability: float | None = None  # percentage


@dataclass
class WirelessGBE(AirOSDataClass):
    """Leaf definition.

    The 60 GHz radio is the main link and the 5 GHz radio its backup, so
    ``frequency`` and ``polling`` always describe the 60 GHz radio (as they
    describe the main radio on airOS 8). ``polling`` is None while the 60 GHz
    radio is not linked. ``active_band`` tells which radio carries the traffic
    and ``radio_60ghz``/``radio_5ghz`` hold the values per radio.
    """

    essid: str
    frequency: int  # MHz, of the 60 GHz radio (5 GHz if not reported)
    distance: int  # In meters
    polling: Polling6  # Capacity of the 60 GHz radio, see __pre_deserialize__
    antenna_gain: int | None = None
    active_band: GBEBand | None = None
    radio_60ghz: RadioGBE = field(default_factory=RadioGBE)
    radio_5ghz: RadioGBE = field(default_factory=RadioGBE)
    service_time: int | None = None  # seconds, cumulative wireless service
    link_time: int | None = None  # seconds, cumulative with any radio linked
    link_availability: float | None = None  # percentage of service_time

    @classmethod
    def __pre_deserialize__(cls, d: dict[str, Any]) -> dict[str, Any]:
        """Build per radio data and map the active radio to the common fields.

        polling dcap/ucap (Mbps) only reflect the 5 GHz airMAX radio (ath0).
        For the 60 GHz radio (wlan0) each side reports its own TX capacity in
        prs_sta and the peer's in prs_remote; downlink is AP to station, as on
        airOS 8. Capacities are converted to kbps.
        """
        if "radio_60ghz" in d:
            # Already mapped, e.g. from_dict(to_dict()) of a stored fixture
            return d

        sta = (d.get("sta") or [{}])[0] or {}
        prs_sta = sta.get("prs_sta") or {}
        prs_remote = (sta.get("remote") or {}).get("prs_remote") or {}
        prs_info = d.get("prs_info") or {}
        polling = d.get("polling") or {}
        service = d.get("service") or {}
        service_time = _gbe_number(service.get("time"))
        is_station = str(d.get("mode", "")).startswith("sta")

        local_tx = prs_sta.get("capacity")
        remote_tx = prs_remote.get("capacity")
        dl_60, ul_60 = (remote_tx, local_tx) if is_station else (local_tx, remote_tx)
        # Firmware 1.5.1 names the 60 GHz counter "6g" in the remote block
        connected_60 = service.get("60", service.get("6g"))

        radio_60 = {
            "linked": sta.get("linked_60") is True,
            "frequency": _gbe_number(prs_info.get("frequency")),
            "channel_width": _gbe_number(prs_info.get("chanbw")),
            "signal": _gbe_number(prs_sta.get("rssi_data")),
            "snr": _gbe_number(prs_sta.get("snr")),
            "dl_capacity": _gbe_kbps(dl_60),
            "ul_capacity": _gbe_kbps(ul_60),
            "uptime": _gbe_number(prs_sta.get("uptime")),
            "connected_time": _gbe_number(connected_60),
            "availability": _gbe_percentage(connected_60, service_time),
        }
        radio_5 = {
            "linked": sta.get("linked_5") is True,
            "frequency": _gbe_number(d.get("frequency")),
            "channel_width": _gbe_number(d.get("chanbw")),
            "signal": _gbe_number(sta.get("signal")),
            "dl_capacity": _gbe_kbps(polling.get("dcap")),
            "ul_capacity": _gbe_kbps(polling.get("ucap")),
            "uptime": _gbe_number(sta.get("uptime")),
            "connected_time": _gbe_number(service.get("5")),
            "availability": _gbe_percentage(service.get("5"), service_time),
        }

        active_band = {
            GBE_60GHZ_IFNAME: GBEBand.GHZ_60.value,
            GBE_5GHZ_IFNAME: GBEBand.GHZ_5.value,
        }.get(str(sta.get("ubond_active")))

        # Live link values of an unlinked radio are stale or absent
        for radio in (radio_60, radio_5):
            if not radio["linked"]:
                radio.update(
                    signal=None,
                    snr=None,
                    dl_capacity=None,
                    ul_capacity=None,
                    uptime=None,
                )

        # Common fields describe the main (60 GHz) radio
        if radio_60["frequency"] is not None:
            d["frequency"] = radio_60["frequency"]
        d["polling"] = {
            "dl_capacity": radio_60["dl_capacity"],
            "ul_capacity": radio_60["ul_capacity"],
        }
        d["active_band"] = active_band
        d["radio_60ghz"] = radio_60
        d["radio_5ghz"] = radio_5
        d["service_time"] = service_time
        d["link_time"] = _gbe_number(service.get("link"))
        d["link_availability"] = _gbe_percentage(service.get("link"), service_time)
        return d


# --- Wave (60 GHz, firmware family "wave", /api/v1.0) ---
# Built from a Wave Nano on firmware 4.1.2 (AP, PTP). The device API is
# nested; AirOSWave flattens it (see airos/wave.py) before deserializing.
# Link related fields are optional as only a connected AP has been observed.
# Capacities are reported by the device in kbps, traffic rates in bit/s
# (converted to kbps).


@dataclass
class WaveHost(AirOSDataClass):
    """Local device information."""

    hostname: str
    devmodel: str  # Product name, e.g. "Wave Nano"
    model: str  # Model id, e.g. "Wave-Nano"
    fwversion: str  # e.g. "4.1.2"
    uptime: int
    family: str = "wave"
    firmware: str | None = None  # Full build, e.g. "GMC.ipq5018.v4.1.2...."
    power_time: int | None = None
    cpuload: float | int | None = None  # Highest core usage in %
    totalram: int | None = None
    freeram: int | None = None
    temperature: int | None = None  # CPU, degrees C
    netrole: NetRole | None = None

    @classmethod
    def __pre_deserialize__(cls, d: dict[str, Any]) -> dict[str, Any]:
        """Pre-deserialize hook for WaveHost."""
        _check_and_log_unknown_enum_value(d, "netrole", NetRole, "WaveHost", "netrole")
        return d


@dataclass
class NtpClientGBE(AirOSDataClass):
    """NTP client state, last_sync as reported in device local time."""

    last_sync: str | None = None


@dataclass
class GigaBeamData(AirOSDataBaseClass):
    """Dataclass for GigaBeam (GBE firmware v1.x) devices."""

    host: Host
    services: Services
    wireless: WirelessGBE
    interfaces: list[Interface]
    derived: Derived
    ntpclient: NtpClientGBE | None = None


@dataclass
class WaveRadio(RadioGBE):
    """One Wave radio: the GigaBeam radio fields plus Wave-only extras.

    Same layout as GigaBeam (``uptime`` is the current link session,
    ``connected_time`` the radio's service uptime and ``availability`` that as
    a percentage of the radio's service time). ``snr`` has no Wave source.
    """

    name: str | None = None
    link_state: str | None = None  # e.g. "connected"
    active: bool | None = None  # Carrying traffic (backup is idle while main is up)
    eirp: int | None = None  # dBm
    tx_power: int | None = None  # Conducted, dBm
    ideal_signal: int | None = None
    remote_signal: int | None = None  # dBm, as received by the peer
    noise_floor: int | None = None
    chain_signal: list[int] | None = None
    tx_mcs: int | None = None
    rx_mcs: int | None = None
    tx_modulation: str | None = None  # e.g. "QPSK"
    rx_modulation: str | None = None
    combined_capacity: int | None = None  # kbps
    dl_link_score: int | None = None  # 0-100
    ul_link_score: int | None = None
    temperature: int | None = None
    service_downtime: int | None = None  # seconds


@dataclass
class WaveRemote(AirOSDataClass):
    """The device on the other end of the link."""

    hostname: str | None = None
    devmodel: str | None = None
    model: str | None = None
    fwversion: str | None = None
    mac: str | None = None
    uptime: int | None = None
    cpuload: float | int | None = None
    ram_usage: int | None = None  # %


@dataclass
class WaveWireless(AirOSDataClass):
    """Wireless link summary, field names and units as WirelessGBE.

    Point-to-point only: the single peer is the other end of the link.
    Downlink capacity is AP to station on both ends of the link (Wave reports
    it that way, no swap needed). ``distance`` and ``frequency`` are optional because a Wave without a
    link (or without radio data) has no value for them.
    """

    essid: str
    ap_mode: bool
    ptp_mode: bool
    polling: Polling6  # Capacity of the link, kbps
    frequency: int | None = None  # MHz, of the 60 GHz radio
    distance: int | None = None  # meters
    antenna_gain: int | None = None  # dBi, of the 60 GHz radio
    active_band: GBEBand | None = None
    radio_60ghz: WaveRadio = field(default_factory=WaveRadio)
    radio_5ghz: WaveRadio = field(default_factory=WaveRadio)
    service_time: int | None = None  # seconds
    link_time: int | None = None  # seconds with the link up
    link_availability: float | None = None  # percentage of service_time
    country: str | None = None
    carrier_dropped: bool | None = None
    combined_capacity: int | None = None  # kbps
    rx_rate: int | None = None  # kbps, current wireless traffic
    tx_rate: int | None = None  # kbps
    remote: WaveRemote | None = None


@dataclass
class WaveInterface(AirOSDataClass):
    """Network interface."""

    ifname: str
    enabled: bool
    hwaddr: str | None = None
    name: str | None = None
    type: str | None = None  # ethernet, bridge, wireless
    plugged: bool | None = None
    speed: str | None = None  # e.g. "1000-full"
    mtu: int | None = None
    rx_bytes: int | None = None
    tx_bytes: int | None = None
    rx_rate: int | None = None  # kbps
    tx_rate: int | None = None  # kbps


@dataclass
class WaveGPS(AirOSDataClass):
    """GPS state."""

    fix: bool | None = None
    sats: int | None = None
    dop: float | int | None = None
    dim: int | None = None
    lat: float | int | None = None
    lon: float | int | None = None
    alt: float | int | None = None


@dataclass
class WaveData(AirOSDataBaseClass):
    """Dataclass for Wave devices (e.g. Wave Nano)."""

    host: WaveHost
    wireless: WaveWireless
    interfaces: list[WaveInterface]
    derived: Derived
    gps: WaveGPS | None = None
