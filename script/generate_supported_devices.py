"""Generate SUPPORTED_DEVICES.md from the model map and the test fixtures.

Tested devices are the ones with a (non-mocked) fixture in fixtures/airos_*.json,
reported devices are confirmed by users without data (see REPORTED).
Run by pre-commit, so the list stays in step with the fixtures and model map.
"""

from __future__ import annotations

import ast
import inspect
import json
from pathlib import Path
import sys
import textwrap

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Prepend so the checked-out code wins over an installed (older) airos package
if str(PROJECT_ROOT) in sys.path:
    sys.path.remove(str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT))

from airos.airos6 import AirOS6  # noqa: E402
from airos.airos8 import AirOS8  # noqa: E402
from airos.gigabeam import AirOSGigaBeam, is_gigabeam  # noqa: E402
from airos.model_map import MANUAL_MODELS, SITE_MODELS  # noqa: E402
from airos.wave import AirOSWave  # noqa: E402

FIXTURE_DIR = PROJECT_ROOT / "fixtures"
OUTPUT = PROJECT_ROOT / "SUPPORTED_DEVICES.md"

# Device class per firmware family, see README "Supported API classes and calls"
FAMILIES: dict[str, type] = {
    "airOS 8": AirOS8,
    "airOS 6": AirOS6,
    "GigaBeam": AirOSGigaBeam,
    "Wave": AirOSWave,
}
FAMILY_NOTES: dict[str, str] = {"Wave": "Point-to-point only"}

# Families the library supports but the Home Assistant core integration doesn't
# use yet. Drop a family from here once HA supports it.
NOT_IN_HA: set[str] = {"Wave"}

# Column -> method, read from the code so the table can't drift
CALLS: dict[str, str] = {
    "Status": "status",
    "Firmware update": "update_check",
    "Reboot": "reboot",
    "Station kick": "stakick",
    "Provisioning mode": "provmode",
    "Warnings": "warnings",
}

REPO_URL = "https://github.com/CoMPaTech/python-airos"

# Who shared the data of a fixture (fixtures/userdata/<name>.json): GitHub
# handle and, when known, the issue or PR it came with.
CONTRIBUTORS: dict[str, tuple[str, int | None]] = {
    "GigaBeam_ap-ptp_v1.4.5": ("bitte-ein-bit", 291),
    "GigaBeam_sta-ptp_v1.5.1": ("bitte-ein-bit", 291),
    "LiteBeam5AC_ap-ptp_30mhz": ("topaweu", 63),
    "LiteBeam5AC_sta-ptp_30mhz": ("topaweu", 63),
    "liteapgps_ap_ptmp_40mhz": ("PlayFaster", None),
    "loco5ac_ap-ptp": ("CoMPaTech", None),
    "loco5ac_sta-ptp": ("CoMPaTech", None),
    "nanobeam5ac_sta_ptmp_40mhz": ("PlayFaster", None),
    "wave_nano_ap-ptp": ("ryanalden", 299),
    "wave_nano_sta-ptp": ("ryanalden", 299),
}

# Models users confirmed working without sharing device data, so no fixture
# backs them: SKU -> (firmware family, who reported it). Once a fixture exists
# for a SKU it moves to the tested devices; drop it from here then.
REPORTED: dict[str, tuple[str, str]] = {
    "PBE-5AC-620": ("airOS 8", "Home Assistant users"),
    "PBE-5AC-Gen2": ("airOS 8", "Home Assistant users"),
}

ROLES = {"access_point": "AP", "station": "station"}
MODES = {"point_to_point": "PTP", "point_to_multipoint": "PtMP"}


def _family(data: dict) -> str:
    """Return the firmware family of a fixture."""
    host = data.get("host") or {}
    if host.get("family") == "wave":
        return "Wave"
    if is_gigabeam(host.get("devmodel")):
        return "GigaBeam"
    return f"airOS {(data.get('derived') or {}).get('fw_major')}"


