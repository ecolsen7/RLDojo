"""Keyboard backend: the Linux Xwayland listener, the unavailable stand-in and the factory.

The real pynput listener and X display are replaced by fakes, so these tests run headless.
"""
import os
import threading
import types

import pytest

from input_management import keyboard_backend as kbb
from input_management.keyboard_backend import (
    UnavailableKeyboard,
    XwaylandKeyboard,
    create_keyboard_backend,
    key_name,
    matches_rocket_league,
)


# --------------------------------------------------------------------------- fakes
class FakeListener:
    """Stands in for pynput.keyboard.Listener; tests drive it with press()/release()."""

    def __init__(self, on_press, on_release):
        self.on_press = on_press
        self.on_release = on_release
        self.started = False
        self.stopped = False

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True


class FakeListenerFactory:
    def __init__(self):
        self.listeners = []
        self.lock = threading.Lock()

    def __call__(self, on_press, on_release):
        listener = FakeListener(on_press, on_release)
        with self.lock:
            self.listeners.append(listener)
        return listener

    @property
    def current(self):
        return self.listeners[-1]

    def press(self, key):
        self.current.on_press(key, False)

    def release(self, key):
        self.current.on_release(key, False)


def char(c):
    return types.SimpleNamespace(char=c, vk=ord(c))


def special(name):
    return types.SimpleNamespace(name=name)


@pytest.fixture
def factory():
    return FakeListenerFactory()


@pytest.fixture
def kb(factory):
    return XwaylandKeyboard(listener_factory=factory)


# --------------------------------------------------------------------------- dispatch
def test_several_callbacks_on_one_key_all_fire(kb, factory):
    calls = []
    kb.add_hotkey("m", lambda: calls.append("toggle"))
    kb.add_hotkey("m", lambda: calls.append("text"))
    factory.press(char("m"))
    assert calls == ["toggle", "text"]


def test_hotkey_fires_on_press_only_and_only_for_its_key(kb, factory):
    calls = []
    kb.add_hotkey("enter", lambda: calls.append("enter"), suppress=False)
    factory.press(char("m"))
    factory.release(special("enter"))
    assert calls == []
    factory.press(special("enter"))
    assert calls == ["enter"]


def test_remove_hotkey(kb, factory):
    calls = []
    handle = kb.add_hotkey("b", lambda: calls.append("b"))
    assert kb.remove_hotkey(handle) is True
    factory.press(char("b"))
    assert calls == []


def test_remove_unknown_handle_is_noop(kb):
    assert kb.remove_hotkey(object()) is False
    assert kb.unhook(object()) is False


def test_hook_receives_down_and_up_events_until_unhooked(kb, factory):
    events = []
    handle = kb.hook(lambda e: events.append((e.event_type, e.name)))
    factory.press(special("left"))
    factory.release(special("left"))
    kb.unhook(handle)
    factory.press(special("left"))
    assert events == [("down", "left"), ("up", "left")]


def test_raising_callback_is_logged_and_others_still_fire(kb, factory, capsys):
    calls = []

    def boom():
        raise RuntimeError("boom")

    kb.add_hotkey("m", boom)
    kb.add_hotkey("m", lambda: calls.append("ok"))
    factory.press(char("m"))
    assert calls == ["ok"]
    err = capsys.readouterr()
    assert "Traceback" in err.err and "RuntimeError: boom" in err.err


def test_modifier_combos_do_not_trigger_single_key_hotkeys(kb, factory):
    calls = []
    kb.add_hotkey("tab", lambda: calls.append("tab"))
    for mod in ("alt_l", "ctrl_l", "cmd"):
        factory.press(special(mod))
        factory.press(special("tab"))
        factory.release(special(mod))
    assert calls == []
    factory.press(special("tab"))
    assert calls == ["tab"]


