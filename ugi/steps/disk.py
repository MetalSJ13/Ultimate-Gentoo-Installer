"""Partitioning, LUKS2, Btrfs subvolumes and mounting."""

from __future__ import annotations

import re
from pathlib import Path

from ..context import BTRFS_OPTS, MAPPER_NAME, Context
from ..errors import UgiError
from ..log import LOG

SUBVOLUMES = ["@", "@home", "@snapshots", "@var_log", "@var_cache", "@distfiles"]
TOP_MOUNT = Path("/mnt/ugi-btrfs-top")


def _guess_part(disk: str, n: int) -> str:
    """Partition device name, used only for dry runs."""
    return f"{disk}p{n}" if re.search(r"\d$", disk) else f"{disk}{n}"


def discover_partitions(ctx: Context) -> bool:
    """Find the first two partitions of the disk (works for sd, nvme, mmcblk, loop...)."""
    if ctx.dry_run:
        ctx.efi_part, ctx.crypt_part = _guess_part(ctx.disk, 1), _guess_part(ctx.disk, 2)
        return True
    ctx.run.run(["partprobe", ctx.disk], check=False)
    ctx.run.run(["udevadm", "settle"], check=False)
    out = ctx.run.output(["lsblk", "-lnpo", "NAME,TYPE", ctx.disk], check=False)
    parts = [line.split()[0] for line in out.splitlines() if line.split()[1:] == ["part"]]
    if len(parts) < 2:
        return False
    ctx.efi_part, ctx.crypt_part = parts[0], parts[1]
    return True


def has_existing_install(ctx: Context) -> bool:
    if ctx.dry_run:
        return False
    return discover_partitions(ctx) and ctx.run.succeeds(["cryptsetup", "isLuks", ctx.crypt_part])


def confirm_wipe(ctx: Context) -> None:
    if ctx.dry_run or ctx.assume_yes:
        return
    ctx.run.run(["lsblk", "-o", "NAME,SIZE,TYPE,FSTYPE,LABEL,MOUNTPOINTS", ctx.disk], check=False)
    LOG.warning("ALL DATA ON %s WILL BE DESTROYED.", ctx.disk)
    if input(f"Type 'yes' to wipe {ctx.disk} and install Gentoo: ").strip() != "yes":
        raise UgiError("Aborted by user.")


def partition(ctx: Context) -> None:
    ctx.run.comment("Partitioning")
    mounted = ctx.run.output(["lsblk", "-lnpo", "MOUNTPOINTS", ctx.disk], placeholder="", check=False)
    if "/" in mounted:
        raise UgiError(f"A partition on {ctx.disk} is mounted. Unmount it first.")
    esp_end = ctx.cfg.disk.esp_size_mib + 1
    ctx.run.run(["wipefs", "-af", ctx.disk])
    ctx.run.run(["parted", "-s", ctx.disk, "mklabel", "gpt"])
    ctx.run.run(["parted", "-s", ctx.disk, "mkpart", "UGI_ESP", "fat32", "1MiB", f"{esp_end}MiB"])
    ctx.run.run(["parted", "-s", ctx.disk, "set", "1", "esp", "on"])
    ctx.run.run(["parted", "-s", ctx.disk, "mkpart", "UGI_ROOT", f"{esp_end}MiB", "100%"])
    if not discover_partitions(ctx):
        raise UgiError(f"Could not find the new partitions on {ctx.disk}.")
    LOG.info("ESP: %s  LUKS: %s", ctx.efi_part, ctx.crypt_part)
    ctx.run.run(["mkfs.vfat", "-F", "32", "-n", "UGI_ESP", ctx.efi_part])


def setup_luks(ctx: Context) -> None:
    ctx.run.comment("LUKS2 encryption (you will be asked for a passphrase)")
    ctx.run.run(["modprobe", "dm-crypt"], check=False)
    ctx.run.run(
        ["cryptsetup", "luksFormat", "--type", "luks2", "--cipher", "aes-xts-plain64",
         "--key-size", "512", "--hash", "sha512", "--pbkdf", "argon2id", "--iter-time", "2000",
         "--label", "UGI_LUKS", ctx.crypt_part],
        interactive=True,
    )
    open_luks(ctx)
    if ctx.cfg.disk.luks_discard:
        ctx.run.run(["cryptsetup", "refresh", "--allow-discards", "--persistent", MAPPER_NAME], interactive=True)