def _version(fwversion: str) -> str:
    """Return the short version, e.g. v1.4.5 from v1.4.5.ebc7288c.240311.0735."""
    parts = fwversion.removeprefix("v").split(".")
    return "v" + ".".join(parts[:3])


def tested_devices() -> dict[str, dict]:
    """Collect tested devices from the fixtures, keyed by SKU."""
    tested: dict[str, dict] = {}
    for path in sorted(FIXTURE_DIR.glob("airos_*.json")):
        if "mocked" in path.name:
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        host = data.get("host") or {}
        derived = data.get("derived") or {}
        sku = derived.get("sku")
        if not sku or sku in ("UNKNOWN", "AMBIGUOUS"):
            continue
        entry = tested.setdefault(
            sku,
            {
                "devmodel": str(host.get("devmodel", "")).strip(),
                "family": _family(data),
                "firmware": set(),
                "setups": set(),
                "contributors": set(),
            },
        )
        entry["firmware"].add(_version(str(host.get("fwversion", ""))))
        role = ROLES.get(str(derived.get("role")), str(derived.get("role")))
        mode = MODES.get(str(derived.get("mode")), str(derived.get("mode")))
        entry["setups"].add(f"{role} {mode}")
        name = path.stem.removeprefix("airos_")
        if name in CONTRIBUTORS:
            entry["contributors"].add(CONTRIBUTORS[name])
    return tested


def _raises_not_supported(node: ast.stmt) -> bool:
    """Return True for a `raise AirOSNotSupportedError(...)` statement."""
    if not isinstance(node, ast.Raise) or node.exc is None:
        return False
    exc = node.exc.func if isinstance(node.exc, ast.Call) else node.exc
    return isinstance(exc, ast.Name) and exc.id == "AirOSNotSupportedError"


def support(cls: type, method: str) -> str:
    """Return ✅, opt-in or — for a call on a device class.

    A method whose body only raises AirOSNotSupportedError is not supported,
    one that starts with a guarded raise is opt-in.
    """
    source = textwrap.dedent(inspect.getsource(getattr(cls, method)))
    function = ast.parse(source).body[0]
    assert isinstance(function, ast.AsyncFunctionDef | ast.FunctionDef)
    body = [
        node
        for node in function.body
        if not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant))
    ]
    if len(body) == 1 and _raises_not_supported(body[0]):
        return "—"
    first = body[0] if body else None
    if isinstance(first, ast.If) and any(_raises_not_supported(n) for n in first.body):
        return "opt-in"
    return "✅"


def _contributor(handle: str, ref: int | None) -> str:
    """Render a contributor with a link to their profile (and issue/PR)."""
    text = f"[@{handle}](https://github.com/{handle})"
    if ref is not None:
        text += f" ([#{ref}]({REPO_URL}/issues/{ref}))"
    return text


def _family_cell(family: str) -> str:
    """Render a firmware family, marking the ones Home Assistant doesn't support."""
    if family in NOT_IN_HA:
        return f"{family} (not in Home Assistant yet)"
    return family


def _version_key(version: str) -> tuple[int, ...]:
    return tuple(int(p) if p.isdigit() else 0 for p in version[1:].split("."))


