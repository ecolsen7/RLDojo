"""RLDojo's saved files land in the platform directories, never in a literal %APPDATA% folder."""
import os
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="checks the XDG layout")


@pytest.fixture
def xdg(tmp_path, monkeypatch):
    config, data, cwd = tmp_path / "config", tmp_path / "data", tmp_path / "cwd"
    cwd.mkdir()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config))
    monkeypatch.setenv("XDG_DATA_HOME", str(data))
    monkeypatch.chdir(cwd)
    yield config, data
    assert os.listdir(cwd) == [], "nothing may be written to the working directory"


def test_race_records_saved_under_data_dir(xdg):
    from race_record import RaceRecord, RaceRecords, get_race_records, store_race_records

    _, data = xdg
    records = RaceRecords(records={})
    records.set_record(RaceRecord(number_of_trials=3, time_to_finish=12.5))
    store_race_records(records)

    assert (data / "RLDojo" / "race_records.json").is_file()
    assert get_race_records().get_previous_record(3) == 12.5


def test_custom_scenario_saved_under_data_dir(xdg):
    from custom_scenario import CustomScenario, get_custom_scenarios
    from scenario import ScenarioModel

    _, data = xdg
    CustomScenario(name="kickoff", scenario=ScenarioModel()).save()

    assert (data / "RLDojo" / "Scenarios" / "kickoff.json").is_file()
    assert list(get_custom_scenarios()) == ["kickoff"]


def test_custom_playlists_loaded_from_data_dir(xdg):
    from custom_playlist import CustomPlaylistManager
    from playlist import Playlist, PlaylistSettings

    _, data = xdg
    manager = CustomPlaylistManager(renderer=None, main_menu_renderer=None)
    assert manager.load_custom_playlists() == {}
    playlists_dir = data / "RLDojo" / "Playlists"
    assert playlists_dir.is_dir(), "the playlists directory is still created on first use"

    playlist = Playlist(name="mine", description="d", scenarios=[], settings=PlaylistSettings())
    (playlists_dir / "mine.json").write_text(playlist.model_dump_json())
    assert manager.load_custom_playlists()["mine"].name == "mine"


def test_hotkey_bindings_saved_under_config_dir(xdg):
    from input_management.custom_hotkey_manager import CustomHotkeyManager

    config, _ = xdg
    # The constructor starts controller and keyboard listeners; this method needs neither.
    manager = CustomHotkeyManager.__new__(CustomHotkeyManager)

    path = manager.get_hotkey_config_path()

    assert path == str(config / "RLDojo" / "hotkey_bindings.json")
    assert (config / "RLDojo").is_dir(), "the config directory is still created on first use"