def open_luks(ctx: Context) -> None:
    if not ctx.dry_run and Path(ctx.mapper).exists():
        LOG.info("LUKS container already open")
        return
    ctx.run.run(["cryptsetup", "open", ctx.crypt_part, MAPPER_NAME], interactive=True)


def setup_btrfs(ctx: Context) -> None:
    ctx.run.comment("Btrfs filesystem and subvolumes")
    ctx.run.run(["mkfs.btrfs", "-f", "-L", "UGI_ROOT", ctx.mapper])
    ctx.run.run(["mkdir", "-p", str(TOP_MOUNT)])
    ctx.run.run(["mount", ctx.mapper, str(TOP_MOUNT)])
    subvols = SUBVOLUMES + (["@libvirt"] if ctx.cfg.disk.libvirt_subvol else [])
    for sv in subvols:
        ctx.run.run(["btrfs", "subvolume", "create", str(TOP_MOUNT / sv)])
    ctx.run.run(["umount", str(TOP_MOUNT)])
    ctx.run.run(["rmdir", str(TOP_MOUNT)])


def _is_mounted(ctx: Context, path: Path) -> bool:
    return ctx.run.succeeds(["mountpoint", "-q", str(path)])


def _mount_subvol(ctx: Context, subvol: str, target: Path) -> None:
    if _is_mounted(ctx, target):
        return
    ctx.run.run(["mkdir", "-p", str(target)])
    ctx.run.run(["mount", "-o", f"subvol={subvol},{BTRFS_OPTS}", ctx.mapper, str(target)])


def _subvol_exists(ctx: Context, name: str) -> bool:
    if ctx.dry_run:
        return name == "@libvirt" and ctx.cfg.disk.libvirt_subvol
    out = ctx.run.output(["btrfs", "subvolume", "list", str(ctx.mnt)], check=False)
    return any(line.split()[-1] == name for line in out.splitlines() if line.strip())


def mount_all(ctx: Context) -> None:
    """Idempotent: runs on every invocation, mounts only what is not mounted yet."""
    ctx.run.comment("Mount filesystems")
    m = ctx.mnt
    _mount_subvol(ctx, "@", m)
    _mount_subvol(ctx, "@home", m / "home")
    _mount_subvol(ctx, "@var_log", m / "var/log")
    _mount_subvol(ctx, "@var_cache", m / "var/cache")
    _mount_subvol(ctx, "@distfiles", m / "var/cache/distfiles")
    if _subvol_exists(ctx, "@libvirt"):
        _mount_subvol(ctx, "@libvirt", m / "var/lib/libvirt/images")
    # @snapshots is mounted by the snapper step once its config exists.
    if not ctx.dry_run and ctx.target("/etc/snapper/configs/root").exists():
        _mount_subvol(ctx, "@snapshots", m / ".snapshots")
    if not _is_mounted(ctx, m / "boot"):
        ctx.run.run(["mkdir", "-p", str(m / "boot")])
        ctx.run.run(["mount", ctx.efi_part, str(m / "boot")])


def prepare_chroot(ctx: Context) -> None:
    ctx.run.comment("Prepare chroot")
    m = ctx.mnt
    ctx.run.run(["cp", "-L", "/etc/resolv.conf", str(m / "etc/resolv.conf")])
    if not _is_mounted(ctx, m / "proc"):
        ctx.run.run(["mount", "--types", "proc", "/proc", str(m / "proc")])
    for d in ("sys", "dev"):
        if not _is_mounted(ctx, m / d):
            ctx.run.run(["mount", "--rbind", f"/{d}", str(m / d)])
            ctx.run.run(["mount", "--make-rslave", str(m / d)])
    if not _is_mounted(ctx, m / "run"):
        ctx.run.run(["mount", "--bind", "/run", str(m / "run")])
        ctx.run.run(["mount", "--make-slave", str(m / "run")])


def cleanup(ctx: Context) -> None:
    ctx.run.comment("Unmount and close")
    ctx.run.run(["sync"])
    if ctx.run.run(["umount", "-R", str(ctx.mnt)], check=False) != 0:
        ctx.run.run(["umount", "-Rl", str(ctx.mnt)], check=False)
    ctx.run.run(["cryptsetup", "close", MAPPER_NAME], check=False)


def uuid(ctx: Context, device: str, name: str) -> str:
    return ctx.run.output(["blkid", "-s", "UUID", "-o", "value", device], placeholder=f"<{name}>")
