<p align="center">
  <img src="docs/logo-animated.png" alt="Containment logo, a test tube bubbling" width="128">
</p>

<h1 align="center">Containment</h1>

<p align="center"><b>The Linux mod manager for everything Abiotic Factor's in-game mod browser can't load.</b></p>

UE4SS and Nexus mods, one-click Proton setup, profiles, a crash finder and world backups, in a single AppImage.

Unofficial. Not affiliated with Deep Field Games or Playstack.

> **Made by AI.** All of Containment's code, this README and the logo animation were written by Claude, Anthropic's
> AI. I (DarkZennen) didn't write the code. The idea, the feature list and the design decisions are mine, and I've
> tested it on my own Bazzite setup with my own mods. Bug reports are welcome, and fixes will be made the same way.

![Containment's main window](docs/screenshots/main.png)

## Why use it alongside the in-game mod browser?

The game's own **MODS** menu (since 1.5) handles official mod.io mods, and it's the best way to get those.
Containment doesn't replace it. Containment is for the other half of modding Abiotic Factor:

- **UE4SS and script mods.** Official mods can't add sandbox settings, keybinds or new levels. Lua mods made with
  UE4SS can, and they only come from Nexus.
- **Linux setup done for you.** Under Proton, UE4SS won't load without a DLL override in Steam's launch options.
  Containment installs UE4SS and sets that option for you.
- **The tools unofficial mods don't get.** The in-game browser doesn't see Nexus mods, so they get no update checks,
  no profiles and no help when they break. Containment adds all of that.

The two work side by side. Containment never touches mods installed through the in-game browser.

## Features

**Get mods**
- Browse, search and download from Nexus inside the app, or use **Mod manager download** on the website
- Drop in `.zip`, `.7z`, `.rar`, loose `.pak` files or folders
- Finds mods you already installed by hand, checks them and takes them over
- Update checks for every Nexus mod, and **Link to Nexus** for mods added from a file

**Stay organised**
- **Profiles**, like Mod Organizer 2: mods are installed once, and each profile has its own set switched on and its
  own mod settings. A profile can also keep its own game settings and its own worlds.
- **Share a mod list** as a file friends can import (missing mods download automatically), or as a list with
  Nexus links to paste in Discord
- **Config editor** for game settings, world sandbox settings, UE4SS settings and each mod's config. INI files open
  as a form with a search box. Every save keeps a backup and can be undone.
- **Dedicated server sync**: copy a profile's mods to a server folder or a mounted share (an Unraid appdata
  share, for example)

**When things break**
- **Find the crashing mod**: switches half the suspects off each round, you play, and say whether it crashed.
  About 4 rounds finds one mod out of 15. Your profile is put back at the end.
- **Crash reports** that collect the UE4SS log, the game log and crash files, and point at likely culprits
- **World backups** taken automatically before you play whenever your mods changed, with one-click restore
- **Game update warning** after Steam updates Abiotic Factor, since UE4SS and code mods often break
- **Mods active** switch takes every mod out of the game, loader included, and puts it all back the same way

## Screenshots

| | |
|---|---|
| ![Config editor showing game settings as a form](docs/screenshots/config.png) | ![Editing a mod's config.lua](docs/screenshots/config-mod.png) |
| **Config editor** for game, world, UE4SS and mod settings | **Mod settings** are kept per profile |
| ![Profiles menu](docs/screenshots/profiles.png) | ![Crash finder running](docs/screenshots/crash-finder.png) |
| **Profiles**, sharing and importing mod lists | **Find the crashing mod**, a few test runs at a time |

Screenshots use a demo setup with example mod names.

## Install

1. Download [`Containment-x86_64.AppImage`](https://github.com/DarkZennen/containment/raw/releases/Containment-x86_64.AppImage)
   (always the newest version).
2. `chmod +x Containment-x86_64.AppImage`, then run it. [Gear Lever](https://flathub.org/apps/it.mijorus.gearlever)
   is an easy way to add it to your app menu and keep it updated.
3. Work left to right along the three status boxes at the top: game found, UE4SS installed, Proton launch option set.
   Close Steam when setting the launch option, because Steam overwrites the change otherwise.

Needs x86_64 Linux with glibc 2.34 or newer (Bazzite, Fedora 35+, Ubuntu 22.04+, Arch and others). Works with
native and Flatpak Steam and finds Steam libraries on any drive.

## Updates

Containment checks for a new version when it starts and shows a banner when one is out. **Update** shows what's
changed and installs it in place; it starts the next time you open Containment, or right away with **Restart now**.
The previous version is kept beside it as `.previous`. **More → What's new** shows the changelog any time, and
automatic checks can be turned off in the update window.

Builds are published on the [`releases`](../../tree/releases) branch. The full history is in
[CHANGELOG.md](containment/CHANGELOG.md).

## Nexus

Browsing and update checks need no account. For downloads:

| | What happens when you click Get |
|---|---|
| No API key | Nexus opens in your browser; Containment watches your Downloads folder and adds the file |
| Free account + key | Same, or use **Mod manager download** on the website to send it straight here |
| Premium + key | Downloads inside the app |

Add your key under **More → Nexus account**. It's stored in `~/.local/share/containment/nexus.json`, readable only
by you, and sent only to Nexus. If another app (Jackify, for example) already handles Nexus links, links for other
games are passed on to it.

## How it handles your files

- Mods live in `~/.local/share/containment/library` and are copied into the game only while they're switched on.
- Files Containment didn't put there are never overwritten.
- Settings a UE4SS mod saves in its own folder are kept when you switch it off, update it or change profiles.
- Logs are in `~/.local/share/containment/logs`. Attach `containment.log` when reporting a bug.

## A note on game updates

Abiotic Factor 1.5 changed a lot of the game's code, so many Nexus mods made before it won't work until their
author updates them. Containment shows which mods didn't load, and the crash finder narrows down the rest.

## Build from source

Tests run with `CONTAINMENT_7ZZ=/path/to/7zz NEXUS_SCHEMA=/path/to/schema.graphql pytest tests`.
`build-appimage.sh` lists what it needs at the top.

## Credits and license

UE4SS is by the UE4SS contributors, with the Abiotic Factor bundle by igromanru. Archives are opened with 7-Zip.
Built with Qt for Python. Code written by Claude (Anthropic); idea, direction and testing by DarkZennen.

MIT licensed. The AppImage also contains Python, Qt/PySide6 (LGPL v3) and 7-Zip (LGPL + unRAR restriction).
