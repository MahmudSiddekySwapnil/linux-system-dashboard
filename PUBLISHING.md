# Publishing SysDash to the Snap Store (Ubuntu App Center)

Ubuntu's **App Center** lists snaps from the **Snap Store** (snapcraft.io). This guide takes SysDash from this folder to a public listing.

Status (2026-12-23): 1.5 was built and uploaded as revision 1, but its sound controls and Wi-Fi name don't work, so **don't release revision 1 to stable**. 1.5.1 fixes both in the source and **was built on 2026-12-23 but has not been tested as a snap or uploaded yet**.

## Files
| File | Purpose |
|---|---|
| `snap/snapcraft.yaml` | Build recipe: core24 base, GNOME extension (GTK4), permissions |
| `snap/local/sysdash-wrapper` | Starts SysDash with the Python bundled in the snap |
| `snap/local/io.github.mahmudsiddekyswapnil.SysDash.desktop` | Menu entry inside the snap |
| `data/io.github.mahmudsiddekyswapnil.SysDash.metainfo.xml` | Store listing text (AppStream); also needed for Flathub |
| `icons/` | App + tray icons |

## 1. One-time setup (run in a normal terminal: needs your sudo password)
```bash
sudo snap install snapcraft --classic
sudo snap install lxd
sudo lxd init --auto
sudo usermod -aG lxd "$USER"   # then log out and back in
```
Create an Ubuntu One account at https://snapcraft.io (top right: "Sign in"), then:
```bash
snapcraft login
snapcraft register sysdash     # reserves the name; if taken, change `name:` in snap/snapcraft.yaml
```

## 2. Build and test locally
```bash
cd ~/Desktop/ai-project
snapcraft pack                 # builds sysdash_1.5.1_amd64.snap in an LXD container (first build is slow)
sudo snap install --dangerous ./sysdash_1.5.1_*.snap
sudo snap connect sysdash:system-observe
sudo snap connect sysdash:hardware-observe
sudo snap connect sysdash:mount-observe
sudo snap connect sysdash:network-observe
sudo snap connect sysdash:network-manager-observe   # first check `snap connections sysdash`: it may connect by itself
sudo snap connect sysdash:process-control
sudo snap connect sysdash:pipewire
snap run sysdash
```
Stop the non-snap version first (☰ → Quit), since both use the same app ID.

**Test checklist** (tick each in both states: permissions connected, then disconnected with `sudo snap disconnect sysdash:<plug>`):
- [ ] Window opens, icon shows in dock and tray
- [ ] Health: CPU, RAM, disk shows your real disk (not 100%), temperature
- [ ] Chart draws
- [ ] Processes: full list when connected, a "snap connect" note when not
- [ ] End button works on your own app (e.g. a spare `gedit`)
- [ ] Network: Wi-Fi name + signal, IP, speeds
- [ ] Battery card values
- [ ] Drives: `/` and `/boot/efi`
- [ ] Sound: volume and mute for speaker + mic, device picker
- [ ] CPU Cores card: a bar and clock per core; Health shows disk read/write speed
- [ ] Alerts: a notification appears (in Preferences, set the temperature limit below the current temperature)
- [ ] Preferences: refresh rate, hiding a card, alert limits all apply immediately and survive a restart
- [ ] Export Report (Ctrl+E): the save dialog opens and the .md file is written
- [ ] Close the window: it keeps running; Show/Quit work from the tray
- [ ] Start at login: switch it on, log out and in, and SysDash starts hidden

Paste any errors from `snap run sysdash` back into the chat to fix them.

## 3. Publish
```bash
snapcraft upload --release=edge sysdash_1.5.1_*.snap    # testers: sudo snap install sysdash --edge
# when happy:
snapcraft release sysdash <revision> stable
```
Then, on https://snapcraft.io/sysdash/listing, add **screenshots** (2–4 of the window), check the description, set the category to *Utilities* / *Monitoring*, and publish the listing.

## Permissions (snap "interfaces")
Source: snapd source code, `interfaces/builtin/*.go` (https://github.com/canonical/snapd). The snapcraft.io docs pages were login-gated when checked on 2026-12-21.

| Interface | Connected automatically? | Used for |
|---|---|---|
| network, unity7 | Yes | Local IP; tray icon + notifications |
| network-manager-observe | Unclear: the declaration and the code disagree. Test it | Wi-Fi name and signal |
| system-observe | No: `snap connect` | Full process list |
| process-control | No | End button (own processes) |
| hardware-observe | No | Temperature, battery, GPU |
| mount-observe | No | Drives list |
| network-observe | No | Network status |
| pipewire | No | Sound controls (`wpctl`). Untested whether volume and default-device changes are allowed |

Without a permission, that part of SysDash shows "Needs permission — run: snap connect sysdash:<name>" instead of breaking.

**Auto-connection:** to have these connected automatically for all users, you can ask the store reviewers on the Snapcraft forum (category *store-requests*) with a justification for each. This is from general snap-store practice, not verified in this session. Expect `system-observe`, `hardware-observe` and `mount-observe` to be the most likely to be granted, and `process-control` the least.

## Before you publish
- [ ] Company IP: confirm you're allowed to publish this under your own name
- [ ] Push the source to https://github.com/MahmudSiddekySwapnil/sysdash (the store listing links there)
- [ ] Screenshots
