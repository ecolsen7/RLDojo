# RLDojo on Linux (run from source)

This guide runs RLDojo from a source checkout on Linux, as a separate RLBot v5 script named **RLDojo Linux (Dev)**. It is written for Fedora KDE Plasma (Wayland) with Rocket League running through Steam/Proton. The commands use the fish shell. RLDojo must **not** be run as root.

Your botpack RLDojo is not modified. There is no standalone Linux executable yet.

## Why the botpack version fails on Linux

- The `keyboard` library reads `/dev/input` directly, which needs root. RLDojo therefore failed while initialising.
- With `rlbot` 2.0.0-beta.57 or earlier, a packaged build can also report `name 'exit' is not defined`. That message comes from `rlbot` hiding the original startup error; beta.58 fixes it.
- Saved files went into a folder literally named `%APPDATA%`, because that Windows variable doesn't exist on Linux.

## How the Linux version reads the keyboard

Rocket League under Proton is an X11 program running on Xwayland, the X server inside your Wayland session. RLDojo listens there with `pynput`, using its X11 backend only.

- It needs no root and no membership of the `input` group.
- It only listens; Rocket League still receives every key.
- It acts on a key only while Rocket League is the focused window. If the focused window can't be determined, the key is ignored.

## What works and what doesn't

| Supported | Notes |
|---|---|
| Opening the menu (`m`) and navigating it (arrows, `Enter`, `b`, `Tab`) | While Rocket League is focused |
| Typing names (letters, `-`, `_`, `Backspace`) | Letters are always entered in lowercase |
| Custom keyboard and controller bindings, and rebinding | Bindable actions: reset shot, toggle timeout, toggle freeze scenario |
| Letter keys with `Shift` or `Caps Lock` | Treated the same as the lowercase letter |
| Controller bindings when the keyboard is unavailable | The menu itself needs the keyboard |

| Not supported or limited |
|---|
| Rocket League running as a native Wayland client (`PROTON_ENABLE_WAYLAND=1`): no keys are detected. |
| Menu navigation with a controller. |
| Keys don't fire while `Ctrl`, `Alt` or `Super` is held. |
| Rocket League is recognised by its window class or title. A game or Proton update could change them. |
| A key pressed at the instant of an `Alt+Tab` may be counted for either window. |

## Where files are saved

| Files | Location |
|---|---|
| `hotkey_bindings.json` | `$XDG_CONFIG_HOME/RLDojo`, by default `~/.config/RLDojo` |
| `Scenarios/`, `Playlists/`, `race_records.json` | `$XDG_DATA_HOME/RLDojo`, by default `~/.local/share/RLDojo` |

### Recovering files from a `%APPDATA%` folder

Earlier versions may have left a folder named `%APPDATA%` on your system. RLDojo does not move it. To find it:

```fish
find ~ -type d -name '%APPDATA%' 2>/dev/null
```

To copy its contents without overwriting newer files, replace the first line with a path found above. Messages about missing files only mean you never saved that kind of file.

```fish
set old '/path/to/%APPDATA%/RLDojo'
mkdir -p ~/.config/RLDojo ~/.local/share/RLDojo
cp -a --update=none $old/Scenarios $old/Playlists $old/race_records.json ~/.local/share/RLDojo/
cp -a --update=none $old/hotkey_bindings.json ~/.config/RLDojo/
```

## Install

You need RLBot v5, a checkout of this repository, and Python 3.13. Fedora's default `python3` may be 3.14, which can't install `pygame`.

1. Install Python 3.13 (only this step uses `sudo`):

   ```fish
   sudo dnf install python3.13
   ```

2. Create a dedicated virtual environment. The script configuration expects exactly this path:

   ```fish
   python3.13 -m venv ~/.local/share/rldojo-dev/venv
   ```

3. Install the dependencies. Replace `~/code/RLDojo` with your checkout:

   ```fish
   cd ~/code/RLDojo
   ~/.local/share/rldojo-dev/venv/bin/python -m pip install --no-deps -r requirements-linux-dev.txt
   ```

   `--no-deps` is intentional. `pynput` declares a dependency on `evdev`, which RLDojo never loads and which would need a C compiler to install. `pip check` will report `evdev` as missing; that is expected.

