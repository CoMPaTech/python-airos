"""Generate mock airos fixtures for testing."""

import inspect
import json
import logging
import os
import sys

_LOGGER = logging.getLogger(__name__)

current_script_dir = os.path.dirname(os.path.abspath(__file__))  # noqa: PTH100, PTH120
project_root_dir = os.path.abspath(os.path.join(current_script_dir, os.pardir))  # noqa: PTH100, PTH118

# Prepend so the checked-out code wins over an installed (older) airos package
if project_root_dir in sys.path:
    sys.path.remove(project_root_dir)
sys.path.insert(0, project_root_dir)

# NOTE: This assumes the airos module is correctly installed or available in the project path.
# If not, you might need to adjust the import statement.
from airos.airos6 import AirOS6  # noqa: E402
from airos.airos8 import AirOS8  # noqa: E402
from airos.data import AirOS6Data, AirOS8Data, GigaBeamData, WaveData  # noqa: E402
from airos.gigabeam import AirOSGigaBeam, is_gigabeam  # noqa: E402
from airos.wave import AirOSWave  # noqa: E402


def generate_airos_fixtures() -> None:
    """Process all (intended) JSON files from the userdata directory to potential fixtures."""
    print(f"Loading AirOS6 from: {inspect.getfile(AirOS6)}")

    # Define the paths to the directories
    fixture_dir = os.path.join(os.path.dirname(__file__), "../fixtures")  # noqa: PTH118, PTH120
    userdata_dir = os.path.join(os.path.dirname(__file__), "../fixtures/userdata")  # noqa: PTH118, PTH120

    # Ensure the fixture directory exists
    os.makedirs(fixture_dir, exist_ok=True)  # noqa: PTH103

    # Iterate over all files in the userdata_dir
    for filename in os.listdir(userdata_dir):  # noqa: PTH208
        if filename != "mocked_sta-ptmp.json" and "mocked" in filename:
            continue
        if filename.endswith(".json"):
            # Construct the full paths for the base and new fixtures
            base_fixture_path = os.path.join(userdata_dir, filename)  # noqa: PTH118
            new_filename = f"airos_{filename}"
            new_fixture_path = os.path.join(fixture_dir, new_filename)  # noqa: PTH118

            _LOGGER.info("Processing '%s'...", filename)

            try:
                with open(base_fixture_path, encoding="utf-8") as source:  # noqa: PTH123
                    source_data = json.loads(source.read())

                # Wave devices: raw state as returned by AirOSWave.raw_status()
                if ((source_data.get("device") or {}).get("identification") or {}).get(
                    "family"
                ) == "wave":
                    wave_data = WaveData.from_dict(AirOSWave.derived_data(source_data))
                    with open(new_fixture_path, "w", encoding="utf-8") as new:  # noqa: PTH123
                        json.dump(wave_data.to_dict(), new, indent=2, sort_keys=True)
                    _LOGGER.info("Successfully created '%s'", new_filename)
                    continue

                fwversion = (source_data.get("host") or {}).get("fwversion")
                if not fwversion:
                    _LOGGER.error(
                        "Unable to determine firmware version in '%s' (missing host.fwversion)",
                        filename,
                    )
                    raise ValueError("fwversion missing") from None  # noqa: TRY301

                try:
                    fw_major = int(fwversion.lstrip("v").split(".", 1)[0])
                except (ValueError, AttributeError) as exc:
                    _LOGGER.error(
                        "Invalid firmware version '%s' in '%s'", fwversion, filename
                    )
                    raise ValueError("invalid fwversion") from exc

                new_data: AirOS6Data | AirOS8Data | GigaBeamData

                if is_gigabeam((source_data.get("host") or {}).get("devmodel")):
                    derived_data = AirOSGigaBeam.derived_data(source_data)
                    new_data = GigaBeamData.from_dict(derived_data)
                elif fw_major == 6:
                    derived_data = AirOS6.derived_data(source_data)
                    new_data = AirOS6Data.from_dict(derived_data)
                else:
                    derived_data = AirOS8.derived_data(source_data)
                    new_data = AirOS8Data.from_dict(derived_data)

                with open(new_fixture_path, "w", encoding="utf-8") as new:  # noqa: PTH123
                    json.dump(new_data.to_dict(), new, indent=2, sort_keys=True)

                _LOGGER.info("Successfully created '%s'", new_filename)

            except json.JSONDecodeError:
                _LOGGER.error("Skipping '%s': Not a valid JSON file.", filename)
                raise
            except Exception as e:
                _LOGGER.error("Error processing '%s': %s", filename, e)
                raise


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s"
    )
    generate_airos_fixtures()
