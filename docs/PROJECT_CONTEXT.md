# Project context

This file describes what the Ultimate Gentoo Installer is, what it is not,
and the decisions already made. Read it before proposing a feature. If a
change doesn't fit here, it is out of scope until this file is updated first,
on purpose, in its own pull request.

The work itself, in order, is tracked in [GOALS.md](GOALS.md).

## What it is

A guided installer for Gentoo Linux, aiming to be as easy as `archinstall`
while producing a system that is secure and fast by default. It writes every
choice to a config file (`ugi.toml`), can show the full plan as a dry run, and
can resume an interrupted install.

**Who it's for:** people who want a working, well-configured Gentoo system
without hand-assembling it from the Handbook, and Gentoo users who want a
repeatable install. Users are expected to be comfortable with a terminal, not
to be Gentoo experts.

## Principles

1. **Sane, rational defaults.** Every default must be defensible to a careful
   Gentoo user. Prefer Gentoo's own mechanisms (profiles, USE flags,
   distribution kernels, installkernel) over custom ones.
2. **Secure by default, without breaking things.** The default (Baseline)
   level must never break a desktop or common software. Stronger measures that
   can break software belong to the Hardened level.
3. **Fewer choices, done well.** Each option must be tested. Adding a choice
   means adding it to the menu, the config, the dry run, the tests and the
   README, and testing it in a VM.
4. **Safe to run.** Nothing touches the disk before the summary is confirmed.
   Every step is logged; a failed install can be resumed or cleanly wiped.
5. **Transparent.** `--dry-run` writes every command that would run. No hidden
   steps.
6. **Recoverable.** Btrfs snapshots before every update, a snapshot boot menu,
   and `ugi-rollback`.
7. **Maintainable.** Python standard library only, no third-party packages.
   CI runs every test on every pull request.

## Fixed scope

| Area | In scope | Out of scope |
|---|---|---|
| Hardware | x86-64, UEFI. Later (deferred): aarch64 UEFI machines | legacy BIOS boot; Raspberry Pi and other U-Boot/device-tree boards; Apple Silicon; 32-bit ARM; other architectures |
| Disk | whole disk, GPT: ESP + one of three layouts (encrypted, encrypted LVM + swap, unencrypted) | dual-boot, custom partitioning, multiple disks, RAID |
| Filesystem | Btrfs with subvolumes and Snapper | ext4, XFS, ZFS, bcachefs |
| Encryption | LUKS2 (argon2id), unlocked by the dracut initramfs | GRUB-side decryption, TPM unlock (for now) |
| Boot | GRUB + grub-btrfs snapshot menu; optional GRUB password | systemd-boot, unified kernel images (UKI), rEFInd |
| Init | OpenRC (default), systemd | runit, s6, dinit |
| Compiler | GCC (Gentoo default) | Clang/LLVM system toolchain |
| Packages | hybrid (official binary packages + local builds) or all source | custom binhosts |
| Kernel | gentoo-kernel-bin (default), gentoo-kernel, vanilla-kernel, manual gentoo-sources | other kernel sources (zen, xanmod, …) |
| Desktops | KDE Plasma, Xfce, MATE, Sway (Baseline security only) | GNOME; Hyprland until it is back in `::gentoo` |
| Security | Baseline (AppArmor) and Hardened (SELinux, minimal/server installs) | desktops on Hardened (for now) |
| C library | glibc | musl |

## Security model

Two levels, chosen in the menu:

- **Baseline (default):** for everyone, including desktops. AppArmor, a
  firewall (ufw, incoming denied), kernel and network sysctl hardening, safe
  kernel command-line hardening, LUKS2 encryption. Compile-time hardening
  comes from Gentoo's standard 23.0 profile (stack protector, PIE, fortify
  level 2, among others). Nothing at this level may break
  a desktop or common software.
- **Hardened:** for minimal and server installs, no desktop. SELinux (targeted
  policy) in place of AppArmor, Gentoo's hardened SELinux profile (fortify
  level 3, C++ library assertions), stricter sysctl and kernel options. With a
  source-built distribution kernel, the KSPP-recommended kernel config.

