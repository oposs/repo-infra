"""A stand-in for exchange.checkmk.com, for the tests of checkmk_exchange.py."""

import importlib.util
import pathlib

SCRIPT = (
    pathlib.Path(__file__).resolve().parent.parent
    / ".github"
    / "workflows"
    / "lib"
    / "checkmk_exchange.py"
)


def load_exchange():
    """Load the script as a module; it lives outside any package."""
    spec = importlib.util.spec_from_file_location("checkmk_exchange", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
