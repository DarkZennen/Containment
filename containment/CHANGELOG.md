# Changelog

## 0.7.1

### New
- **Mod packs carry your mod settings.** Settings files you changed in UE4SS mods (by hand or in the config editor) go into the pack, and your friend's copy starts with them. Their download stays untouched, so they can still change the settings themselves.
- **Include switched-off mods.** A tick box in *Share this profile* adds the mods switched off in that profile; they arrive installed and switched off, like yours.

## 0.7.0

### New
- **Mod packs: share a profile with the mod files included.** In *Share this profile*, choose *Save with mod files…* to save one .zip with every mod in the profile. Your friend picks it in *Import a mod list* and the mods are added straight away, so they don't need a Nexus account or Premium. Nexus links come along, so update checks still work, and mod parts you switched off stay off.
- Mod authors set their own sharing rules, so send packs to friends you play with rather than uploading them anywhere.

### Fixed
- Importing a mod list with the same name as one of your profiles (often “Default”) replaced that profile's mods and then didn't switch any of them on. Containment now suggests a new name like “Default (shared)”.

## 0.6.4

### New
- **Copy buttons on logs:** the UE4SS log window has *Copy all*, game sessions and crash reports have *Copy report*, and the server crash finder has *Copy*, so you can paste them anywhere.

## 0.6.3

### Fixed
- A mod's details could be squeezed and cut off at the top and bottom when it had a lot to say. The details panel now scrolls instead.

## 0.6.2

### Fixed
- The server crash finder's window couldn't be closed, not even after it finished, which also kept Containment from quitting.

## 0.6.1

### Fixed
- The server crash finder missed crashes when the game panel restarted the crashed server by itself, because the game moves its old log aside when it starts again. It now also checks those older logs, the server's crash reports, and whether the panel restarted the server.
- The crash finder waits 3 minutes after the server finishes starting before calling a round fine, instead of 75 seconds.
- Containment couldn't be closed while it was busy sending mods to a server, or while the crash finder was running. It now asks whether to quit or stop instead.

### New
- **Join each round:** if your server only crashes once someone joins, choose *Start, I'll join each round*. After each restart, join the server, then press *It crashed* or *It works*. A crash Containment sees by itself still counts.

## 0.6.0

### New
- **Connect a dedicated server to its game panel** (Pelican or Pterodactyl). In Dedicated servers, choose *Connect game panel…* and enter the panel's address, an API key you make in the panel, and the server's id (filled in for you when the folder name has it). The key is stored only on your computer, readable only by you.
- **Find the mod that crashes your server.** With the panel connected, *Find the crashing mod…* restarts the server with different sets of its mods and watches its log each time, halving the suspects until one is left. It first starts the server with none of your mods, to make sure the crash comes from them at all. At the end you can leave the culprit off the server or put everything back; either way the server is started again.
- After sending mods to a connected server, Containment offers to restart it so it loads them.

## 0.5.9
- **Server sync now respects mod parts.** Parts you switched off (like Better Boxy's Boxy Awareness) were still being sent to dedicated servers, which could crash them. They're left out now, and a part that's on the server but switched off is taken off at the next send. The server list says which parts are left out.

## 0.5.8
- Fixed **Send mods to server** failing with "TypeError: 'bool' object is not iterable" in 0.5.7. Nothing was sent when it failed.

## 0.5.7
- **See what versions your server has.** The Dedicated servers window compares each mod on the server with your copy: same version, different version, partly there, or not there yet. It also lists mods on the server that aren't from your profile, since players usually need those too. Press **Check server** to check again.
- **Files put on a server by hand are safe.** A UE4SS mod folder that was already on the server is never deleted when you untick that mod, including on servers synced by an older version. Files identical to yours are looked after from now on; different ones are left alone, and you're asked whether to replace them with your copy.
- **Clear message when the server folder can't be written to**, instead of "Something unexpected went wrong".
- Where-it-goes guesses run when Containment starts, not only during update checks.
- Buttons wrap onto a second line in a narrow window instead of cutting off their labels, and the status line no longer shows a cut-off second line.

## 0.5.6
- **Parts.** Mods with more than one set of pak files or more than one UE4SS folder list each part with its own switch, so you can turn off a broken part and keep the rest. Parts are remembered through updates and per profile.
- **No more duplicates.** When a Nexus mod has the same files as mods Containment found in your game folder, it offers to merge them into one. What was on or off carries over to the parts. Downloads offer this straight away; for mods you already have, use **Merge** in the mod's details.
- **Crash reports name the part** to blame, and **Turn off likely causes** turns off just that part.
- **The crash finder can narrow a mod down to a part**: when it finds a mod with several parts, press **Narrow down to a part**.
- **Better guesses for where a mod goes** when its Nexus page doesn't say: from the files inside it (interface and sound files mean players' PCs only, game data means server and players), then its Nexus category. Guesses are marked as guesses, and the server window marks mods whose page doesn't say as **not stated**.