**SELinux policy approach:** the *targeted* policy. Network-facing services
with a policy (SSH, cron, NetworkManager, …) are confined. Programs the user
starts, and services without a policy, run unconfined, so user-installed
software needs no policy work and cannot weaken what is confined. Where a
confined program causes trouble, the fix order is: an SELinux boolean, a
relabel, making that one domain permissive, and only then a small local rule.
The whole system is never made permissive to fix one program.

## Decision log

Decisions already made, with the reason. Revisit one only on purpose, with a
note here.

| Decision | Why |
|---|---|
| Python, standard library only | Readable, testable, no dependencies on the live USB |
| GPL-3.0-or-later | The repository is public; derivatives must stay open |
| GRUB + dracut, not GRUB decryption | GRUB cannot unlock LUKS2 with argon2id; dracut can |
| GRUB + grub-btrfs, no UKI for v1 | The snapshot boot menu is a core feature; UKIs complicate it |
| Btrfs only, whole disk only, no dual-boot | Snapshots and rollback depend on it; keeps the installer simple and safe |
| Secure Boot opt-in only | Not required for this project's threat model; painful on Linux. shim + MOK preferred |
| GRUB password optional, unrestricted normal boot | Protects the editor and snapshot entries without a second prompt at every boot |
| GCC, not Clang | Gentoo's default and best tested |
| Hybrid binhost by default | Much faster installs; local builds still tuned with `-march=native` |
| OpenRC default, systemd optional; no runit/s6 | Gentoo's default plus the most requested alternative |
| GNOME dropped; Hyprland deferred | Narrows testing to four desktops; GNOME leans heavily on systemd. Hyprland left `::gentoo` in March 2026 |
| Three disk layouts | Encrypted for most; LVM + swap for hibernation; unencrypted for VMs and test machines |
| Four kernel choices; unchosen distribution kernels masked | Covers prebuilt, source, upstream and manual; masking stops a second kernel being pulled in |
| Hardened = SELinux targeted, minimal/server only | Testing every desktop under SELinux isn't feasible at this stage |
| Hardened (SELinux) on OpenRC only, for now | Gentoo's SELinux stage3 exists only for OpenRC; systemd would mean converting a non-SELinux base |
| Baseline keeps AppArmor | Works with desktops out of the box |
| aarch64 deferred, UEFI machines only | Gentoo's binary packages and desktop stage3s cover arm64, but non-UEFI boards each boot differently; x86-64 work comes first |

## How to propose a change

1. Check the table above and [GOALS.md](GOALS.md). If the change is not listed,
   it needs a short case for why it fits the principles.
2. Update this file (scope or decision log) and GOALS.md in the same pull
   request as the decision, or before the work starts.
3. A change that adds a user choice must come with tests, dry-run coverage,
   README text and a VM test.

## Code map

| Path | What it does |
|---|---|
| `ugi.sh` | Launcher; runs `python3 -m ugi` from the checkout |
| `ugi/cli.py` | Commands: menu, install, validate, detect, steps, profile |
| `ugi/wizard.py`, `ugi/ui.py` | Guided menu (curses with a plain fallback) |
| `ugi/config.py` | `ugi.toml` schema, defaults, validation, example |
| `ugi/installer.py` | The ordered list of install steps; resume and wipe |
| `ugi/steps/` | The steps: preflight, disk, stage3, portage, system, boot, desktop, grub_password |
| `ugi/initsys.py`, `ugi/kernels.py`, `ugi/desktops.py` | Per-choice tables: init systems, kernels, desktops |
| `ugi/render.py` | Generates config files (make.conf, fstab, GRUB defaults, …) |
| `ugi/runner.py` | Runs commands, chroot handling, dry-run transcript |
| `ugi/data/` | Static files installed on the target (sysctl, ugi-rollback, dracut module, …) |
| `tests/` | Unit and dry-run tests; shell tests for the rollback and snapshot tools |
