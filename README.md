# Ultimate Gentoo Installer

Automates a secure, optimized Gentoo installation: LUKS2-encrypted Btrfs
(optionally with LVM and swap for hibernation) with Snapper snapshots you can boot from GRUB, sensible hardening defaults, and
hardware-aware compile settings.

> **Status:** the Python installer (`ugi/`, standard library only) has completed
> a full install in a VM, booting to a working system. It replaces the earlier
> Bash scripts. Testing on real hardware is still limited, so keep backups and
> try it in a virtual machine first.

## Quick start

Requires official Gentoo install media booted in UEFI mode. Python 3.11+ is
already on the media because Portage needs it.

```bash
git clone https://github.com/MetalSJ13/Ultimate-Gentoo-Installer.git
cd Ultimate-Gentoo-Installer
./ugi.sh                              # guided menu (run as root)
```

The guided menu asks for the target disk and disk layout, init system (OpenRC or systemd),
hostname, timezone, language, keyboard, user name, desktop, build mode, kernel,
security level and an optional GRUB password, then shows a summary.
From there you can **install**, do a **dry run** (writes every command to
`plan.sh` without changing anything), or **save** the answers to `ugi.toml`
and install later. Nothing touches a disk until you choose *Install now*,
confirm it, and type `yes` at the installer's own prompt. Passwords are never
stored in the config; the installer asks for them at the end.

