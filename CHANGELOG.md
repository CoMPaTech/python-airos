# Changelog

All notable changes to this project will be documented in this file.

## [0.8.3] - 2026-12-23

### Fixed

- Wave traffic rates (`rx_rate` / `tx_rate` of `wireless` and `interfaces`) are now in kbps as documented. The device reports them in bit/s, which was passed on unconverted, so they read 1000 times too high

### Changed

- Documented that airOS 6 also answers the public identification (`/api/v1.0/public/device`): a PowerBeam M5 400 on v6.3.24 (XW) reports `{"product": "PowerBeam M5", "model": "P5B-400", "family": "airmax-m"}`, without a firmware version. Detection is unchanged: every family except `wave` uses the airOS login with its airOS 6 fallback, and `fw_major` from the login still picks the class, since M-series hardware can also run airOS 8. Thanks `msemenkin`

## [0.8.2] - 2026-12-20

### Changed

- Wave firmware check: when the device cannot reach Ubiquiti's firmware server, this is logged at debug level instead of warning (the raised `AirOSDeviceConnectionError` already tells the caller). Home Assistant's upcoming Wave support (already in the hAirOS custom integration) checks every Wave once a day, so a Wave without internet access no longer logs a warning every day

### Added

- `SUPPORTED_DEVICES.md` lists reported devices: models users confirmed working without sharing data, kept in `REPORTED` in `script/generate_supported_devices.py`. Starts with the PowerBeam 5AC (`PBE-5AC-Gen2`) and PowerBeam 5AC 620 (`PBE-5AC-620`), confirmed by Home Assistant users
- `SUPPORTED_DEVICES.md` shows which firmware families the Home Assistant integration supports, and marks devices of a family it doesn't support yet (Wave)

## [0.8.1] - 2026-12-19

### Added

- `async_get_identification(host, session)` in `airos.base` returns the device's unauthenticated identification (`/api/v1.0/public/device`: `family`, `model`, `product`, ...) or `None`. Wave reports family `wave`, airOS 8 reports `airmax-ac` (seen on a NanoStation 5AC loco). A host that refuses the connection or cannot be resolved raises `AirOSDeviceConnectionError` right away; a timeout returns `None` after `IDENTIFY_TIMEOUT` (the airOS login is then tried). Reads at most `IDENTIFY_MAX_BYTES` (64 KiB) of the answer
- `get_device_class(device_data)` in `airos.helpers` returns the client class (`AirOS6`, `AirOS8`, `AirOSGigaBeam` or `AirOSWave`) for the data `async_get_firmware_data` returns, so callers no longer combine `family`, `is_gigabeam()` and `fw_major` themselves

### Changed

- `async_get_firmware_data` reads the public identification first and picks the path from it: `wave` uses the Wave login, everything else (airOS 8, and devices without an identification such as airOS 6) uses the airOS login, which still falls back to airOS 6; GigaBeam is still recognised by model. A Wave no longer gets a failed airOS login, and a failed airOS login (wrong password, timeout) no longer triggers a Wave probe
- A failed request (HTTP error status) is logged at debug level instead of error; the raised exception already tells the caller. For example, the `404` that airOS 6 answers on `/api/auth` before its own login no longer shows as an error at every setup

### Removed

- `async_is_wave` and `WAVE_PROBE_TIMEOUT` from `airos.wave`, which were only in 0.8.0: use `async_get_identification` (family `wave`) and `IDENTIFY_TIMEOUT` from `airos.base`

## [0.8.0] - 2026-12-18

### Added

- Support for Ubiquiti Wave devices (Wave firmware, verified on a Wave Nano running 4.1.2 as PTP access point) through the new `AirOSWave` class returning `WaveData`, login and status only, point-to-point links
- `WaveData` follows the GigaBeam layout: `wireless.radio_60ghz` / `radio_5ghz` (`WaveRadio`, a `RadioGBE` with Wave-only extras such as MCS, link score, EIRP and remote signal), `active_band` (`GBEBand`), `polling` link capacity, `antenna_gain`, `service_time` / `link_time` / `link_availability`, plus link traffic `rx_rate` / `tx_rate`
- `async_get_firmware_data` probes for a Wave device whenever the airOS login or status fails (401, 404, HTML page, ...) and returns a new `family` key: `"wave"` or `"airos"`. The probe uses a 10 s timeout. Replaced in 0.8.1 by a better approach: detection reads the public identification first, and the probe helpers `async_is_wave` and `WAVE_PROBE_TIMEOUT` were removed
- `Wave Nano` (`Wave-Nano`) SKU in the model map
- Wave detection also returns `devmodel` (added to `DetectDeviceData` in 0.7.0)
- Opt-in Wave firmware check (experimental, the online update check is expected to change in a later release): with `AirOSWave(..., online_update_check=True)`, `update_check()` lets the device fetch Ubiquiti's firmware list through its HTTPS proxy, as the Wave web UI does (the library host contacts no third party), and returns the airOS update check keys; off by default (raises `AirOSNotSupportedError`). `async_wave_update_check()` makes the same check from the caller's host for a known firmware build
- `AirOSWave.raw_status()` only passes on the configuration fields the model uses, so no configured secret leaves the library
- `SUPPORTED_DEVICES.md`: firmware families with their class and supported calls (read from the code), the devices tested through fixtures (firmware versions and setups) and all known models with their SKU. Generated by `script/generate_supported_devices.py`, kept up to date by a pre-commit hook
- `SUPPORTED_DEVICES.md` credits who shared each device's data; `CONTRIBUTE.md` now points there instead of keeping its own list
- `script/generate_ha_fixture.py` handles Wave raw state, fixtures `airos_wave_nano_ap-ptp.json` and `airos_wave_nano_sta-ptp.json` (both ends of one PTP link)