def render() -> str:
    """Render the markdown document."""
    tested = tested_devices()
    products: dict[str, str] = {}
    for name, sku in SITE_MODELS.items():
        products.setdefault(sku, name)
    for sku, entry in tested.items():
        products.setdefault(sku, entry["devmodel"])
    aliases: dict[str, list[str]] = {}
    for name, sku in MANUAL_MODELS.items():
        if sku not in products:
            products[sku] = name
        elif products[sku] != name:
            aliases.setdefault(sku, []).append(name)

    lines = [
        "# Supported devices",
        "",
        "<!-- Generated by script/generate_supported_devices.py, do not edit by hand. -->",
        "",
        (
            "Tested devices have data from a real device in `fixtures/`, which is "
            "parsed through the library's data models on every change. Other models "
            "that run the same firmware are expected to work, but have not been "
            "verified. Reported devices were confirmed working by users, without "
            "sharing their data. Have a device that works (or doesn't)? Please open "
            "an issue or a PR with its data."
        ),
        "",
        (
            "The **Home Assistant** column shows whether the "
            "[Home Assistant integration](https://www.home-assistant.io/integrations/airos/) "
            "supports a firmware family yet. Devices of a family it doesn't support "
            "are marked as such in the device lists below."
        ),
        "",
        "## Firmware families",
        "",
        "| Firmware | Class | " + " | ".join(CALLS) + " | Home Assistant | Notes |",
        "| --- | --- | " + " | ".join("---" for _ in CALLS) + " | --- | --- |",
        *(
            f"| {family} | `{cls.__name__}` | "
            + " | ".join(support(cls, method) for method in CALLS.values())
            + f" | {'not yet' if family in NOT_IN_HA else '✅'}"
            + f" | {FAMILY_NOTES.get(family, '')} |"
            for family, cls in FAMILIES.items()
        ),
        "",
        "## Tested devices",
        "",
        "| Product | SKU | Firmware | Versions tested | Setups tested | Data shared by |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for sku in sorted(tested, key=lambda s: products[s].casefold()):
        entry = tested[sku]
        versions = ", ".join(sorted(entry["firmware"], key=_version_key))
        setups = ", ".join(sorted(entry["setups"]))
        contributors = ", ".join(
            _contributor(*c)
            for c in sorted(entry["contributors"], key=lambda c: c[0].casefold())
        )
        lines.append(
            f"| {products[sku]} | {sku} | {_family_cell(entry['family'])} | {versions} | {setups} | {contributors} |"
        )

    reported = {sku: info for sku, info in REPORTED.items() if sku not in tested}
    if unknown := sorted(set(reported) - set(products)):
        raise SystemExit(f"REPORTED has SKUs missing from the model map: {unknown}")
    if unknown := sorted({fam for fam, _ in reported.values()} - set(FAMILIES)):
        raise SystemExit(f"REPORTED has unknown firmware families: {unknown}")
    lines += [
        "",
        "## Reported devices",
        "",
        (
            "Confirmed working by users, but there is no data from these devices in "
            "`fixtures/`, so they are not checked on every change. Sharing their data "
            "moves them to the tested devices."
        ),
        "",
        "| Product | SKU | Firmware | Reported by |",
        "| --- | --- | --- | --- |",
    ]
    for sku in sorted(reported, key=lambda s: products[s].casefold()):
        family, source = reported[sku]
        lines.append(f"| {products[sku]} | {sku} | {_family_cell(family)} | {source} |")

    lines += [
        "",
        "## All known models",
        "",
        (
            "Models the library recognizes (to report the SKU), from the "
            "[Ubiquiti store](https://store.ui.com/us/en/category/wireless) plus names "
            "devices report themselves."
        ),
        "",
        "| Product | SKU | Status |",
        "| --- | --- | --- |",
    ]
    for sku, name in sorted(products.items(), key=lambda i: i[1].casefold()):
        product = name
        if sku in aliases:
            product += " (also reported as " + ", ".join(aliases[sku]) + ")"
        if sku in tested:
            status = "Tested"
            family = tested[sku]["family"]
        elif sku in reported:
            status = "Reported"
            family = reported[sku][0]
        else:
            status = family = ""
        if family in NOT_IN_HA:
            status += ", not in Home Assistant yet"
        lines.append(f"| {product} | {sku} | {status} |")

    return "\n".join(lines) + "\n"


def main() -> int:
    """Write SUPPORTED_DEVICES.md, return 1 when it changed (fails pre-commit)."""
    content = render()
    current = OUTPUT.read_text(encoding="utf-8") if OUTPUT.exists() else ""
    if content == current:
        return 0
    OUTPUT.write_text(content, encoding="utf-8")
    print(f"Updated {OUTPUT.name}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
