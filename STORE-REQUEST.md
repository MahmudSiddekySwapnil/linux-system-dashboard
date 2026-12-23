# Snap Store review request: sysdash

## How to post it
1. Open https://forum.snapcraft.io and log in with your snapcraft (Ubuntu One) account.
2. **+ New Topic** → category **store-requests**.
3. Copy the **title** and the **post** below, then submit.
4. Reviewers reply in the thread. Watch for questions and answer them there.

Status after posting: wait for the reply, then run `snapcraft revisions sysdash` to see if revision 1 was approved.

---

## Title
```
sysdash: dbus slot approval + auto-connect for observe interfaces
```

## Post
```
Hello,

I'm requesting a review for my snap **sysdash** (revision 1, edge), a small
GTK4 system dashboard: CPU / RAM / disk / temperature, processes, network,
battery, drives and sound controls.

- Source: https://github.com/MahmudSiddekySwapnil/sysdash
- License: MIT
- Confinement: strict, gnome extension (core24)

### 1. dbus slot (upload is blocked on this)

The upload needs manual review because of this slot:

    slots:
      sysdash-dbus:
        interface: dbus
        bus: session
        name: io.github.mahmudsiddekyswapnil.SysDash

It is a Gtk.Application, and the bus name is its own application ID (it also
matches the desktop file and AppStream ID). GApplication must own this name for
single-instance behaviour: the app keeps running in the tray, and launching it
again (or "Show" from the tray) must raise the existing window instead of
starting a second copy. Without the slot, AppArmor denies the registration and
the app does not start.

### 2. Auto-connect (please consider)

These read-only interfaces are what the dashboard displays. Without them most
cards only show a "snap connect" hint:

- system-observe: full process list and per-process CPU/RAM
- hardware-observe: CPU temperature, battery details, GPU name
- mount-observe: list of mounted drives and their usage
- network-observe: network interface status and speeds
- network-manager-observe: Wi-Fi name and signal strength

I'm NOT asking for auto-connect of process-control (the "End process" button)
or pipewire (volume / device switching). Those stay manual, and the app
shows users the exact `snap connect` command.

Thank you!
```

---

## Notes (not part of the post)
- The post is written in first person and goes out under your name. Check that it reads right to you before posting.
- I left process-control and pipewire out of the auto-connect request on purpose. Process-control can end any process the user owns, and pipewire can change audio devices. Reviewers usually refuse auto-connect for interfaces like these, and asking anyway could slow down the rest.
- If reviewers refuse the `dbus` slot, the fallback is option B from the chat: drop the slot and make the app non-unique inside the snap.
- Source for the review status: the `snapcraft upload` output on 2026-12-22 ("human review required due to 'deny-connection' constraint (interface attributes)").
- The forum process (store-requests category) is described from general knowledge, not from a doc checked today.
