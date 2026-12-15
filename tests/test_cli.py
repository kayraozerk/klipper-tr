import subprocess
from importlib.metadata import version


def test_version_matches_distribution_metadata():
    result = subprocess.run(
        ["klipper", "--version"], capture_output=True, text=True, check=True
    )

    assert result.stdout == f"klipper {version('klipper-tr')}\n"
    assert result.stderr == ""


def test_doctor_exits_successfully_without_output():
    result = subprocess.run(
        ["klipper", "doctor"], capture_output=True, text=True, check=True
    )

    assert result.stdout == result.stderr == ""