def test_shifted_char_matches_its_own_hotkey(kb, factory):
    calls = []
    kb.add_hotkey("_", lambda: calls.append("_"))
    kb.add_hotkey("-", lambda: calls.append("-"))
    factory.press(special("shift"))
    factory.press(char("_"))
    factory.release(special("shift"))
    factory.press(char("-"))
    assert calls == ["_", "-"]


def test_letter_hotkey_fires_for_the_uppercase_letter(kb, factory):
    """Shift or Caps Lock must not stop the menu key from working."""
    calls = []
    kb.add_hotkey("m", lambda: calls.append("m"))
    factory.press(char("M"))
    assert calls == ["m"]


def test_binding_saved_with_an_uppercase_letter_fires_for_either_case(kb, factory):
    calls = []
    handle = kb.add_hotkey("R", lambda: calls.append("r"))
    factory.press(char("r"))
    factory.press(char("R"))
    assert calls == ["r", "r"]
    assert kb.remove_hotkey(handle) is True
    factory.press(char("r"))
    assert calls == ["r", "r"]


# --------------------------------------------------------------------------- key names
@pytest.mark.parametrize(
    "key, expected",
    [
        (char("m"), "m"),
        (char("1"), "1"),
        (char("-"), "-"),
        (char("_"), "_"),
        (special("enter"), "enter"),
        (special("backspace"), "backspace"),
        (special("tab"), "tab"),
        (special("up"), "up"),
        (special("down"), "down"),
        (special("left"), "left"),
        (special("right"), "right"),
        (special("space"), "space"),
        (special("esc"), "esc"),
        (special("page_up"), "page up"),
        (special("caps_lock"), "caps lock"),
        (special("shift"), "shift"),
        (special("shift_r"), "right shift"),
        (special("ctrl_l"), "ctrl"),
        (special("ctrl_r"), "right ctrl"),
        (special("alt_l"), "alt"),
        (special("alt_gr"), "alt gr"),
        (special("cmd"), "left windows"),
        (special("f5"), "f5"),
        (types.SimpleNamespace(char=None, vk=65027), None),
    ],
)
def test_key_names_use_the_keyboard_library_vocabulary(key, expected):
    assert key_name(key) == expected


def test_unnamed_keys_are_dropped(kb, factory):
    events = []
    kb.hook(events.append)
    factory.press(types.SimpleNamespace(char=None, vk=65027))
    assert events == []


# --------------------------------------------------------------------------- lifecycle / threads
def test_listener_starts_lazily_and_only_once(factory):
    kb = XwaylandKeyboard(listener_factory=factory)
    assert factory.listeners == []
    for _ in range(5):
        kb.add_hotkey("m", lambda: None)
        kb.hook(lambda e: None)
    assert len(factory.listeners) == 1 and factory.current.started


