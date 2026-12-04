"""Keyboard backends offering the five functions RLDojo uses from the `keyboard` library.

`add_hotkey(key, callback, suppress=False)`, `remove_hotkey(handle)`, `hook(callback)`,
`unhook(handle)` and `unhook_all()`.

- Windows: the real `keyboard` module, unchanged.
- Linux: `XwaylandKeyboard`, a passive pynput listener on the X RECORD extension of the
  Xwayland server Rocket League (Proton) renders to. It needs no root and never suppresses
  keys, so the game keeps its input.
- Anything that cannot start: `UnavailableKeyboard`, which accepts every call, does nothing,
  and names the initialisation stage that failed. Controller hotkeys keep working.

Focus gate (Linux): key events are dispatched only while the active X11 window is Rocket
League (positive match on WM_CLASS ``steam_app_252950``/``rocketleague`` or a title
containing "rocket league"). The policy is fail closed: an unknown or unreadable focus drops
the event. Limitations:

- The window match is a heuristic; a Proton or game update could change class or title.
- If RL runs as a native Wayland client (e.g. ``PROTON_ENABLE_WAYLAND=1``) the X server
  never sees its keys and nothing is detected.
- `_NET_ACTIVE_WINDOW` relies on the window manager's EWMH support (KWin provides it).
  KWin points it at an anonymous window while a native Wayland app has focus, so "no
  window" can't be used as the signal.
- Focus is queried once per key event (one X round trip), so there is no polling latency,
  but a key pressed in the instant of an Alt-Tab may be attributed to either window.
"""
import importlib
import os
import sys
import threading
import traceback
from dataclasses import dataclass

RL_CLASS_HINTS = ("steam_app_252950", "rocketleague")
RL_TITLE_HINTS = ("rocket league",)

# pynput Key names that differ from the `keyboard` library's names. Others map by
# replacing "_" with " " (page_up -> "page up", caps_lock -> "caps lock").
_KEY_NAMES = {
    "shift_l": "shift",
    "shift_r": "right shift",
    "ctrl_l": "ctrl",
    "ctrl_r": "right ctrl",
    "alt_l": "alt",
    "alt_r": "right alt",
    "alt_gr": "alt gr",
    "cmd": "left windows",
    "cmd_l": "left windows",
    "cmd_r": "right windows",
}

# Held modifiers that make a single-key hotkey not match, as in the `keyboard` library
# (Alt+Tab must not fire "tab"). Shift is not listed: it is already part of the character.
_BLOCKING_MODIFIERS = {"ctrl", "ctrl_l", "ctrl_r", "alt", "alt_l", "alt_r", "cmd", "cmd_l", "cmd_r"}


def key_name(key):
    """Translate a pynput key to the `keyboard` library's name, or None if it has none."""
    char = getattr(key, "char", None)
    if char:
        return char
    name = getattr(key, "name", None)
    if name:
        return _KEY_NAMES.get(name, name.replace("_", " "))
    return None


def hotkey_name(name):
    """The name hotkeys are matched by: letters ignore case, other names are unchanged."""
    return name.lower() if len(name) == 1 else name


def matches_rocket_league(wm_class, title):
    wm_class, title = (wm_class or "").lower(), (title or "").lower()
    return any(h in wm_class for h in RL_CLASS_HINTS) or any(h in title for h in RL_TITLE_HINTS)


@dataclass(frozen=True)
class KeyboardEvent:
    """What `hook` callbacks receive; the same two attributes RLDojo reads from `keyboard`."""
    event_type: str  # "down" or "up"
    name: str


class _Handle:
    __slots__ = ()


