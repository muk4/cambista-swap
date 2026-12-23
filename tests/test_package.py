from importlib import import_module
from pkgutil import walk_packages

import cambista


def test_every_module_imports() -> None:
    for module in walk_packages(cambista.__path__, f"{cambista.__name__}."):
        import_module(module.name)
