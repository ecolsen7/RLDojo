import os

import pytest

import paths

APPDATA = r"C:\Users\me\AppData\Roaming"


@pytest.mark.parametrize("getter", [paths.get_config_dir, paths.get_data_dir])
def test_windows_keeps_everything_under_appdata(getter):
    env = {"APPDATA": APPDATA, "XDG_CONFIG_HOME": "/ignored", "XDG_DATA_HOME": "/ignored"}
    assert getter(platform="win32", env=env) == os.path.join(APPDATA, "RLDojo")


def test_linux_config_dir_uses_xdg_config_home():
    env = {"HOME": "/home/me", "XDG_CONFIG_HOME": "/cfg", "XDG_DATA_HOME": "/data"}
    assert paths.get_config_dir(platform="linux", env=env) == "/cfg/RLDojo"


def test_linux_data_dir_uses_xdg_data_home():
    env = {"HOME": "/home/me", "XDG_CONFIG_HOME": "/cfg", "XDG_DATA_HOME": "/data"}
    assert paths.get_data_dir(platform="linux", env=env) == "/data/RLDojo"


# The XDG Base Directory spec says an unset or empty variable means the default,
# and a relative path is invalid and must be ignored.
@pytest.mark.parametrize("xdg_value", [None, "", "relative/dir", "./cfg", "~/cfg"])
def test_linux_falls_back_to_home_defaults_when_xdg_unusable(xdg_value):
    env = {"HOME": "/home/me"}
    if xdg_value is not None:
        env["XDG_CONFIG_HOME"] = xdg_value
        env["XDG_DATA_HOME"] = xdg_value
    assert paths.get_config_dir(platform="linux", env=env) == "/home/me/.config/RLDojo"
    assert paths.get_data_dir(platform="linux", env=env) == "/home/me/.local/share/RLDojo"


def test_linux_never_produces_a_literal_appdata_dir():
    env = {"HOME": "/home/me"}
    for getter in (paths.get_config_dir, paths.get_data_dir):
        assert "%APPDATA%" not in getter(platform="linux", env=env)
