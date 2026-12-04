"""Where RLDojo keeps its saved files on each platform."""
import os
import sys

APP_DIR_NAME = "RLDojo"

# XDG Base Directory defaults, relative to the home directory.
_XDG_DEFAULTS = {
    "XDG_CONFIG_HOME": (".config",),
    "XDG_DATA_HOME": (".local", "share"),
}


def _base_dir(xdg_var, platform, env):
    platform = sys.platform if platform is None else platform
    env = os.environ if env is None else env
    if platform == "win32":
        return env["APPDATA"]
    value = env.get(xdg_var, "")
    # Per the XDG spec, relative paths are invalid and must be ignored.
    if os.path.isabs(value):
        return value
    home = env.get("HOME") or os.path.expanduser("~")
    return os.path.join(home, *_XDG_DEFAULTS[xdg_var])


def get_config_dir(*, platform=None, env=None):
    """Directory for settings such as hotkey bindings. Not created here."""
    return os.path.join(_base_dir("XDG_CONFIG_HOME", platform, env), APP_DIR_NAME)


def get_data_dir(*, platform=None, env=None):
    """Directory for scenarios, playlists and race records. Not created here."""
    return os.path.join(_base_dir("XDG_DATA_HOME", platform, env), APP_DIR_NAME)