class XwaylandKeyboard:
    """Thread-safe callback registry fed by one lazily started key listener.

    Callbacks run on the listener thread, outside the registry lock, each in its own
    try/except, so a failing callback is logged and the others still run.
    """

    available = True

    def __init__(self, listener_factory, focus_gate=None):
        self._listener_factory = listener_factory
        self._focus_gate = focus_gate
        self._lock = threading.Lock()
        self._hotkeys = {}  # key name -> list of (handle, callback)
        self._hooks = []  # list of (handle, callback)
        self._listener = None
        self._listener_failed = False
        self._held_modifiers = set()
        self._reported_blocked_focus = False
        self._reported_first_event = False

    # ------------------------------------------------------------------ keyboard API
    def add_hotkey(self, hotkey, callback, suppress=False):
        handle = _Handle()
        with self._lock:
            self._hotkeys.setdefault(hotkey_name(hotkey), []).append((handle, callback))
            self._ensure_listener_locked()
        return handle

    def remove_hotkey(self, handle):
        with self._lock:
            for key, entries in self._hotkeys.items():
                for i, (h, _) in enumerate(entries):
                    if h is handle:
                        del entries[i]
                        if not entries:
                            del self._hotkeys[key]
                        return True
        return False

    def hook(self, callback):
        handle = _Handle()
        with self._lock:
            self._hooks.append((handle, callback))
            self._ensure_listener_locked()
        return handle

    def unhook(self, handle):
        with self._lock:
            for i, (h, _) in enumerate(self._hooks):
                if h is handle:
                    del self._hooks[i]
                    return True
        return False

    def unhook_all(self):
        """Drop every callback and stop the listener. Safe to call repeatedly."""
        with self._lock:
            self._hotkeys.clear()
            self._hooks.clear()
            listener, self._listener = self._listener, None
            self._held_modifiers.clear()
        if listener is not None:
            listener.stop()

    # ------------------------------------------------------------------ listener side
    def _ensure_listener_locked(self):
        if self._listener is not None or self._listener_failed:
            return
        try:
            listener = self._listener_factory(self._on_press, self._on_release)
            listener.start()
        except Exception:
            # Never take RLDojo down over the keyboard: report once, keep running without keys.
            self._listener_failed = True
            print("RLDojo keyboard unavailable (stage 'listener-start'): the key listener failed "
                  "to start. Keyboard menus and hotkeys are disabled; controller hotkeys still work.")
            traceback.print_exc()
            return
        self._listener = listener

    def _on_press(self, key, injected=False):
        self._dispatch(key, "down")

    def _on_release(self, key, injected=False):
        self._dispatch(key, "up")

    def _dispatch(self, key, event_type):
        raw = getattr(key, "name", None)
        if raw in _BLOCKING_MODIFIERS:
            with self._lock:
                (self._held_modifiers.add if event_type == "down" else self._held_modifiers.discard)(raw)
        name = key_name(key)
        if name is None or not self._focus_allows():
            return
        name = hotkey_name(name)
        with self._lock:
            if self._listener is None:  # stopped; a late event from the old thread
                return
            hooks = list(self._hooks)
            hotkeys = []
            if event_type == "down" and not self._held_modifiers:
                hotkeys = list(self._hotkeys.get(name, ()))
        event = KeyboardEvent(event_type, name)
        for _, callback in hooks:
            self._call(callback, event)
        for _, callback in hotkeys:
            self._call(callback)

    def _focus_allows(self):
        if self._focus_gate is None:
            return True
        try:
            focused = self._focus_gate.is_rocket_league_focused()
        except Exception:
            traceback.print_exc()
            focused = False
        if focused and not self._reported_first_event:
            self._reported_first_event = True
            print("RLDojo keyboard: first key event received while Rocket League is focused.")
        elif not focused and not self._reported_blocked_focus:
            self._reported_blocked_focus = True
            print("RLDojo keyboard: ignoring keys while Rocket League is not the focused window.")
        return focused

    @staticmethod
    def _call(callback, *args):
        try:
            callback(*args)
        except Exception:
            print(f"RLDojo keyboard: callback {callback!r} raised:", file=sys.stderr)
            traceback.print_exc()


