"""The source-based Linux development install: dependencies and the separate RLBot script config."""
import os
import re
import stat
import subprocess
import sys
import tomllib
from importlib import metadata
from pathlib import Path

import pytest
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

REPO = Path(__file__).resolve().parent.parent
DOJO_DIR = REPO / "Dojo"
DEV_TOML = DOJO_DIR / "dojo-linux-dev.script.toml"
ORIGINAL_TOML = DOJO_DIR / "dojo.script.toml"
LOCK = REPO / "requirements-linux-dev.txt"

LINUX = {"sys_platform": "linux", "platform_system": "Linux"}
WINDOWS = {"sys_platform": "win32", "platform_system": "Windows"}


def read_requirements(path):
    lines = (line.split("#")[0].strip() for line in path.read_text().splitlines())
    return [Requirement(line) for line in lines if line]


def names_for(requirements, environment):
    return {canonicalize_name(r.name) for r in requirements
            if r.marker is None or r.marker.evaluate(environment)}


def settings(path):
    return tomllib.loads(path.read_text())["settings"]


# ---------------------------------------------------------------- requirements.txt

def test_keyboard_library_is_installed_on_windows_only():
    reqs = read_requirements(REPO / "requirements.txt")
    assert "keyboard" in names_for(reqs, WINDOWS)
    assert "keyboard" not in names_for(reqs, LINUX)


def test_xwayland_backend_dependencies_are_installed_on_linux_only():
    reqs = read_requirements(REPO / "requirements.txt")
    assert {"pynput", "python-xlib"} <= names_for(reqs, LINUX)
    assert not {"pynput", "python-xlib"} & names_for(reqs, WINDOWS)


# ---------------------------------------------------------------- pinned Linux set

def test_lock_pins_exact_versions():
    for req in read_requirements(LOCK):
        assert re.fullmatch(r"==[0-9][0-9a-z.]*", str(req.specifier)), str(req)


def test_lock_leaves_out_packages_that_need_root_or_a_compiler():
    locked = names_for(read_requirements(LOCK), LINUX)
    assert not locked & {"evdev", "keyboard"}


def test_lock_satisfies_requirements_txt():
    locked = {canonicalize_name(r.name): str(r.specifier)[2:] for r in read_requirements(LOCK)}
    for req in read_requirements(REPO / "requirements.txt"):
        name = canonicalize_name(req.name)
        if (req.marker and not req.marker.evaluate(LINUX)) or name == "pyinstaller":
            continue  # pyinstaller only builds the executable, which is not part of this install
        assert name in locked, f"{name} is missing from {LOCK.name}"
        assert req.specifier.contains(locked[name], prereleases=True), f"{name}=={locked[name]}"


@pytest.mark.skipif(sys.platform != "linux", reason="reads the installed Linux dependency metadata")
def test_lock_is_complete_for_a_no_deps_install():
    """`pip install --no-deps` resolves nothing, so every transitive dependency must be listed."""
    locked = names_for(read_requirements(LOCK), LINUX)
    for name in locked:
        for line in metadata.requires(name) or ():
            dep = Requirement(line)
            if dep.marker and not dep.marker.evaluate({"extra": ""}):
                continue
            dep_name = canonicalize_name(dep.name)
            assert dep_name in locked or dep_name == "evdev", f"{name} needs {dep_name}"


# ---------------------------------------------------------------- dev script config

def test_dev_script_is_distinguishable_from_the_original():
    dev, original = settings(DEV_TOML), settings(ORIGINAL_TOML)
    assert dev["name"] == "RLDojo Linux (Dev)"
    assert dev["agent_id"] == "local/RLDojo-linux-dev"
    assert dev["agent_id"] != original["agent_id"]


def test_dev_script_file_name_is_accepted_by_the_rlbot_gui():
    assert DEV_TOML.name.endswith(".script.toml")


def test_dev_script_logo_exists():
    assert (DOJO_DIR / settings(DEV_TOML)["logo_file"]).is_file()


def test_run_command_survives_rlbot_core_quoting():
    # Core starts it as `/bin/sh -c "<command>"`, so a double quote would end the argument.
    assert '"' not in settings(DEV_TOML)["run_command_linux"]


@pytest.mark.skipif(os.name != "posix", reason="needs /bin/sh")
def test_run_command_starts_dojo_from_the_checkout_with_the_dedicated_venv(tmp_path):
    python = tmp_path / ".local/share/rldojo-dev/venv/bin/python"
    python.parent.mkdir(parents=True)
    python.write_text('#!/bin/sh\nprintf "%s\\n" "$@" "$PWD"\n')
    python.chmod(python.stat().st_mode | stat.S_IXUSR)

    result = subprocess.run(["/bin/sh", "-c", settings(DEV_TOML)["run_command_linux"]],
                            cwd=DOJO_DIR, env={"HOME": str(tmp_path)}, text=True,
                            capture_output=True, check=True)

    # -u: RLDojo's keyboard diagnostics must not sit in a pipe buffer.
    assert result.stdout.splitlines() == ["-u", "dojo.py", str(DOJO_DIR)]
    assert (DOJO_DIR / "dojo.py").is_file()


def test_script_takes_its_identity_from_the_dev_config(monkeypatch):
    """Core sets RLBOT_AGENT_ID from the toml; it must win over Dojo's built-in default."""
    import dojo

    agent_id = settings(DEV_TOML)["agent_id"]
    monkeypatch.setenv("RLBOT_AGENT_ID", agent_id)
    assert dojo.Dojo()._game_interface.agent_id == agent_id
