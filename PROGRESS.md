# SysDash: progress and resume notes

_Last updated: 2026-12-22. Hand this file to Claude at the start of a new session._

## What SysDash is
A GTK4 + libadwaita Python desktop app (`sysdash.py`, one file, no pip packages) showing system health, charts, per-core CPU, top processes, network, battery, drives, sound controls, configuration, date/time and user. It has a tray icon, Preferences, report export, keeps running when closed, can start at login, and sends alerts. The current version is **1.5**. See `README.md` for features and the version log.

## Current state
- **Local app:** installed in the app menu as `io.github.mahmudsiddekyswapnil.SysDash`, working and tested (full test passed).
- **Snap packaging:** written (`snap/snapcraft.yaml`, `snap/local/`, `data/*.metainfo.xml`). The YAML parses and the AppStream file validates. **Not built or tested yet.**
- **Git:** the user committed up to v1.4 themselves (latest `e3070e7 update ui`). **v1.5 changes (Preferences, CPU Cores, Export Report) are not committed.** Their commits use their Gmail address, so all commits need the author rewritten to the noreply email before pushing.
- **GitHub:** not pushed. `gh` is not installed on this machine (an earlier install attempt didn't take).
- **Commit email:** the user chose to use their **private GitHub noreply email** instead of Gmail. Amend the author before pushing (needs the user ID from `gh api user`).

## Where we stopped: publishing to the Snap Store, guided step by step
Full guide: `PUBLISHING.md`. Steps:
1. ✅ **Install tools (done 2026-12-22):** snapcraft 9.3.0, LXD 6.10.3, user in the `lxd` group (needed a reboot). Docker is also installed and can block LXD container internet during builds.
2. ✅ **Store account (done 2026-12-22):** logged in, name `sysdash` registered.
3. ✅ **Build and test (done 2026-12-22):** the snap (rev x4) passed the whole checklist with permissions connected; start at login not yet tested. Fixes: the launcher uses the runtime's python3.12, a `dbus` session slot for the app ID (store may review it by hand; unverified), and the `contact` field. Docker blocks LXD IPv4, so re-run the two `iptables -I DOCKER-USER … lxdbr0` rules before every build after a reboot.
4. ☐ Install `gh`, log in, amend the commit email, create the public `sysdash` repo and push
5. ☐ `snapcraft upload --release=edge`, test, then `release … stable`
6. ☐ Store listing: screenshots and a category

## Known risks to check during the first snap build
- Sound: whether `wpctl` inside the snap can change volume or the default device with the `pipewire` permission
- Bundled `python3` and `python3-gi` from the stage packages working with the GNOME 46 runtime (GTK 4.14)
- `network-manager-observe` auto-connect is unclear (the snapd source contradicts itself)

## Open items for the user
- Company IP check before publishing (the account uses a company email)
- Screenshots for the store listing

## How to resume
Open Claude Code in `~/Desktop/ai-project` and say:
> Read PROGRESS.md and continue the snap publishing from step 4.

Then paste the output of `snapcraft --version && lxc list`.