class X11FocusGate:
    """Answers "is Rocket League the active X11 window?" on its own X connection."""

    def __init__(self, xdisplay, display_name):
        self._lock = threading.Lock()
        self._display = xdisplay.Display(display_name)
        self._root = self._display.screen().root
        self._active = self._display.intern_atom("_NET_ACTIVE_WINDOW")
        self._net_name = self._display.intern_atom("_NET_WM_NAME")
        self._utf8 = self._display.intern_atom("UTF8_STRING")

    def is_rocket_league_focused(self):
        with self._lock:  # Xlib connections are not thread-safe
            prop = self._root.get_full_property(self._active, 0)
            wid = prop.value[0] if prop is not None and len(prop.value) else 0
            if not wid:
                return False
            window = self._display.create_resource_object("window", wid)
            wm_class = " ".join(window.get_wm_class() or ())
            title_prop = window.get_full_property(self._net_name, self._utf8)
            if title_prop is not None:
                title = title_prop.value.decode(errors="replace")
            else:
                title = window.get_wm_name() or ""
            return matches_rocket_league(wm_class, str(title))


class UnavailableKeyboard:
    """Stand-in used when no keyboard backend can start; every call is a harmless no-op."""

    available = False

    def __init__(self, stage, detail):
        self.stage = stage
        self.detail = detail

    def add_hotkey(self, hotkey, callback, suppress=False):
        return None

    def remove_hotkey(self, handle):
        return False

    def hook(self, callback):
        return None

    def unhook(self, handle):
        return False

    def unhook_all(self):
        pass


def _unavailable(stage, detail):
    print(f"RLDojo keyboard unavailable (stage '{stage}'): {detail}. "
          "Keyboard menus and hotkeys are disabled; controller hotkeys still work.")
    return UnavailableKeyboard(stage, detail)


def create_keyboard_backend(platform=None, env=None, importer=None):
    """Return the keyboard API for this platform. Never raises."""
    platform = sys.platform if platform is None else platform
    env = os.environ if env is None else env
    importer = importlib.import_module if importer is None else importer

    if platform != "linux":
        try:
            return importer("keyboard")
        except Exception as e:
            return _unavailable("import", f"cannot import the keyboard library: {e}")

    display_name = env.get("DISPLAY")
    if not display_name:
        return _unavailable("no-display", "DISPLAY is not set, so no Xwayland server is reachable")
    # Force pynput's X11 backend before it is imported, so it never tries uinput/evdev.
    env["PYNPUT_BACKEND_KEYBOARD"] = "xorg"
    env["PYNPUT_BACKEND"] = "xorg"

    try:
        xdisplay = importer("Xlib.display")
    except Exception as e:
        return _unavailable("import", f"cannot import python-xlib: {e}")
    try:
        display = xdisplay.Display(display_name)
    except Exception as e:
        return _unavailable("display-open", f"cannot open X display {display_name!r}: {e}")
    try:
        has_record = display.has_extension("RECORD")
    finally:
        display.close()
    if not has_record:
        return _unavailable("no-record", f"X display {display_name!r} lacks the RECORD extension")

    try:
        pynput_keyboard = importer("pynput.keyboard")
    except Exception as e:
        return _unavailable("import", f"cannot import pynput: {e}")
    backend = pynput_keyboard.Listener.__module__
    if not backend.endswith("_xorg"):
        return _unavailable("wrong-backend", f"pynput selected {backend}, not the xorg backend")

    try:
        gate = X11FocusGate(xdisplay, display_name)
    except Exception as e:
        return _unavailable("display-open", f"cannot open X display {display_name!r} for focus checks: {e}")

    def listener_factory(on_press, on_release):
        return pynput_keyboard.Listener(on_press=on_press, on_release=on_release, suppress=False)

    print(f"RLDojo keyboard: Xwayland listener ready (DISPLAY={display_name}). Keys are read only "
          "while Rocket League is focused; game input is unverified until a key arrives from RL.")
    return XwaylandKeyboard(listener_factory, focus_gate=gate)
