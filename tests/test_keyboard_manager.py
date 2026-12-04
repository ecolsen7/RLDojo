"""KeyboardManager against an injected keyboard API (mocked Windows `keyboard` module and the Linux backend)."""
import threading
import types
from unittest import mock

from input_management.keyboard_backend import XwaylandKeyboard
from input_management.keyboard_manager import KeyboardManager

from test_keyboard_backend import FakeListenerFactory, char


def windows_keyboard_mock():
    kb = mock.Mock(spec=["add_hotkey", "remove_hotkey", "hook", "unhook", "unhook_all"])
    kb.add_hotkey.side_effect = lambda key, cb, suppress=False: f"hk-{key}"
    kb.hook.return_value = "rebind-hook"
    return kb


# --------------------------------------------------------------------------- Windows regression
def test_register_and_unregister_call_keyboard_like_before():
    kb = windows_keyboard_mock()
    km = KeyboardManager(kb)
    cb = lambda: None
    assert km.register_hotkey("r", cb) is True
    kb.add_hotkey.assert_called_once_with("r", cb, suppress=False)

    km.register_hotkey("r", cb)  # re-register replaces the old hook
    kb.remove_hotkey.assert_called_once_with("hk-r")

    km.unregister_hotkey("r")
    assert kb.remove_hotkey.call_args_list[-1] == mock.call("hk-r")
    assert "r" not in km.hotkeys and "r" not in km.keyboard_hooks


def test_failed_registration_reports_false():
    kb = windows_keyboard_mock()
    kb.add_hotkey.side_effect = ValueError("bad key")
    assert KeyboardManager(kb).register_hotkey("???", lambda: None) is False


def test_stop_removes_hotkeys_then_unhooks_all():
    kb = windows_keyboard_mock()
    km = KeyboardManager(kb)
    km.register_hotkey("r", lambda: None)
    km.stop()
    km.stop()
    kb.remove_hotkey.assert_called_once_with("hk-r")
    assert kb.unhook_all.call_count == 2


def test_wait_for_rebind_returns_pressed_key_and_unhooks():
    kb = windows_keyboard_mock()
    km = KeyboardManager(kb)

    def press_soon():
        while not kb.hook.called:
            threading.Event().wait(0.01)
        on_event = kb.hook.call_args.args[0]
        on_event(types.SimpleNamespace(event_type="up", name="x"))  # releases are ignored
        on_event(types.SimpleNamespace(event_type="down", name="r"))

    threading.Thread(target=press_soon, daemon=True).start()
    assert km.wait_for_rebind(timeout=5) == "r"
    kb.unhook.assert_called_once_with("rebind-hook")
    assert km.rebind_hook is None


def test_wait_for_rebind_timeout_returns_none_and_unhooks():
    kb = windows_keyboard_mock()
    km = KeyboardManager(kb)
    assert km.wait_for_rebind(timeout=0.05) is None
    kb.unhook.assert_called_once_with("rebind-hook")


# --------------------------------------------------------------------------- Linux backend end to end
def test_rebind_through_linux_backend():
    factory = FakeListenerFactory()
    km = KeyboardManager(XwaylandKeyboard(listener_factory=factory))
    result = {}
    t = threading.Thread(target=lambda: result.setdefault("key", km.wait_for_rebind(timeout=5)))
    t.start()
    while not factory.listeners:
        threading.Event().wait(0.01)
    factory.press(char("k"))
    t.join(5)
    assert result["key"] == "k"
    # the temporary hook is gone: later presses reach nobody
    assert km.keyboard.unhook(object()) is False


def test_registered_hotkey_fires_through_linux_backend():
    factory = FakeListenerFactory()
    km = KeyboardManager(XwaylandKeyboard(listener_factory=factory))
    calls = []
    km.register_hotkey("r", lambda: calls.append("r"))
    factory.press(char("r"))
    km.unregister_hotkey("r")
    factory.press(char("r"))
    assert calls == ["r"]


def test_default_backend_comes_from_factory(monkeypatch):
    sentinel = windows_keyboard_mock()
    import input_management.keyboard_manager as km_mod
    monkeypatch.setattr(km_mod, "create_keyboard_backend", lambda: sentinel)
    assert KeyboardManager().keyboard is sentinel


def test_rebind_records_letters_in_lowercase():
    """So that Shift or Caps Lock during rebinding can't save "K" as a second binding beside "k"."""
    factory = FakeListenerFactory()
    km = KeyboardManager(XwaylandKeyboard(listener_factory=factory))
    result = {}
    t = threading.Thread(target=lambda: result.setdefault("key", km.wait_for_rebind(timeout=5)))
    t.start()
    while not factory.listeners:
        threading.Event().wait(0.01)
    factory.press(char("K"))
    t.join(5)
    assert result["key"] == "k"