## 0.5.5
- **Server sync knows which mods belong on the server.** Containment reads each Nexus mod page for what the author says about multiplayer ("don't install on a dedicated server", "only the host needs it", "install on both") and sorts mods into players' PCs only, server only, or server and players.
- Mods for players' PCs only are left out when sending mods to a server. Mods whose page doesn't say are still sent, since most need to be on the server and every player's PC. You can still tick or untick any mod.
- **Where it goes** in each mod's details shows what was found, quotes the sentence it came from, and lets you change it.
- Browse Nexus shows where a mod goes before you download it.

## 0.5.4
- **Mods link to Nexus by themselves.** Mods added from the game folder or a file are looked up on Nexus once, and linked when exactly one Nexus mod matches the name, so they get update checks without any setup. Containment picks the file you most likely have, so an older copy still shows its update.
- **Browse links what you already have.** Opening the Nexus page of a mod you already have now links it straight away instead of asking you to search for it again. If it's the wrong mod, **Not the same mod** undoes it.
- Fixed: after linking a mod, Browse Nexus kept saying you might already have it.
- **Change Nexus link** under Installed, for fixing a link that points at the wrong page.

## 0.5.3
- **Browse Nexus recognises UE4SS however a mod lists it.** Mods that link UE4SS's GitHub page or just name it no longer show "UE4SS: Not installed" when you have it. When UE4SS really is missing, there's now an **Install UE4SS** button right there.
- **Spots mods you already have.** When a Nexus mod matches one you added from the game folder or a file, Browse says so and offers **Link it** instead of letting you install a second copy.

## 0.5.2
- **Crash reports name the mod behind a broken game file.** When a crash names a game file (like `NPC_Boxy`), Containment checks which of your pak mods contain it and lists them as likely causes. Older crash reports are rechecked when you open them.
- Crashes that usually come from pak mods made for an older game version now say so, even when no mod contains the file.
- The game sessions list no longer cuts off each entry's second line.

## 0.5.1
- **Updates inside the app.** Containment checks GitHub when it starts and shows a banner when a new version is out. Read what changed, then update with one click; the new version starts when you restart.
- **What's new** window after each update, and any time from **More → What's new**.
- **Check for Containment updates** in the More menu, with an option to skip a version or turn automatic checks off.

## 0.5.0
- **Profiles** that work like Mod Organizer 2: mods are shared, and each profile has its own mods switched on and its own mod settings. A profile can also keep its own game settings and its own worlds.
- **Share a mod list** as a file friends can import, or as a list with Nexus links for Discord.
- **Config editor** for game settings, world settings, UE4SS settings and each mod's config, with a form for INI files and undo.
- **World backups** before you play whenever your mods changed, with one-click restore.
- **Dedicated server sync** to a server folder or network share.
- **Find the crashing mod** by switching half the suspects off each round.
- **Game update warning** after Steam updates Abiotic Factor.
- **Link to Nexus** for mods added from a file, so they get update checks.

## 0.4.2
- Understands Nexus's newer download file names, so update checks match the right file.
- Asks before quitting while Nexus downloads are still going, and cleans up unfinished ones.
- Faster refreshes, fewer false "update available" results, and UE4SS can be removed while mods are paused.

## 0.4.1
- New logo with a transparent background.

## 0.4.0
- **Logging and crash reports**: every game session is tracked, and crashes are collected with the UE4SS log, game log and the mods most likely to blame.

## 0.3.1
- New test-tube logo that bubbles when you hover over it.

## 0.3.0
- **Finds mods you installed by hand**, checks they're set up right, and takes them over.

## 0.2.3 and earlier
- Browse, download and update Nexus mods inside the app.
- Nexus "Mod manager download" links open in Containment, including on KDE.
- Mods downloaded in any archive format are recognised, whatever the file is called.
- Installs UE4SS, sets the Proton launch option, and switches mods on and off without losing their settings.
