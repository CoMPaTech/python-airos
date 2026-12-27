# Agent guide for python-airos

Async Python library (`airos` on PyPI) for Ubiquiti airOS, airMAX GigaBeam and Wave devices. Its main consumer is the Home Assistant core integration (`homeassistant/components/airos`), which pins an exact version. Anything that changes the data models or exceptions also needs a change in HA.

## Layout

- `airos/base.py`: `AirOS` base class (login, `_request_json`, `status()`, `raw_status()`, `derived_data()`, firmware calls).
- One class per firmware family:

  | Family | Class | Data model | Detected by |
  | --- | --- | --- | --- |
  | airOS 8 | `AirOS8` (`airos/airos8.py`) | `AirOS8Data` | `fw_major == 8` |
  | airOS 6 | `AirOS6` (`airos/airos6.py`) | `AirOS6Data` | `fw_major == 6` |
  | GigaBeam (firmware v1.x) | `AirOSGigaBeam` (`airos/gigabeam.py`) | `GigaBeamData` | `is_gigabeam(devmodel)` |
  | Wave (`/api/v1.0` JSON API) | `AirOSWave` (`airos/wave.py`) | `WaveData` | `family == "wave"` |

- `airos/helpers.py`: `async_get_firmware_data()` detects the device. Callers choose the class on `family`, then `is_gigabeam()`, then `fw_major`.
- `airos/data.py`: mashumaro dataclasses. An unknown enum value is logged with a request to report it, then dropped; on a required field the parse fails, on purpose: the library reads what it supports, and the value gets added as a member.
- `airos/model_map.py`: product name to SKU. `SITE_MODELS` comes from the Ubiquiti store, `MANUAL_MODELS` from names that devices report. `tests/test_model_map.py` asserts the count.
- `REVIEW.md`: the review checklist; `.claude/agents/reviewer.md`: the review agent for Claude Code. See [Review before you push](#review-before-you-push).

## Conventions

- **60 GHz devices share the GigaBeam layout:** `wireless.radio_60ghz` / `radio_5ghz` (`RadioGBE`), `active_band` (`GBEBand`), `polling` capacity, `link_availability`.
  - Capacities and rates are in kbps.
  - Downlink always means AP to station, whichever end is queried.
  - A new 60 GHz family subclasses these types rather than inventing new field names, so HA can reuse its sensors.
- **The 5 GHz radio is a fallback, not a second link:** the 60 GHz radio is the main link and the 5 GHz radio stays linked alongside it as backup, taking over the traffic when 60 GHz drops (rain, obstruction).
  - `wireless.frequency` and `wireless.polling` always describe the 60 GHz radio, as they describe the main radio on airOS 8.
  - While the 60 GHz radio is not linked, `polling` is `None`. It is never filled in with the 5 GHz values.
  - A fallback shows as `active_band == GBEBand.GHZ_5` with `radio_60ghz.linked` false. The backup's own values stay in `radio_5ghz`.
  - Report both radios whatever the active band, so HA can show the 60 GHz link going down and the backup carrying traffic.
  - Known gap: `AirOSWave` fills `polling` from the device's link-level capacity, which matches the 60 GHz radio in the captured data. There is no capture of a Wave in fallback yet, so check this against the rule above when one turns up.
- **Unsupported calls:** a method whose body (after the docstring) is only `raise AirOSNotSupportedError(...)` counts as not supported. A guarded raise at the top of the body counts as opt-in. `script/generate_supported_devices.py` reads this from the code, so keep that shape.
- **No outbound internet by default:** the library never contacts a third party (e.g. Ubiquiti's firmware server) unless the caller opts in explicitly.
  - Prefer what the device reports itself.
  - Unauthenticated detection probes use a short `aiohttp.ClientTimeout`.
- **Firmware update checks (rework planned):** airOS 8 uses the device's own check, and GigaBeam doesn't support one yet.
  - Wave's `online_update_check=True` lets the device fetch the list through its HTTPS proxy. This is Wave's equivalent of the airOS 8 built-in check. Core HA doesn't support Wave yet (see `NOT_IN_HA` in `script/generate_supported_devices.py`), but the hAirOS custom integration turns the check on for every Wave and core's Wave support will do the same. A Wave without internet access fails every check: that is logged at debug level only, and the update entity shows as unavailable.
  - `async_wave_update_check()` (the lookup runs from the caller's host) is experimental and unused by HA.
  - Planned: one opt-in setting with the same meaning for every family. It prefers the device's own check or proxy, and allows a lookup from the library host only when the caller opts in, for devices without internet access of their own (e.g. a remote site or a closed management network). Results keep the airOS keys (`update`, `version`, `checksum`, `date`, `url`, `changelog`).
  - Until then, don't add new per-family flags or host-side lookups, and don't build on `async_wave_update_check()`. When the setting lands, the Wave proxy becomes Wave's default device check, so `online_update_check=True` must keep working.
- **No secrets in data:** never pass secrets through `raw_status()` or the models. For APIs that return configuration, keep an allowlist of the fields needed rather than a blocklist of secret keys.
- **Python 3.14:** `except A, B:` (PEP 758) is valid syntax here. Don't "fix" it where it appears.
- **Errors:** map aiohttp and HTTP errors to the `airos.exceptions` types. HA maps those to setup, auth and not-ready states.

## Fixtures and generated files

- `fixtures/userdata/*.json` holds redacted raw device data; `CONTRIBUTE.md` has the redaction rules.
  - The `parsetest` pre-commit hook turns userdata into `fixtures/airos_*.json`, which HA core also uses.
  - Names containing `mocked` are synthetic.
- `SUPPORTED_DEVICES.md` is generated by `script/generate_supported_devices.py`, from the classes, the model map and the fixtures. Never edit it by hand.
  - When you add real device data, add the contributor's GitHub handle (and issue/PR number) to `CONTRIBUTORS` in that script.
- Never commit unredacted data: real coordinates, public IPs, SSIDs, passphrases, SNMP communities and so on.

## Checks

Run everything with prek; the hooks cover ruff, pylint, mypy, pytest with coverage, codespell, bandit, yamllint, shellcheck, markdown lint and both generators:

```sh
prek run --all-files
```

A single tool can be run through `script/run-in-env.sh`, e.g. `script/run-in-env.sh pytest tests/test_wave.py`.

CI (`.github/workflows/verify.yml`) runs the same checks on push and on pull requests. TestPyPI publishing only runs on push, and `merge.yml` publishes to PyPI from `main`.

## Review before you push

Review every change against [`REVIEW.md`](REVIEW.md) before you push it, open or update a pull request, or suggest it to someone, and review it as hard as you would someone else's. Don't count on Copilot or CodeRabbit to catch what you missed.

With Claude Code, hand the review to the `reviewer` agent (`.claude/agents/reviewer.md`). It starts from the code, not from your reasoning about it. Give it the branch or pull request, not your conclusions. Fix what it finds, or say in the pull request why you didn't.

## Changes and releases

- Every user-visible change gets a `CHANGELOG.md` entry under `## [Unreleased]`. Don't bump `pyproject.toml` in a feature or fix PR: `merge.yml` publishes as soon as `main` has a version PyPI doesn't. The release PR renames `[Unreleased]` to the version and sets it in `pyproject.toml`.
- Data model changes: keep existing fields and types backwards compatible where possible (add optional fields). Note in the PR what HA needs to change.
- Write GitHub handles in backticks in commit messages and PR descriptions, so nobody gets pinged by accident.
