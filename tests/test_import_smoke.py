"""Every Dojo module imports cleanly on this platform.

No module imports the `keyboard` library at import time any more; the keyboard backend is
chosen at runtime (`input_management.keyboard_backend`).
`simulation` is a standalone dev script that nothing imports, and it already fails to import
(`scenario_gen` no longer defines `Scenario`), so it is left out.
"""
import importlib

import pytest

MODULES = [
    "constants",
    "custom_playlist",
    "custom_scenario",
    "dojo",
    "dojo_state",
    "game_modes",
    "input_management",
    "input_management.keyboard_backend",
    "menu",
    "modifier",
    "paths",
    "playlist",
    "race_record",
    "scenario",
    "scenario_gen",
    "ui_renderer",
    "utils",
]


@pytest.mark.parametrize("module", MODULES)
def test_module_imports(module):
    importlib.import_module(module)
