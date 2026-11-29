# Ultimate Gentoo Installer

Automates a secure, optimized Gentoo installation: LUKS2-encrypted Btrfs with
Snapper snapshots you can boot from GRUB, sensible hardening defaults, and
hardware-aware compile settings.

> **Status: Phase 0 (stabilize).** This branch fixes the bugs that stopped the
> original script from completing and switches to the new boot design. It has
> **not yet been tested end to end in a VM**. Try it in a virtual machine
> before using it on real hardware. A Python rewrite with a guided menu is
> planned next.

## What it sets up

- **Disk:** whole-disk GPT: 1 GiB ESP (`/boot`) + LUKS2 (aes-xts, argon2id).
- **Filesystem:** Btrfs with subvolumes `@`, `@home`, `@snapshots`, `@var_log`,
  `@var_cache`, `@distfiles` (+ optional `@libvirt`), zstd compression, noatime.
- **Boot:** GRUB on the ESP, kernels unencrypted on `/boot`; the dracut
  initramfs asks for the passphrase and unlocks the disk (one prompt).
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
  sudo for `wheel`, zram swap. An opt-in **hardened** tier adds more.
- **Resumable:** progress is stored on the target disk. If something fails, fix
  it and re-run the script on the same disk; choose `resume` to continue.
- **Logged:** `/tmp/ugi-install.log` on the live system, copied to
  `/var/log/ugi/install.log` on the new system.

## Requirements

- Official Gentoo install media (minimal or LiveGUI), booted in **UEFI** mode.
- x86-64 CPU, at least 40 GiB disk, working network.

## Usage

```bash
git clone https://github.com/MetalSJ13/Ultimate-Gentoo-Installer.git
cd Ultimate-Gentoo-Installer
cp ugi.conf.example ugi.conf     # optional: edit timezone, locale, user, ...
lsblk                            # find your target disk
./gentoo-auto.sh /dev/nvme0n1    # as root; THIS WIPES THE WHOLE DISK
```

You will be asked to confirm the wipe, choose a disk passphrase, and set the
root and user passwords. Everything else runs unattended.

After rebooting, keep using `ugi-emerge` instead of `emerge` for updates if you
want a snapshot pair around each update:

```bash
sudo ugi-emerge -uDN @world
```

### Recovering from a bad update

1. Reboot and choose **Gentoo snapshots** in the GRUB menu, then a snapshot
   from before the problem.
2. Once booted, restore it permanently with Snapper, or copy the files you need back.

Snapshots are read-only. A system booted from one is for rescue, not daily use.

## Desktop environments

`post-desktop.sh` is the original desktop installer and **has not been
updated yet**. It will be replaced by desktop profiles (KDE Plasma, Xfce, MATE,
Sway, Hyprland) in a later phase.

## Credits

Several hardening settings were adapted from an external hardening guide;
proper attribution will be added once the source is confirmed.

## Contributing

Bug reports and pull requests are welcome.
