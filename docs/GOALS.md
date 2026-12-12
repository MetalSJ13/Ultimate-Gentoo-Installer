# Development goals

The ordered work list. Scope and past decisions live in
[PROJECT_CONTEXT.md](PROJECT_CONTEXT.md). Work happens top to bottom: a goal
starts only after the one before it is merged and tested, unless noted.

Status: ✅ done · 🚧 in progress · ⏭️ next · 💤 deferred · ❌ not planned

## Done

| Goal | PR | Tested in a VM |
|---|---|---|
| Fix the original scripts; GRUB + grub-btrfs boot | #1 | ✅ |
| Python installer (stdlib only) | #2, #4 | ✅ |
| Guided menu writing `ugi.toml` | #5 | ✅ |
| Clean snapshot boots, `ugi-rollback`, timeline snapshots | #6 | ✅ |
| GPL-3.0-or-later license | #7 | — |
| Desktops: KDE Plasma, Xfce, MATE, Sway | #8, #9 | ✅ Xfce |
| CI on every pull request | #10 | — |
| Optional GRUB password | #11 | |
| Init choice: OpenRC or systemd | #12 | |
| Disk layouts: encrypted, encrypted LVM + swap, unencrypted | #14 | ✅ all three |
| Kernel choice: prebuilt, gentoo-kernel, vanilla-kernel, manual | #15 | ✅ gentoo-kernel, manual |

## Next, in order

### 1. 🚧 Hardened level = SELinux (minimal and server installs)

Replaces today's Hardened level (AppArmor + extras).

- Base system: Gentoo's hardened SELinux OpenRC stage3 and its matching
  `hardened/selinux` profile.
- Policy: `targeted`; AppArmor not installed.
- Kernel: works with all four kernel choices (`lsm=` gains `selinux`); the
  manual kernel adds the SELinux options to its required list.
- Builds everything from source (`build.mode = "source"`).
- First boot: permissive, labels every file, takes the "Fresh install"
  snapshot, switches to the chosen mode (enforcing by default), reboots.
- `ugi-selinux`: status and denials in plain language, the usual fixes in
  order (boolean, relabel, per-domain permissive, local rule), and
  `enforce` / `permissive` / `relabel` commands.
- Choosing Hardened in the menu offers to switch to OpenRC, no desktop and
  source builds; declining keeps Baseline.
- Keeps the existing hardened sysctl and kernel options; `gentoo-kernel`
  gets the KSPP config as today.

**Done when:** a Hardened install boots, `sestatus` shows the targeted policy,
SSH works and is confined (`sshd_t`), snapshots and `ugi-rollback` work, and
the denial log is empty after a normal boot.

### 2. ⏭️ Baseline security review

Raise the Baseline level using only measures that cannot break a desktop or
common software. Compile flags stay Gentoo's standard profile defaults.
Candidates, each to be checked for breakage before adoption:

| Candidate | Effect | Risk |
|---|---|---|
| `kernel.kexec_load_disabled = 1` (from Hardened) | stops replacing the running kernel without a reboot | none for desktops |
| `kernel.sysrq = 176` instead of Hardened's `0` | keeps only sync, remount read-only, reboot | low |
| `dev.tty.ldisc_autoload = 0` | blocks a class of TTY exploits | none known |
| `vm.mmap_rnd_bits = 32`, `vm.mmap_rnd_compat_bits = 16` | more address-space randomization | none known |
| Block rare network protocols (dccp, sctp, rds, tipc) from auto-loading | removes old attack surface | breaks only software that uses them |
| Login lockout after repeated failures (`pam_faillock`) | slows password guessing | can lock out a user who mistypes often |

Not for Baseline (they break things): `init_on_free=1` (performance),
disabling unprivileged user namespaces (breaks browser and Flatpak sandboxes),
kernel lockdown mode (blocks hibernation and some drivers).

### 3. ⏭️ Secure Boot (opt-in)

shim + Machine Owner Key preferred; prototype in a VM first, both shim+MOK
and own keys, then decide.

### 4. ⏭️ Hardware extras

VM guest tools when a VM is detected, power-profiles-daemon on laptops,
periodic TRIM (`fstrim`) on SSDs.

### 5. ⏭️ Rust options

Three choices: Rust allowed everywhere (default), no Rust in the kernel, or
no Rust at all. Under "no Rust at all", systemd uses zram-init instead of
zram-generator.

## Open decisions

| Question | Proposed | Status |
|---|---|---|
| SELinux starting mode | enforcing after the first-boot relabel (as Fedora does); `selinux_mode = "permissive"` for those who want to watch the denial log first | ✅ decided 2026-12-11 |
| Hardened and binary packages | Hardened builds everything from source: the binhost's packages aren't built with the hardened toolchain | ✅ decided 2026-12-11 |
| SELinux with systemd | OpenRC only for now (Gentoo's SELinux stage3 is OpenRC-only); the menu offers Hardened only with OpenRC | ✅ decided 2026-12-11 |

## Deferred

- 💤 **Desktops on Hardened (SELinux).** Needs per-desktop testing; revisit
  once the Hardened level is stable. Start with KDE and Xfce, display manager
  domain permissive.
- 💤 **SELinux with systemd.** Needs converting a non-SELinux stage3; after
  the OpenRC version is stable.
- 💤 **Hibernation on real hardware.** The LVM layout saves and restores the
  session, but a UEFI VM restarts right after resuming. Needs a bare-metal test.
- 💤 **Hyprland.** Only when it is back in `::gentoo`.
- 💤 **aarch64 (64-bit ARM), UEFI machines only.** Servers, cloud VMs and
  SystemReady laptops; same disk, boot, init and security design. Changes:
  hardware detection (no microcode, CPU flags, ARM GPU drivers), no
  x86-64-v3 binary option, `arm64` profiles and stage3s, GRUB target, manual
  kernel config. Test in QEMU with UEFI firmware (slow but enough to prove
  boot, unlock and rollback). Start after the x86-64 goals above.
  *Preparation, no extra work:* when x86-specific code is touched anyway
  (Secure Boot, hardware extras), keep it in one per-architecture table.

## Not planned

See the "Out of scope" column in [PROJECT_CONTEXT.md](PROJECT_CONTEXT.md#fixed-scope).