4. Check that the keyboard backend can start:

   ```fish
   cd Dojo
   ~/.local/share/rldojo-dev/venv/bin/python -c "from input_management.keyboard_backend import create_keyboard_backend; create_keyboard_backend()"
   ```

   Expect `RLDojo keyboard: Xwayland listener ready`. This does not prove that keys arrive from the game; the checklist below does.

## Register the script in RLBot

1. In the RLBot GUI, click **Add/Remove**, then **Add File**.
2. Select `Dojo/dojo-linux-dev.script.toml` in your checkout.

   Use **Add File**, not **Add folder**. Adding the folder also picks up `dojo.script.toml`, which has the same ID as the botpack RLDojo.
3. Under **Scripts**, enable **RLDojo Linux (Dev)** and leave the original **RLDojo** disabled.
4. Under **Mutators**, set `Match Length` to Unlimited and `Respawn Time` to Disable Goal Reset.
5. Under **Extras**, enable state setting and rendering.
6. Put a human on Blue and a bot on Orange, then start the match.

The script runs your checkout directly. After editing the source, start a new match to load the changes; nothing needs rebuilding.

## Messages in the log

| Message | Meaning |
|---|---|
| `Xwayland listener ready` | The listener can start |
| `first key event received while Rocket League is focused` | Keys from the game are arriving |
| `ignoring keys while Rocket League is not the focused window` | Normal after switching away. If it appears while you are in the game, the window wasn't recognised |
| `keyboard unavailable (stage '…')` | Keyboard disabled; see below |

| Stage | Likely cause |
|---|---|
| `no-display` | `DISPLAY` is not set for the RLBot process |
| `display-open` | The X server can't be reached |
| `no-record` | The X server lacks the RECORD extension |
| `import` | A dependency is missing; repeat install step 3 |
| `wrong-backend` | `pynput` did not use its X11 backend |
| `listener-start` | The listener failed to start; the log includes the error |

## Manual test checklist (Fedora KDE Wayland)

- [ ] RLDojo starts from RLBot without root; the human and bot spawn
- [ ] The log shows the listener ready, then the first key event from Rocket League
- [ ] `m` opens the menu; arrows, `Enter`, `b` and `Tab` navigate it
- [ ] The car still responds to the keyboard while the menu is in use
- [ ] A custom scenario can be named, including `-`, `_` and `Backspace`
- [ ] With `Caps Lock` on, and with `Shift` held, `m` still opens the menu
- [ ] Training scenarios start and reset
- [ ] A keyboard hotkey and a controller hotkey can be bound and used
- [ ] Typing in a browser or terminal does nothing in RLDojo
- [ ] Bindings and saved scenarios are still there after a restart
- [ ] No folder named `%APPDATA%` is created
- [ ] Stopping the match ends RLDojo without a hang or error
- [ ] A normal RLBot match and the original RLDojo entry are unchanged

## Disable or remove

- **Disable:** switch off **RLDojo Linux (Dev)** in the Scripts list.
- **Remove:** click **Add/Remove** and remove the `dojo-linux-dev.script.toml` path, then delete the environment:

  ```fish
  rm -r ~/.local/share/rldojo-dev
  ```

Your saved scenarios and bindings stay in the locations listed above.

## What has been tested

Package versions are pinned in [`requirements-linux-dev.txt`](../requirements-linux-dev.txt).

| Level | What |
|---|---|
| Verified in a Linux container (CPython 3.13.18, no display) | A clean install from the pinned file; `dojo` imports and takes the dev script's ID; the `no-display` and `display-open` messages |
| Tested with stand-ins | Key dispatch, focus check, hotkeys, rebinding, cleanup, Windows use of the `keyboard` library, the run command through `/bin/sh` |
| Verified on a Fedora KDE Wayland machine, with a standalone probe script (Python 3.14) | Key presses reach an unprivileged X11 listener while Rocket League is focused, and the game still receives them |
| Not yet tested | RLDojo itself on a real machine: registration in the GUI, the live listener, focus detection, menus, typing and rebinding in game |

The RLBot launch behaviour described here was read from the RLBot core and GUI source, not observed in a running GUI.
