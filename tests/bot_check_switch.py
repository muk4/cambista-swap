from dataclasses import replace
from typing import TYPE_CHECKING

from cambista import main
from cambista.config import load_config

if TYPE_CHECKING:
    from collections.abc import Mapping

    import pytest

    from cambista.config import Config


def switch_bot_check(monkeypatch: pytest.MonkeyPatch, *, is_on: bool) -> None:
    def switched(environment: Mapping[str, str]) -> Config:
        return replace(load_config(environment), is_bot_check_on=is_on)

    monkeypatch.setattr(main, "load_config", switched)