def test_concurrent_first_registrations_start_one_listener(factory):
    kb = XwaylandKeyboard(listener_factory=factory)
    barrier = threading.Barrier(16)

    def worker():
        barrier.wait()
        kb.add_hotkey("m", lambda: None)

    threads = [threading.Thread(target=worker) for _ in range(16)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert len(factory.listeners) == 1


def test_unhook_all_stops_listener_idempotently_and_restarts_on_reuse(kb, factory):
    calls = []
    kb.add_hotkey("m", lambda: calls.append("m"))
    first = factory.current
    kb.unhook_all()
    kb.unhook_all()
    assert first.stopped
    first.on_press(char("m"), False)  # late event from the stopping thread
    assert calls == []
    kb.add_hotkey("m", lambda: calls.append("again"))
    assert len(factory.listeners) == 2
    factory.press(char("m"))
    assert calls == ["again"]


def test_listener_start_failure_is_reported_not_raised(capsys):
    def broken_factory(on_press, on_release):
        raise OSError("RECORD context failed")

    kb = XwaylandKeyboard(listener_factory=broken_factory)
    kb.add_hotkey("m", lambda: None)
    kb.hook(lambda e: None)
    out = capsys.readouterr().out
    assert out.count("stage 'listener-start'") == 1


def test_callbacks_run_without_the_registry_lock(kb, factory):
    """A callback may (un)register hotkeys; that would deadlock if dispatch held the lock."""
    done = threading.Event()

    def reentrant():
        handle = kb.add_hotkey("x", lambda: None)
        kb.remove_hotkey(handle)
        done.set()

    kb.add_hotkey("m", reentrant)
    t = threading.Thread(target=factory.press, args=(char("m"),), daemon=True)
    t.start()
    t.join(2)
    assert done.is_set()


def test_concurrent_register_remove_during_dispatch(kb, factory):
    n = 8
    barrier = threading.Barrier(n + 1)
    errors = []
    fired = []
    kb.add_hotkey("m", lambda: fired.append(1))

    def churn():
        try:
            barrier.wait()
            for _ in range(200):
                h = kb.add_hotkey("m", lambda: None)
                hk = kb.hook(lambda e: None)
                kb.remove_hotkey(h)
                kb.unhook(hk)
        except Exception as e:  # pragma: no cover - reported below
            errors.append(e)

    def dispatch():
        barrier.wait()
        for _ in range(500):
            factory.press(char("m"))
            factory.release(char("m"))

    threads = [threading.Thread(target=churn) for _ in range(n)] + [threading.Thread(target=dispatch)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    assert errors == []
    assert len(fired) == 500


# --------------------------------------------------------------------------- focus gate
class FakeGate:
    def __init__(self, focused=True, raises=False):
        self.focused = focused
        self.raises = raises

    def is_rocket_league_focused(self):
        if self.raises:
            raise RuntimeError("X connection lost")
        return self.focused


def test_focus_gate_blocks_events_while_rl_not_focused(factory):
    gate = FakeGate(focused=False)
    kb = XwaylandKeyboard(listener_factory=factory, focus_gate=gate)
    calls = []
    kb.add_hotkey("m", lambda: calls.append("m"))
    kb.hook(lambda e: calls.append(e.name))
    factory.press(char("m"))
    assert calls == []
    gate.focused = True
    factory.press(char("m"))
    assert calls == ["m", "m"]


def test_focus_gate_errors_fail_closed(factory, capsys):
    kb = XwaylandKeyboard(listener_factory=factory, focus_gate=FakeGate(raises=True))
    calls = []
    kb.add_hotkey("m", lambda: calls.append("m"))
    factory.press(char("m"))
    assert calls == []


def test_modifier_state_tracked_even_while_gate_closed(factory):
    """Alt pressed in another app, released in RL: alt must not stay 'held' forever."""
    gate = FakeGate(focused=False)
    kb = XwaylandKeyboard(listener_factory=factory, focus_gate=gate)
    calls = []
    kb.add_hotkey("tab", lambda: calls.append("tab"))
    factory.press(special("alt_l"))
    gate.focused = True
    factory.release(special("alt_l"))
    factory.press(special("tab"))
    assert calls == ["tab"]


@pytest.mark.parametrize(
    "wm_class, title, expected",
    [
        ("steam_app_252950 steam_app_252950", "Rocket League (64-bit, DX11, Cooked)", True),
        ("RocketLeague.exe", "", True),
        ("", "Rocket League", True),
        (" ", "", False),  # KWin's stand-in while a native Wayland app is focused
        ("konsole", "fish", False),
        ("", "", False),
    ],
)
def test_matches_rocket_league(wm_class, title, expected):
    assert matches_rocket_league(wm_class, title) is expected


# --------------------------------------------------------------------------- unavailable stand-in
def test_unavailable_keyboard_accepts_all_calls_without_raising():
    kb = UnavailableKeyboard("no-display", "DISPLAY is not set")
    assert kb.available is False
    h = kb.add_hotkey("m", lambda: None)
    kb.add_hotkey("m", lambda: None, suppress=False)
    kb.remove_hotkey(h)
    hk = kb.hook(lambda e: None)
    kb.unhook(hk)
    kb.unhook_all()
    kb.unhook_all()


# --------------------------------------------------------------------------- factory
class FakeDisplay:
    def __init__(self, record=True):
        self.record = record
        self.closed = False

    def has_extension(self, name):
        return {"RECORD": self.record, "XWAYLAND": True}.get(name, False)

    def close(self):
        self.closed = True


def make_importer(*, xlib=True, open_ok=True, record=True, pynput=True, backend="pynput.keyboard._xorg",
                  keyboard_module=None):
    opened = []

    def display_ctor(name=None):
        if not open_ok:
            raise ConnectionError(f"Can't connect to display {name!r}")
        d = FakeDisplay(record)
        opened.append((name, d))
        return d

    xdisplay = types.SimpleNamespace(Display=display_ctor)
    listener_cls = type("Listener", (), {"__module__": backend})
    pynput_kb = types.SimpleNamespace(Listener=listener_cls)

    def importer(name):
        if name == "keyboard":
            if keyboard_module is None:
                raise ImportError("No module named 'keyboard'")
            return keyboard_module
        if name == "Xlib.display":
            if not xlib:
                raise ImportError("No module named 'Xlib'")
            return xdisplay
        if name == "pynput.keyboard":
            if not pynput:
                raise ImportError("No module named 'evdev'")
            return pynput_kb
        raise AssertionError(name)

    importer.opened = opened
    return importer


@pytest.fixture
def non_root(monkeypatch):
    monkeypatch.setattr(os, "geteuid", lambda: 1000, raising=False)


def test_factory_windows_returns_real_keyboard_module():
    fake_keyboard = types.ModuleType("keyboard")
    backend = create_keyboard_backend(platform="win32", env={},
                                      importer=make_importer(keyboard_module=fake_keyboard))
    assert backend is fake_keyboard


def test_factory_windows_import_failure_is_unavailable(capsys):
    backend = create_keyboard_backend(platform="win32", env={}, importer=make_importer())
    assert isinstance(backend, UnavailableKeyboard)
    assert backend.stage == "import"
    assert "keyboard unavailable" in capsys.readouterr().out


@pytest.mark.parametrize(
    "env, importer_kwargs, stage",
    [
        ({}, {}, "no-display"),
        ({"DISPLAY": ":0"}, {"xlib": False}, "import"),
        ({"DISPLAY": ":0"}, {"open_ok": False}, "display-open"),
        ({"DISPLAY": ":0"}, {"record": False}, "no-record"),
        ({"DISPLAY": ":0"}, {"pynput": False}, "import"),
        ({"DISPLAY": ":0"}, {"backend": "pynput.keyboard._uinput"}, "wrong-backend"),
    ],
)
def test_factory_linux_failure_stages(env, importer_kwargs, stage, non_root, capsys):
    backend = create_keyboard_backend(platform="linux", env=dict(env),
                                      importer=make_importer(**importer_kwargs))
    assert isinstance(backend, UnavailableKeyboard)
    assert backend.stage == stage
    out = capsys.readouterr().out
    assert f"stage '{stage}'" in out
    assert "controller hotkeys still work" in out


def test_factory_linux_success_without_root(non_root, monkeypatch, capsys):
    gates = []
    monkeypatch.setattr(kbb, "X11FocusGate", lambda xdisplay, name: gates.append(name) or FakeGate())
    env = {"DISPLAY": ":0"}
    importer = make_importer()
    backend = create_keyboard_backend(platform="linux", env=env, importer=importer)
    assert isinstance(backend, XwaylandKeyboard)
    assert env["PYNPUT_BACKEND_KEYBOARD"] == "xorg" and env["PYNPUT_BACKEND"] == "xorg"
    assert importer.opened[0][0] == ":0" and importer.opened[0][1].closed
    assert gates == [":0"]
    out = capsys.readouterr().out
    assert "Xwayland listener ready" in out
    assert "unverified" in out
