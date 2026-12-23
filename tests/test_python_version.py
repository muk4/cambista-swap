import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).parent.parent
PINNED = (ROOT / "backend" / ".python-version").read_text(encoding="utf-8").strip()


def test_render_runs_the_pinned_python() -> None:
    blueprint = (ROOT / "render.yaml").read_text(encoding="utf-8")

    assert re.findall(r'key: PYTHON_VERSION\s+value: "(\d+\.\d+)\.\d+"', blueprint) == [PINNED]


def test_the_project_allows_the_pinned_python_and_no_other() -> None:
    project = tomllib.loads((ROOT / "backend" / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    major, minor = PINNED.split(".")

    assert project["requires-python"] == f">={PINNED},<{major}.{int(minor) + 1}"


def test_these_tests_run_on_the_pinned_python() -> None:
    assert f"{sys.version_info.major}.{sys.version_info.minor}" == PINNED
