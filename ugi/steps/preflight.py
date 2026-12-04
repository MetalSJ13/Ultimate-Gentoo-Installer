"""Checks before anything is touched."""

from __future__ import annotations

import os
import shutil
import stat
import urllib.request
from pathlib import Path

from ..context import Context
from ..errors import UgiError
from ..log import LOG

GENTOO_KEY = "/usr/share/openpgp-keys/gentoo-release.asc"
REQUIRED_TOOLS = [
    "parted", "wipefs", "mkfs.vfat", "mkfs.btrfs", "btrfs", "curl",
    "gpg", "tar", "xz", "partprobe", "udevadm", "blkid", "lsblk", "chroot", "mount",
]
LAYOUT_TOOLS = {
    "encrypted": ["cryptsetup"],
    "encrypted-lvm": ["cryptsetup", "pvcreate", "vgcreate", "lvcreate", "vgchange", "mkswap"],
    "unencrypted": [],
}
MIN_DISK_GIB = 40
MIN_ROOT_GIB = 30   # left for Btrfs after the ESP and (LVM layout) the swap volume


def _fail(problems: list[str], dry_run: bool, msg: str) -> None:
    if dry_run:
        LOG.warning("(dry run, ignored) %s", msg)
    else:
        problems.append(msg)


def run(ctx: Context) -> None:
    problems: list[str] = []
    dry = ctx.dry_run
    disk = ctx.disk

    if os.geteuid() != 0:
        _fail(problems, dry, "Must be run as root.")
    if not ctx.hw.uefi:
        _fail(problems, dry, "System is not booted in UEFI mode. Only UEFI is supported.")
    if ctx.hw.arch != "x86_64":
        _fail(problems, dry, f"Only x86_64 is supported (this is {ctx.hw.arch}).")
    if not disk:
        raise UgiError("No target disk: set [disk] device in the config or pass --disk.")

    if not _is_block_device(disk):
        _fail(problems, dry, f"{disk} is not a block device.")
    else:
        dtype = ctx.run.output(["lsblk", "-dno", "TYPE", disk], placeholder="disk", check=False)
        if dtype != "disk":
            _fail(problems, dry, f"{disk} is not a whole disk (pass e.g. /dev/sda, not /dev/sda1).")
        size = ctx.run.output(["lsblk", "-bdno", "SIZE", disk], placeholder=str(512 * 1024**3), check=False)
        try:
            gib = int(size) // 1024**3
        except ValueError:
            gib = 0
        if gib < MIN_DISK_GIB:
            _fail(problems, dry, f"{disk} is {gib} GiB; at least {MIN_DISK_GIB} GiB is required.")
        elif ctx.lvm and gib - ctx.swap_gib() - 1 < MIN_ROOT_GIB:
            _fail(problems, dry, f"A {ctx.swap_gib()} GiB swap volume leaves less than {MIN_ROOT_GIB} GiB "
                                 f"for the system on {disk} ({gib} GiB). Set a smaller [disk] swap_gib.")
        if _holds_live_medium(ctx, disk):
            _fail(problems, dry, f"{disk} holds the live installation medium.")

    missing = [t for t in REQUIRED_TOOLS + LAYOUT_TOOLS[ctx.layout] if shutil.which(t) is None]
    if missing:
        _fail(problems, dry, f"Missing tools on the live system: {', '.join(missing)}")
    if not Path(GENTOO_KEY).is_file():
        _fail(problems, dry, f"Gentoo release key not found at {GENTOO_KEY}. Use official Gentoo install media.")

    if not dry:
        try:
            urllib.request.urlopen("https://distfiles.gentoo.org/", timeout=15).close()
        except OSError as exc:
            problems.append(f"Cannot reach distfiles.gentoo.org over HTTPS ({exc}). Configure networking first.")

    if problems:
        raise UgiError("Preflight checks failed:\n  - " + "\n  - ".join(problems))

    _sync_clock(ctx)
    LOG.info("Preflight OK: %s on %s", ctx.hw.summary(), disk)


def _is_block_device(path: str) -> bool:
    try:
        return stat.S_ISBLK(os.stat(path).st_mode)
    except OSError:
        return False


def _holds_live_medium(ctx: Context, disk: str) -> bool:
    if ctx.dry_run:
        return False
    for mnt in ("/run/initramfs/live", "/mnt/cdrom"):
        src = ctx.run.output(["findmnt", "-no", "SOURCE", mnt], check=False)
        if not src:
            continue
        parent = ctx.run.output(["lsblk", "-no", "PKNAME", src], check=False).splitlines()
        if parent and f"/dev/{parent[0]}" == disk:
            return True
    return False


def _sync_clock(ctx: Context) -> None:
    """GPG signature checks and TLS fail with a wrong clock."""
    if shutil.which("chronyd"):
        ctx.run.run(["chronyd", "-q", "pool pool.ntp.org iburst"], check=False)
    elif shutil.which("ntpd"):
        ctx.run.run(["ntpd", "-gq"], check=False)
    else:
        LOG.warning("No NTP client found; make sure the clock is correct.")