Arrow keys move, Enter chooses, and Esc keeps the value shown. Use
`./ugi.sh menu --plain` for numbered prompts instead of the full-screen menu
(this also happens automatically if the terminal can't show it).

Prefer a config file? Write it by hand and skip the menu:

```bash
cp ugi.toml.example ugi.toml          # edit hostname, timezone, user, disk...
./ugi.sh validate -c ugi.toml         # check the config
./ugi.sh install -c ugi.toml --dry-run --script plan.sh   # review every command
./ugi.sh install -c ugi.toml          # real install (WIPES the disk)
```

| Command | What it does |
|---|---|
| `menu [-c FILE] [--plain]` | Guided menu (also what `./ugi.sh` with no arguments runs). Edits `FILE` if it exists (default `ugi.toml`). |
| `install -c FILE [--disk DEV]` | Install. Re-run on the same disk and choose `resume` after a failure. |
| `install --dry-run [--script F]` | Change nothing; write a shell script of every command and file the install would run or write. |
| `install --yes` | Don't ask before wiping (unattended installs). Passphrase and passwords are still asked. |
| `validate -c FILE` | Check a config file. |
| `detect [-c FILE]` | Show detected hardware and the make.conf that would be written. |
| `steps` | List the install steps. |
| `profile list` / `profile apply NAME` | List desktops, or add one to an installed system (see [Desktop environments](#desktop-environments)). |
| `config-example` | Print an example config. |

Developers: `python3 -m unittest discover -s tests -t .` runs the test suite
(no root or real disk needed; the mount-based shell tests run when you are root).
GitHub runs all tests and ShellCheck on every pull request.

## What it sets up

- **Init system:** OpenRC (Gentoo's default) or systemd, chosen in the menu.
  Each gets the matching stage3 and Portage profile, and its own native tools:

  | | OpenRC | systemd |
  |---|---|---|
  | Clock sync | chrony | systemd-timesyncd |
  | zram swap | zram-init | zram-generator |
  | Scheduled snapshots | cron (cronie) | Snapper's systemd timers |
  | Seat/session management | elogind | systemd-logind |
  | Services enabled with | `rc-update` | `systemctl enable` |
- **Disk:** whole-disk GPT with a 1 GiB ESP (`/boot`), then one of three layouts:

  | Layout | Partition 2 holds | Passphrase at boot | Hibernation |
  |---|---|---|---|
  | `encrypted` (default) | LUKS2 → Btrfs | yes | no |
  | `encrypted-lvm` | LUKS2 → LVM: swap volume + Btrfs root volume | yes | yes |
  | `unencrypted` | Btrfs | no | no |

  LUKS2 uses aes-xts with argon2id. The LVM swap volume defaults to the size
  of RAM (enough to hibernate) and has a lower priority than zram, so it is
  only used once zram is full or when hibernating.

  > **Hibernation status: not yet confirmed.** In testing so far (a UEFI
  > virtual machine), the session is saved and restored, but the VM restarts
  > a moment after resuming. VMs are known to be unreliable for hibernation;
  > it still needs testing on real hardware. Everything else about the LVM
  > layout (booting, volumes, swap) works.
- **Filesystem:** Btrfs with subvolumes `@`, `@home`, `@snapshots`, `@var_log`,
  `@var_cache`, `@distfiles` (+ optional `@libvirt`), zstd compression, noatime.
- **Kernel**, chosen in the menu:

  | Kernel | What it is |
  |---|---|
  | `gentoo-kernel-bin` (default) | Prebuilt Gentoo kernel; no compiling, updates like any package |
  | `gentoo-kernel` | The same kernel built from source; with the Hardened security level it uses the [KSPP](https://kspp.github.io/)-recommended hardening options |
  | `vanilla-kernel` | Unpatched upstream kernel built from source (Gentoo testing branch) |
  | `gentoo-sources` | Manual: the installer starts from the live system's kernel config, turns on what encryption, Btrfs, snapshots and the security settings need, opens `menuconfig`, and builds it. Updating it afterwards is up to you. |

  The other distribution kernels are masked, so nothing can pull in a second kernel.
- **Boot:** GRUB on the ESP, kernels unencrypted on `/boot`; the dracut
  initramfs asks for the passphrase, unlocks the disk (one prompt) and, on the
  LVM layout, activates the volumes and resumes from hibernation.
  **grub-btrfs** adds a "Gentoo snapshots" submenu so you can boot an earlier
  snapshot if an update breaks the system.
- **Snapshots:** Snapper timeline snapshots plus `ugi-emerge`, a wrapper that
  takes one pre/post snapshot pair around each emerge run.
- **Compiling:** GCC with `-O2 -pipe -march=native`; MAKEOPTS sized from CPU
  threads *and* RAM (~2 GiB per job); hybrid mode uses Gentoo's official
  binary packages (x86-64-v3 when the CPU supports it) and compiles the rest.
- **Hardware:** detects GPUs by PCI class/vendor (Intel, AMD, NVIDIA, virtio,
  QXL, VMware, hybrid laptops) and CPU microcode.
- **Security (baseline):** AppArmor, `lsm=landlock,lockdown,yama,integrity,apparmor,bpf`,
  sysctl hardening, ufw (deny incoming), iwd with MAC randomization,
  sudo for `wheel`, zram swap.
- **Security (hardened, opt-in):** for minimal and server installs, with
  OpenRC, no desktop, and everything compiled from source (expect several
  hours). Uses Gentoo's hardened SELinux base system and profile (fortify
  level 3, C++ library assertions), **SELinux with the targeted policy**
  instead of AppArmor (network services such as SSH are confined; programs
  you start run unconfined), plus `init_on_free=1`, reboot on kernel oops,
  no kexec and no SysRq. The first boot labels every file, takes the "Fresh
  install" snapshot and reboots into enforcing mode (or permissive, if chosen).
  `ugi-selinux` shows the status and any denials with the usual fixes;
  `ugi-selinux enforce|permissive|relabel` changes the mode or relabels.
  Optionally, a **GRUB password** protects editing boot entries and the GRUB
  console. Normal boots still only ask for the disk passphrase; booting a
  snapshot from the GRUB menu asks for the GRUB password.
- **Resumable:** progress is stored on the target disk. If something fails, fix
  it and run the same `install` command again; choose `resume` to continue.
- **Logged:** `/tmp/ugi-install.log` on the live system, copied to
  `/var/log/ugi/install.log` on the new system.

## Requirements

- Official Gentoo install media (minimal or LiveGUI), booted in **UEFI** mode.
- x86-64 CPU, at least 40 GiB disk, working network.

## After installing

The install asks you to confirm the wipe, choose a disk passphrase, and set the
root and user passwords. Everything else runs unattended.

Use `ugi-emerge` instead of `emerge` for updates if you want a snapshot pair
around each update:

```bash
sudo ugi-emerge -uDN @world
```

### Snapshots

Snapper takes snapshots automatically: hourly (keeping 5 hourly, 7 daily,
4 weekly and 3 monthly), plus a before/after pair around every `ugi-emerge`
run. List them with `sudo ugi-rollback --list`.

### Recovering from a bad update

1. **Boot a snapshot.** Reboot, choose **Gentoo snapshots** in the GRUB menu,
   and pick a snapshot from before the problem. It boots like a normal system,
   with a temporary layer in RAM on top of the read-only snapshot. A notice at
   login reminds you that changes made now are lost at reboot.
2. **Keep it.** If that snapshot works, make it your system again:

   ```bash
   sudo ugi-rollback        # lists snapshots and asks which one
   sudo ugi-rollback 42     # or name it directly
   ```

   Then reboot. Nothing is deleted: the broken system is kept as a
   `@rollback-backup-<date>` subvolume, and the tool prints the command to
   remove it once you're sure.

`/boot` is not part of the snapshots. If the snapshot is older than your
current kernel, `ugi-rollback` tells you which kernel to pick under
**Advanced options** in GRUB, and refuses to continue (without `--force`)
when no installed kernel matches the snapshot at all.

## Desktop environments

Pick one in the guided menu, or add one to an installed system later:

```bash
./ugi.sh profile list
sudo ./ugi.sh profile apply kde                    # or xfce, mate, sway
sudo ./ugi.sh profile apply sway --printing --flatpak
./ugi.sh profile apply xfce --dry-run              # just show the commands
```

| Desktop | Login screen | Notes |
|---|---|---|
| KDE Plasma | SDDM | Uses Gentoo's `desktop/plasma` profile; Konsole, Dolphin, Kate, Ark, Gwenview, Okular, Spectacle |
| Xfce | LightDM | Xfce terminal, panel plugins for sound and the Whisker menu |
| MATE | LightDM | Full MATE desktop |
| Sway | LightDM | foot terminal, mako notifications, swaylock/swayidle, screenshots (grim + slurp) |

Every desktop gets PipeWire sound (started automatically at login), the
NetworkManager applet, desktop portals, Noto and DejaVu fonts, and your keyboard
layout. Optional extras: Firefox (Mozilla's prebuilt build, on by default),
Bluetooth (on by default), printing with CUPS, and Flatpak with Flathub.

Hyprland is not offered: it was removed from Gentoo's main repository in
March 2026 and is now only in an unofficial overlay.

## Roadmap

The ordered goal list is in [docs/GOALS.md](docs/GOALS.md); scope, principles
and past decisions are in [docs/PROJECT_CONTEXT.md](docs/PROJECT_CONTEXT.md).
Next up: finishing and testing the SELinux-based Hardened level, a
review of the Baseline security defaults, opt-in Secure Boot, hardware extras,
and Rust options.

## License

Copyright (C) 2026 MetalSJ13 and contributors.

This program is free software: you can redistribute it and/or modify it under
the terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later
version. It is distributed WITHOUT ANY WARRANTY; see [LICENSE](LICENSE) for
the full text.

## Contributing

Bug reports and pull requests are welcome.
