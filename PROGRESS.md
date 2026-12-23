# SysDash: progress and resume notes

_Last updated: 2026-12-23. Read this first when resuming work._

## What SysDash is
A GTK4 + libadwaita Python desktop app (`sysdash.py`, one file, no pip packages) showing system health, charts, per-core CPU, top processes, network, battery, drives, sound controls, configuration, date/time and user. It has a tray icon, Preferences, report export, keeps running when closed, can start at login, and sends alerts. The current version is **1.5.1** (built 2026-12-23, not tested as a snap or uploaded yet). See `README.md` for features and the version log.

## Current state
- **Local app:** installed with `install.sh` on 2026-12-23. The snap version was removed from this machine.
- **Snap packaging:** 1.5 was built and uploaded (revision 1), but **sound and the Wi-Fi name/signal do not work in it. Do not release revision 1 to stable.** 1.5.1 fixes both in the source. The sound paths were tested in the 1.5 sandbox; the Wi-Fi fix follows snapd 2.78's rules but is **not tested in a sandbox yet**.
- **Git:** everything for 1.5.1 is committed on `main`, including the later Wi-Fi and settings fixes. History was rewritten on 2026-12-23, so commit IDs from `ac89bf6` onward are new.
- **GitHub:** compare with `git fetch && git status`.
- **Store (checked 2026-12-23):** only revision 1 (1.5) is uploaded and nothing is released on any channel, so App Center can't show SysDash.
- **Commit email:** this repo uses the private GitHub noreply email. Older commits keep the Gmail address (user's choice).

## Where we stopped: publishing to the Snap Store, guided step by step
Full guide: `PUBLISHING.md`. Steps:
1. ✅ **Install tools (done 2026-12-22):** snapcraft 9.3.0, LXD 6.10.3, user in the `lxd` group (needed a reboot). Docker is also installed and can block LXD container internet during builds.
2. ✅ **Store account (done 2026-12-22):** logged in, name `sysdash` registered.
3. ⏳ **Build and test:** 1.5 was built on 2026-12-22 and recorded as passing, but sound and Wi-Fi were found broken on 2026-12-23. 1.5.1 was built on 2026-12-23 (`sysdash_1.5.1_amd64.snap`). **Next: install it and re-run the checklist**, especially sound, Wi-Fi and start at login. Docker can block LXD IPv4 (the 2026-12-23 build worked without checking the rules); if a build has no internet, re-run the two `iptables -I DOCKER-USER … lxdbr0` rules. Notes from 1.5: the launcher uses the runtime's python3.12, a `dbus` session slot covers the app ID, and the `contact` field was added.
4. ✅ **GitHub (done 2026-12-22):** repo renamed linux-system-dashboard → `sysdash` (public), commit ac89bf6 (v1.5) pushed. The repo uses the noreply email 110760561+MahmudSiddekySwapnil@users.noreply.github.com; old commits keep the Gmail (user chose to leave history).
5. ⏳ **Upload (2026-12-22):** uploaded to edge, the store says "will need manual review: deny-connection constraint (interface attributes)" because of the `dbus` slot. Review request posted 2026-12-22 (STORE-REQUEST.md on forum.snapcraft.io, store-requests); waiting for the review. Fallback: drop the slot. Upload 1.5.1 once step 3 passes.
6. ☐ Store listing: screenshots and a category

## To check in the 1.5.1 snap build
- Sound card: volume, mute and switching the default device
- Wi-Fi name and signal (needs `network-manager-observe` and `network-observe` connected)
- Whether `network-manager-observe` connects automatically (it was connected by hand on this machine)

## Open items for the user
- Company IP check before publishing (the account uses a company email)
- Screenshots for the store listing

## How to resume
Open the project in `~/Desktop/ai-project` and start from:
> Read PROGRESS.md and continue the snap publishing from step 3 (install and test 1.5.1).
