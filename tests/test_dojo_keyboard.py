"""Dojo's use of the injected keyboard API: same calls as before, clean shutdown, no root needed."""
import os
import string
import types
from unittest import mock

import pytest

import dojo as dojo_mod
from input_management.keyboard_backend import UnavailableKeyboard


def keyboard_mock():
    return mock.Mock(spec=["add_hotkey", "remove_hotkey", "hook", "unhook", "unhook_all"])


@pytest.fixture
def make_dojo(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.delenv("RLBOT_AGENT_ID", raising=False)

    def make(keyboard):
        return dojo_mod.Dojo(keyboard_backend=keyboard)

    return make


def test_dojo_module_no_longer_imports_keyboard_library():
    assert not hasattr(dojo_mod, "keyboard")


def test_setup_keyboard_handlers_registers_the_same_keys_as_before(make_dojo):
    kb = keyboard_mock()
    d = make_dojo(kb)
    d._setup_keyboard_handlers()

    calls = kb.add_hotkey.call_args_list
    keys = [c.args[0] for c in calls]
    assert keys == (["m", "left", "right", "down", "up", "tab", "b", "enter", "1"]
                    + list(string.ascii_lowercase) + ["_", "-", "backspace"])
    # Same positional (key, callback) form as the old module-level `keyboard.add_hotkey` calls.
    assert all(len(c.args) == 2 and not c.kwargs for c in calls)
    named = {}
    for c in calls:
        named.setdefault(c.args[0], c.args[1])  # first registration per key
    assert named["m"] == d._toggle_menu  # "m" is registered again later for text input
    assert named["enter"] == d._enter_handler
    assert named["backspace"] == d._handle_backspace


def test_letter_hotkeys_forward_the_letter_to_text_input(make_dojo):
    kb = keyboard_mock()
    d = make_dojo(kb)
    d._handle_text_input = mock.Mock()
    d._setup_keyboard_handlers()
    named = {c.args[0]: c.args[1] for c in kb.add_hotkey.call_args_list}
    named["q"]()
    named["_"]()
    assert d._handle_text_input.call_args_list == [mock.call("q"), mock.call("_")]


def test_retire_cleans_up_once_and_cleanup_is_idempotent(make_dojo):
    kb = keyboard_mock()
    d = make_dojo(kb)
    d.hotkey_manager = mock.Mock()
    d.retire()
    d.cleanup()  # the __main__ KeyboardInterrupt path calls cleanup() after run() retired
    kb.unhook_all.assert_called_once_with()
    d.hotkey_manager.stop.assert_called_once_with()


def test_cleanup_before_initialize_is_safe(make_dojo):
    d = make_dojo(None)
    d.retire()


def test_initialize_with_unavailable_keyboard_as_non_root(make_dojo, monkeypatch):
    """No DISPLAY / no RECORD etc.: Dojo still initialises and controller hotkeys keep working."""
    monkeypatch.setattr(os, "geteuid", lambda: 1000, raising=False)
    controller_cls = mock.MagicMock()
    monkeypatch.setattr("input_management.custom_hotkey_manager.ControllerManager", controller_cls)
    controller_cls.CONTROLLER_PREFIX = "joy_"

    d = make_dojo(UnavailableKeyboard("no-display", "DISPLAY is not set"))
    d.match_config = types.SimpleNamespace(player_configurations=[types.SimpleNamespace(team=0)])
    d.renderer = mock.MagicMock()
    d._game_interface = mock.MagicMock()
    d.update_rendering_status = mock.Mock()

    d.initialize()

    assert d.hotkey_manager.keyboard_manager.keyboard is d.keyboard
    # Default binding is a controller button; it was registered with the controller manager.
    controller_cls.return_value.register_hotkey.assert_called_once_with("joy_Back", d._next_scenario)
    d.retire()


def test_initialize_uses_factory_when_no_backend_injected(make_dojo, monkeypatch):
    created = keyboard_mock()
    monkeypatch.setattr(dojo_mod, "create_keyboard_backend", lambda: created)
    controller_cls = mock.MagicMock()
    controller_cls.CONTROLLER_PREFIX = "joy_"
    monkeypatch.setattr("input_management.custom_hotkey_manager.ControllerManager", controller_cls)

    d = make_dojo(None)
    d.match_config = types.SimpleNamespace(player_configurations=[types.SimpleNamespace(team=0)])
    d.renderer = mock.MagicMock()
    d._game_interface = mock.MagicMock()
    d.update_rendering_status = mock.Mock()
    d.initialize()

    assert d.keyboard is created
    assert d.hotkey_manager.keyboard_manager.keyboard is created
    assert created.add_hotkey.called
    d.retire()
