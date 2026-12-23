import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--networks", choices=("memory", "local"), default="memory")


def pytest_configure(config: pytest.Config) -> None:
    if config.getoption("--networks") == "local":
        pytest.exit("Full mode has no local networks and no scenarios yet, so nothing was tested.", returncode=1)