### Changed

- `status()` now uses `raw_status()` to fetch the device state (no behaviour change for airOS)
- README: covers GigaBeam and Wave, links to `SUPPORTED_DEVICES.md` for supported calls, fixed the usage example (`stakick` on the right object, `login()` returns nothing) and badge links
- CI: the verify workflow also runs on pull requests (so on PRs from forks too); TestPyPI publishing only runs on push

## [0.7.0] - 2026-12-10

### Added

- Initial support for airMAX GigaBeam devices (#291). GigaBeam runs its own firmware line (v1.x, not airOS 6/8), so it gets a separate `AirOSGigaBeam` class with a minimal `GigaBeamData` model (host, services, interfaces and the common wireless values; link capacity mapped to `polling.dl_capacity`/`ul_capacity`: the 60 GHz capacity when that radio carries the link, otherwise the 5 GHz airMAX `dcap`/`ucap`). Firmware update, `stakick`, `provmode` and warnings raise `AirOSNotSupportedError` until verified on a device
- `is_gigabeam()` helper and `devmodel` in `async_get_firmware_data()` so callers can select the right class (GigaBeam is detected by model, not by `fw_major`)
- GigaBeam SKUs (`GBE`, `GBE-LR`, `GBE-Plus`)
- GigaBeam reports both radios: `wireless.radio_60ghz` and `wireless.radio_5ghz` (linked, frequency, channel width, signal, SNR, capacity, current link uptime, cumulative connected time and availability) plus `active_band`, `service_time`, `link_time`/`link_availability` and `ntpclient.last_sync`. `wireless.frequency` and `wireless.polling` always describe the 60 GHz main radio (capacity unknown while it is not linked), the 5 GHz radio is reported as backup in `radio_5ghz`

## [0.6.16] - 2026-11-22

### Fixed

- Keep an explicit port and bracket IPv6 literals in the device host (e.g. `https://10.0.0.1:8443`, `fe80::1`); previously the port was dropped
- airOS v6 login fallback from `AirOS8`/`async_get_firmware_data` now raises `AirOSDeviceConnectionError` / `AirOSTLSCompatibilityError` instead of leaking raw aiohttp errors
- CI: TestPyPI publish no longer fails when a branch push already uploaded the same version (stale JSON API cache)

### Changed

- `stakick()` returns `False` unless the device replies `status: 0`, and `provmode()` returns `False` unless it replies `ok: true`. Before, both returned `True` on any HTTP 200 (verified against a NanoStation 5AC loco on v8.7.25)
- `AirOS8Data.provmode` is now a typed `ProvisioningMode` (`status`, `timeout` and an `active` property) instead of `Any`
- Replaced ten long-skipped tests with HTTP flow tests against an in-process fake device, covering login, v6 fallback, status errors, stakick, provmode, reboot and `helpers`

## [0.6.15] - 2026-11-22

### Fixed

- Support `11NGHT40MINUS` wireless mode on airOS 6 2.4 GHz devices (NanoStation loco M2 in 11ng HT40-) (#286)

## [0.6.14] - 2026-11-15

### Fixed

- Firmware download and install now check the device response and raise `AirOSFirmwareDownloadError` / `AirOSFirmwareInstallError` instead of silently succeeding (#282)
- Firmware download uses a longer request timeout as the device only responds once the image is downloaded and staged

### Added

- firmware_staged to read the staged firmware state from the device warnings
- discard to remove a staged firmware image

## [0.6.13] - 2026-10-17

### Added

- Add support for IsoStation 5AC as reported by firmware v8 (`ISO Station 5AC`)

## [0.6.12] - 2026-09-06

### Added

- v6 wireless mode `11NAHT20`

## [0.6.10] & [0.6.11] - 2026-07-05

### Added

- PEP 740 digital attestations (astral workaround until uv publish handles this)
- Pin Github actions

## [0.6.9] - 2026-06-23

### Added

- Add support for open wireless security (tnx @Wackymax)

## [0.6.8] - 2026-05-26

### Added

- Introduce TLS adjustment for legacy v6 devices

## [0.6.7] - 2026-05-21

### Added

- Add support for NanoStation loco M2

## [0.6.5] - 2026-04-28

### Added

- Add support for NanoStation loco M900

## [0.6.4] - 2026-02-13

### Added

- Re-added reboot functionality

## [0.6.3] - 2026-01-25

### Changed

- Add LBE-5AC-23 (tnx @ecodina)

## [0.6.2] - 2026-01-12

### Changed

- Migrated pre-commit to prek

## [0.6.1] - 2026-01-03

### Added

- Provisional adding LiteAP AC as a mapping towards the full model name

## [0.6.0] - 2025-10-22

Major thanks to user HJ@discord for putting up with testing and dustball62 for confirming

### Added

- Support for v6 firmware XM models using a different login path (XW already was successful)
- Calculated cpuload on v6 if values available (to prevent reporting close to 100%)
- Fix frequency on v6 firmware (if value is cast as a string ending in MHz)
- Added tx/rx rates for v6 as capacity (throughput is available in v6 web interface, but probably through counters, so not yet available)
- Fixed ieeemode (v8) vs opmode (v6) mapped back to IeeeMode enum
- Derived antenna_gain (v8) from antenna (v6 string)
- Improved internal workings and firmware detection

## [0.5.6] - 2025-10-11

### Added

- Model name (devmodel) to SKU (product code) mapper for model_id and model_name matching in Home Assistant

## [0.5.5] - 2025-10-05

### Changed

- Change login from json_data to form_data for v6 login

## [0.5.4] - 2025-10-01

### Added

- Alternate/pre-decessing login url for v6

## [0.5.3] - 2025-09-26

### Changed

- Improved unauthorized and forbidden handling

## [0.5.1] - 2025-08-31

### Changed

- Created a base class based on AirOS8 for both v6 and v8 to consume increasing mypy options for consumption

## [0.5.0] - Not released

Initial support for firmware 6

### Added

- Add logging redacted data on interface [issue](https://github.com/home-assistant/core/issues/151348)
- W.r.t. reported NanoBeam 8.7.18; Mark mtu optional on interfaces
- W.r.t. reported NanoStation 6.3.16-22; Provide preliminary status reporting

## [0.4.4] - 2025-08-29

### Changed

- Made signal in Disconnected optional as reported on LiteBeam 8.7.15

## [0.4.3] - 2025-08-22

### Changed

- Made antenna_gain and nol_* optional as reported on  Prism and LiteBeam 8.7.8 support

## [0.4.2] - 2025-08-17

### Changed

- Aligned quality targets either improved or tagged

## [0.4.1] - 2025-08-17

### Changed

- Further refactoring of the code (HA compatibility)

## [0.4.0] - 2025-08-16

### Added

- Refactoring of the code (DRY-ing up)
- Documentation on available class functions
- Added the additional firmware update related functions

## [0.3.0] - 2025-08-15

### Added

- Implementation of `[AP|Sta]-[MODE]` to Enums.
- Added update check (non-forced) endpoint
- Added warnings fetch endpoint

## [0.2.11] - 2025-08-14

### Changed

- Addition of more fixtures (thanks @Zrzyck)

## [0.2.10] - 2025-08-13

### Changed

- Maintenance chores
- Added pylint and pytest (and applicable changes)

## [0.2.9] - 2025-08-12

### Changed

- Bug Fixes
  - More consistent error handling across login, status, stakick, and provmode; login now returns False when an auth token is missing. Improved discovery transport setup and resilience.
- Refactor
  - Tightened type hints and clarified method signatures for predictable return types and safer usage.
- Tests
  - Substantially expanded coverage, especially for discovery edge cases and error paths.
- Chores
  - Enabled type checking in CI and gated coverage on it; added pre-commit hook and supporting environment script; updated test dependencies.

## [0.2.8] - 2025-08-12

### Changed

- Improved exception handling
- GPS data optional (reported on NanoStation via HA Core Issue 150491)

## [0.2.7] - 2025-08-08

### Added

- Added support for 8.7.11 NanoStation not having 'age' in the 'remote'(s)
- Added debugging script for pinpointing issues in the dataclass

## [0.2.6] - 2025-08-06

### Added

- Added redaction of data in exceptions when requesting `status()`
- Additional settings in dataclass (HA Core Issue 150118)
- Added 'likely' mocked fixture for above issue
- Added additional devices (see [Contributing](CONTRIBUTE.md) for more information)

### Changed

- Changed name and kwargs for discovery function

## [0.2.5] - 2025-08-05

### Added

- Added booleans determining station/accesspoint and PTP/PTMP in derived subclass

## [0.2.4] - 2025-08-03

### Added

- Added support handling a LiteBeam 5AC, including new wireless and IEEE mode options and allowing for unset height.

## [0.2.3] - 2025-08-02

### Changed

- Fixed callback function to async.
- Added changelog.

## [0.2.2] - 2025-08-02

### Changed

- Added a method to control provisioning mode for AirOS devices.
- Introduced a high-level asynchronous device discovery function for AirOS devices.
- Standardized class, exception, and log naming from "Airos" to "AirOS" across the codebase.
- Renamed enum members in WirelessMode for improved clarity.
- Updated tests and fixtures to use new naming conventions and to cover new discovery functionality.

## [0.2.1] - 2025-08-02

### Added

- Added a new field to device status data showing the MAC address and interface name of the primary enabled interface.

### Changed

- Updated wireless fixture data to reflect the correct access point MAC address.

## [0.2.0] - 2025-07-28

### Added

- Added UDP-based discovery for Ubiquiti airOS devices, enabling automatic detection and information retrieval from devices on the network.
- Introduced detailed error handling and new exception types for discovery-related issues.
- Improved code consistency by standardizing logger variable naming.
- Added a script to generate mock discovery packet fixtures for testing.
- Introduced comprehensive tests for the new device discovery functionality.

## [0.1.8] - 2025-07-28

### Added

- Improved device connection status reporting with clearer distinction between connected and disconnected devices.
- Enhanced status information for UNMS connectivity.
- Clarified descriptions for connected and disconnected device states.

## [0.1.7] - 2025-07-27

### Changed

- Improved login error handling by providing a clear error message when authentication is denied.

## [0.1.6] - 2025-07-26

### Changed

- Renamed the AirOS data class to clarify its association with AirOS v8 devices.
- Updated documentation to specify support for AirOS v8 devices.
- Adjusted import statements to reflect the class renaming.

## [0.1.5] - 2025-07-23

### Changed

- Improved handling of unknown or invalid enum values in device data by logging and removing them during data processing, reducing the chance of errors.
- Streamlined warning logging for device status, ensuring warnings are logged immediately rather than being cached.
- Simplified internal data handling and validation logic for device configuration fields.

## [0.1.4] - 2025-07-22

### Changed

- Improved warning handling to ensure each unique warning is only logged once per session.
- Added support for a new wireless mode labeled "AUTO".
- Enhanced warning messages to prompt users to report unknown remote wireless modes.

## [0.1.3] - 2025-07-22

### Changed

- Updated device status retrieval to always return structured data instead of raw JSON.

### Removed

- Dropped JSON output
- Removed a redundant test related to JSON status output.

## [0.1.2] - 2025-07-22

### Added

- Introduced a comprehensive and strongly typed data model for AirOS device data, enabling structured parsing and validation.
- The device status method now supports returning either a structured object or raw JSON, with improved warning handling for unknown values.
- Updated the README to include an example that prints the wireless mode from the device status.
- Added new test to verify device status retrieval returns structured data objects alongside existing JSON-based tests.

### Changed

- Updated dependencies to include mashumaro and removed asyncio.
- Bumped project version to 0.1.2.
- Changed output/returns from JSON to mashumaro (tnx @joostlek)

## [0.1.1] - 2025-07-21

### Added

- Error/exception handling and raising

## [0.1.0] - 2025-07-20

### Changed

- Improve station reconnect

## [0.0.9] - 2025-07-19

### Added

- Add tests
- Add station reconnect (`stakick`)

## [0.0.8] - 2025-07-16

### Changed

- Reworked exceptions

## [0.0.7] - 2025-07-16

### Changed

- Adjust function returns

## [0.0.6] - 2025-07-16

### Added

- Revert setting verify_ssl, leaving it up to the ingestor to set session

## [0.0.5] - 2025-07-15

### Add

- Add basic testing
- Add renovate for chores

## [0.0.4] - 2025-07-13

### Added

- Improve session handling and ssl, bump version
- Add `pre-commit`, prep `uv`
- Add more actions and pypi publishing
- Switch pypi publishing to Trusted Publishing
- Ensure environment and permissions improving publishing
- Actions and pypi

## [0.0.1] - 2025-07-13

### Added

- Initial commits
