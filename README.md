<div align="center">
<img src="https://github.com/home-assistant/brands/blob/master/core_brands/ubiquiti/icon.png?raw=true" alt="Ubiquiti airOS Logo" width="150" />
<h1>python-airos</h1>
<p>An asynchronous Python module to interact with Ubiquiti airOS, GigaBeam and Wave devices, emulating a web browser client.</p>
</div>

<div align="center">

</div>

[![Maintenance](https://img.shields.io/badge/Maintained%3F-yes-green.svg)](https://github.com/compatech/python-airos)
[![CodeRabbit.ai is Awesome](https://img.shields.io/badge/AI-orange?label=CodeRabbit&color=orange&link=https%3A%2F%2Fcoderabbit.ai)](https://coderabbit.ai)
[![renovate maintained](https://img.shields.io/badge/maintained%20with-renovate-blue?logo=renovatebot)](https://github.com/compatech/python-airos/issues/8)

[![PyPI version fury.io](https://badge.fury.io/py/airos.svg)](https://pypi.python.org/pypi/airos/)
[![Latest release](https://github.com/compatech/python-airos/workflows/Latest%20release/badge.svg)](https://github.com/compatech/python-airos/actions)
[![Newest commit](https://github.com/compatech/python-airos/workflows/Latest%20commit/badge.svg)](https://github.com/compatech/python-airos/actions)

[![CodeFactor](https://www.codefactor.io/repository/github/compatech/python-airos/badge)](https://www.codefactor.io/repository/github/compatech/python-airos)
[![codecov](https://codecov.io/gh/compatech/python-airos/graph/badge.svg?token=WI5K2IZWNS)](https://codecov.io/gh/compatech/python-airos)

[![Quality Gate Status](https://sonarcloud.io/api/project_badges/measure?project=CoMPaTech_python-airos&metric=alert_status)](https://sonarcloud.io/summary/new_code?id=CoMPaTech_python-airos)
[![Technical Debt](https://sonarcloud.io/api/project_badges/measure?project=CoMPaTech_python-airos&metric=sqale_index)](https://sonarcloud.io/summary/new_code?id=CoMPaTech_python-airos)
[![Code Smells](https://sonarcloud.io/api/project_badges/measure?project=CoMPaTech_python-airos&metric=code_smells)](https://sonarcloud.io/summary/new_code?id=CoMPaTech_python-airos)

# Overview

`python-airos` or [`airos`](https://pypi.org/projects/airos) from pypi is an asynchronous Python library designed to programmatically interact with Ubiquiti airOS devices (firmware 6 and 8), airMAX GigaBeam and Wave devices. It mimics a web browser client to fetch device status, configuration, and perform actions like kicking connected stations.

This library powers the [Home Assistant](https://www.home-assistant.io) core integration for these devices.

More details on the integration can be found on the [Ubiquiti UISP airOS](https://www.home-assistant.io/integrations/airos/) page. To add airOS directly feel free to use the button below:

[![Open your Home Assistant instance and show your integrations.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/_change/?redirect=config_flow_start%2F%3Fdomain%3Dairos)

## Features

- Asynchronous Operations: Built with `asyncio` and `aiohttp` for non-blocking I/O, which is perfect for integrations and background tasks.
- Client Emulation: Authenticates and interacts with airOS devices by emulating a client browser, ensuring a high degree of compatibility.
- Data Retrieval: Fetches comprehensive device status information, including:
  - Wireless mode and signal strength.
  - Connected stations and their statistics.
  - System information and uptime.
- Device Control: Provides methods to perform actions, such as reconnecting/kicking a connected wireless station and rebooting the device itself.
- Discovery of airOS devices on your local network (by listening to announcements these devices broadcast).

See [SUPPORTED_DEVICES.md](SUPPORTED_DEVICES.md) for the supported firmware families, which calls each supports, and the devices we test against.

## Installation

You can install python-airos from PyPI using pip:

```Bash
pip install airos
```

## Usage

Here is a more detailed example of how to use the library to connect, fetch status, and perform an action on an airOS device.

```Python
import aiohttp
import asyncio
from airos.airos6 import AirOS6, AirOS6Data
from airos.airos8 import AirOS8, AirOS8Data
from airos.gigabeam import AirOSGigaBeam, GigaBeamData, is_gigabeam
from airos.helpers import DetectDeviceData, async_get_firmware_data
from airos.wave import AirOSWave, WaveData


async def main():
    """Main function to demonstrate library usage."""
    # Create an aiohttp session with SSL verification disabled.
    # Be cautious with this setting; it's useful for self-signed certificates
    # but not recommended for production environments without proper validation.
    session = aiohttp.ClientSession(connector=aiohttp.TCPConnector(verify_ssl=False))

    # Connection data
    conn_data = {
        "host": "192.168.1.2",
        "username": "ubnt",
        "password": "password",
        "session": session,
    }

    device_data: DetectDeviceData = await async_get_firmware_data(**conn_data)
    airos_class: type[AirOS8 | AirOS6 | AirOSGigaBeam | AirOSWave] = AirOS8
    AirOSDataDetect = AirOS8Data | AirOS6Data | GigaBeamData | WaveData

    # GigaBeam runs its own firmware line (v1.x), detect it by model first
    if is_gigabeam(device_data["devmodel"]):
        airos_class = AirOSGigaBeam
    elif device_data["family"] == "wave":
        # Wave devices (e.g. Wave Nano) are not airOS, see AirOSWave below
        airos_class = AirOSWave
    elif device_data["fw_major"] == 6:
        airos_class = AirOS6

    # Initialize the AirOS device object.
    airos_device = airos_class(**conn_data)

    try:
        # Step 1: Login to the device.
        await airos_device.login()
        print("Login successful")

        # Step 2: Fetch the device status.
        status_data = await airos_device.status()
        print("\n--- Device Status ---")
        print(f"Device Name: {status_data.host.hostname}")
        print(f"Wireless Role: {status_data.derived.role.value}")
        print(f"Wireless Mode: {status_data.derived.mode.value}")
        print(f"Firmware Version: {status_data.host.fwversion}")

        # Fetch and display connected stations (only modelled for airOS 8)
        if isinstance(status_data, AirOS8Data) and status_data.wireless.sta:
            print("\n--- Connected Stations ---")
            for station in status_data.wireless.sta:
                print(f"  - MAC: {station.mac}")
                print(f"    Signal: {station.signal} dBm")
                print(f"    Uptime: {station.uptime} seconds")

        # Step 3: Perform an action, e.g., kick a station.
        # Replace '01:23:45:67:89:AB' with the MAC address of a station to kick.
        # kick_result = await airos_device.stakick("01:23:45:67:89:AB")
        # print(f"\nKick station result: {kick_result}")

    except Exception as e:
        print(f"An error occurred: {e}")
    finally:
        # Ensure the aiohttp session is closed properly.
        await session.close()


if __name__ == "__main__":
    asyncio.run(main())
```

## Supported API classes and calls

Which calls each class supports is listed in [SUPPORTED_DEVICES.md](SUPPORTED_DEVICES.md#firmware-families); calls that are not supported raise `AirOSNotSupportedError`.

Note: GigaBeam devices run their own firmware line (v1.x, not airOS 6 or 8). `async_get_firmware_data` returns their `devmodel`, use `is_gigabeam()` to select `AirOSGigaBeam`.

Note: Wave devices (e.g. Wave Nano, 60 GHz with 5 GHz backup) run Wave firmware, not airOS. `AirOSWave` supports login and status (point-to-point links), plus an opt-in firmware update check; other calls raise `AirOSNotSupportedError`. `async_get_firmware_data` reports them with `family == "wave"` (airOS devices report `"airos"`), always choose the class on `family` before `fw_major`.

### Classes

- `airos.data` provides the [mashumaro](https://pypi.org/project/mashumaro/) based dataclasses returned by `status()`: `AirOS8Data`, `AirOS6Data`, `GigaBeamData` and `WaveData`
- `airos.discovery` provides `AirOSDiscoveryProtocol` for the actual discovery, we recommend to use the `async_discover_devices` function for consumption as described below

### Calls

- `airos.airos8`: initializes with `host: str, username: str, password: str, session: aiohttp.ClientSession`

  - `login()`: Authenticates with the device.
  - `status()`: Fetches a comprehensive dictionary of the device's status and statistics.
  - `warnings()`: Retrieves warning status dict.

  - `stakick(mac_address: str)`: Disconnects a specific station by its MAC address.
  - `reboot()`: Reboots the device.
  - `provmode(active: bool = False)`: Enables or disables the provisioning mode.

  - `update_check(force: bool = False)`: Checks if new firmware has been discovered (or force to force check).

  - `download()`: Starts downloading (not installing) new firmware.
  - `progress()`: Fetches the firmware download (not install!) progress.
  - `install()`: Installs the new firmware.

- `airos.airos6`: `AirOS6` and `airos.gigabeam`: `AirOSGigaBeam` initialize like `airos.airos8`

  - `login()` and `status()` as above, returning `AirOS6Data` or `GigaBeamData`. `reboot()` is not blocked on these, but has not been verified on a device.
  - `AirOSGigaBeam.status()` reports both radios (`wireless.radio_60ghz` / `radio_5ghz`) and the `active_band`.

- `airos.wave`: `AirOSWave` initializes like `airos.airos8`, plus the keyword-only `online_update_check` (default `False`)

  - `login()`: Authenticates with the device (`/api/v1.0/user/login`, session token in the `x-auth-token` header).
  - `status()`: Returns `WaveData`: `host`, `wireless` (the GigaBeam layout: `radio_60ghz` / `radio_5ghz`, `active_band`, `polling` link capacity, distance, availability, plus Wave-only values such as MCS, link score and the `remote` peer), `interfaces`, `gps` and the same `derived` block as airOS.
  - `raw_status()`: The combined raw `/device`, `/statistics` and `/interfaces` responses, plus only the configuration fields the model uses (hostname, network mode, country, and id / AP / PTP mode / SSID per wireless interface).
  - `async_is_wave(host, session, use_ssl)`: Returns `True` when the host answers the unauthenticated Wave device endpoint.
  - `update_check()`: Off by default (raises `AirOSNotSupportedError`); with `online_update_check=True` it asks the device to fetch Ubiquiti's firmware list (`fw-update.ubnt.com`) through its HTTPS proxy (`/api/v1.0/tools/proxy/https`), exactly as the Wave web UI does, so the library host contacts no third party. Returns `{"update": True, "version", "checksum", "date", "url", "changelog"}` or `{"update": False, "version"}`. Raises `AirOSDeviceConnectionError` when the device cannot reach the server (the device then answers HTTP 500, e.g. when it has no gateway or DNS configured).
  - `async_wave_update_check(session, firmware)`: The same check made from the caller's host instead, for a known firmware build string (`host.firmware` in `WaveData`). It contacts Ubiquiti's server directly, so only use it when that is wanted, with a certificate-verifying session.

- `airos.discovery`
  - `async_discover_devices(timeout: int)` mainly for consumption by HA's `config_flow` returning a dict mapping mac-addresses to discovered info.

#### Information

##### Update

Will return either ```{"update": False}``` or the full information regarding the available update:

```json
{"checksum": "b1bea879a9f518f714ce638172e3a860", "version": "v8.7.19", "security": "", "date": "250811", "url": "https://dl.ubnt.com/firmwares/XC-fw/v8.7.19/WA.v8.7.19.48279.250811.0636.bin", "update": True, "changelog": "https://dl.ubnt.com/firmwares/XC-fw/v8.7.19/changelog.txt"}
```

##### Progress

If no progress to report ```{"progress": -1}``` otherwise a positive value between 0 and 100.

##### Install

Only a positive outcome is expected from the user experience; the call should return:

```json
{
    "ok": true,
    "code": 0
}
```

#### Warnings

Will respond with something like:

```json
{
    "isDefaultPasswd": false,
    "customScripts": false,
    "isWatchdogReset": 0,
    "label": 0,
    "chAvailable": false,
    "emergReasonCode": -1,
    "firmware": {
        "isThirdParty": false,
        "version": "",
        "uploaded": false
    }
}
```

## Contributing

We welcome contributions as well as additional codeowners to python-airos.

Data from your device helps the most: see [CONTRIBUTE.md](CONTRIBUTE.md) for how to share it safely. Everyone who did is credited in [SUPPORTED_DEVICES.md](SUPPORTED_DEVICES.md#tested-devices).
