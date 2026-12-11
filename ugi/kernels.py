"""Kernel choices.

Three distribution kernels, installed and updated by Portage like any package
(installkernel[dracut,grub] builds the initramfs and refreshes grub.cfg), and
one manual option for people who want to configure their own kernel.
"""

from __future__ import annotations

from dataclasses import dataclass

# SPDX-License-Identifier: GPL-3.0-or-later


@dataclass(frozen=True)
class Kernel:
    name: str
    package: str
    title: str
    help: str
    dist: bool = True                # a distribution kernel (USE=dist-kernel world)
    builds: bool = False             # compiled during the install (takes a while)
    keyword: str | None = None       # needs this keyword accepted
    hardened_flag: bool = False      # has USE=hardened (KSPP-recommended config)


GENTOO_KERNEL_BIN = Kernel(
    "gentoo-kernel-bin", "sys-kernel/gentoo-kernel-bin", "Gentoo kernel, prebuilt (recommended)",
    "Ready to use, no compiling; updates like any package",
)
GENTOO_KERNEL = Kernel(
    "gentoo-kernel", "sys-kernel/gentoo-kernel", "Gentoo kernel, built from source",
    "Same kernel, compiled for this CPU; with Hardened security it uses the KSPP hardening options",
    builds=True, hardened_flag=True,
)
VANILLA_KERNEL = Kernel(
    "vanilla-kernel", "sys-kernel/vanilla-kernel", "Vanilla kernel, built from source",
    "Unpatched upstream kernel (Gentoo testing branch only)",
    builds=True, keyword="~amd64", hardened_flag=True,
)
GENTOO_SOURCES = Kernel(
    "gentoo-sources", "sys-kernel/gentoo-sources", "Manual: gentoo-sources",
    "Configure the kernel yourself (menuconfig); you build and update it from then on",
    dist=False, builds=True,
)

KERNELS = {k.name: k for k in (GENTOO_KERNEL_BIN, GENTOO_KERNEL, VANILLA_KERNEL, GENTOO_SOURCES)}
NAMES = tuple(KERNELS)
DIST_PACKAGES = [k.package for k in KERNELS.values() if k.dist]

# gentoo-sources ships source only; these build it (pahole: BTF, if the config enables it)
BUILD_TOOLS = [
    "app-alternatives/bc", "app-alternatives/lex", "app-alternatives/yacc", "app-alternatives/cpio",
    "dev-libs/elfutils", "dev-libs/openssl", "dev-util/pahole",
]

# Options a manual kernel must have for this installer's system to boot and work.
# Turned on after the starting config is chosen; everything else is up to the user.
REQUIRED_OPTIONS = [
    # disk stack: LUKS2, LVM, Btrfs, the ESP
    "BLK_DEV_DM", "DM_CRYPT", "CRYPTO_XTS", "CRYPTO_AES", "CRYPTO_SHA512", "CRYPTO_USER_API_SKCIPHER",
    "BTRFS_FS", "BTRFS_FS_POSIX_ACL", "VFAT_FS", "NLS_CODEPAGE_437", "NLS_ISO8859_1",
    "EFI", "EFI_STUB", "EFI_PARTITION", "EFIVAR_FS",
    # snapshot boot overlay, zram swap, hibernation (LVM layout)
    "OVERLAY_FS", "ZRAM", "ZSMALLOC", "CRYPTO_ZSTD", "SWAP", "HIBERNATION",
    # userspace basics (OpenRC and systemd)
    "DEVTMPFS", "DEVTMPFS_MOUNT", "TMPFS", "TMPFS_POSIX_ACL", "AUTOFS_FS", "FHANDLE",
    "CGROUPS", "CGROUP_BPF", "BPF_SYSCALL", "INOTIFY_USER", "SIGNALFD", "TIMERFD", "EPOLL",
    # security modules used on the kernel command line
    "SECURITY", "SECURITYFS", "SECURITY_APPARMOR", "SECURITY_LANDLOCK", "SECURITY_YAMA",
    "SECURITY_LOCKDOWN_LSM", "BPF_LSM",
    # SELinux (Hardened level): the module, its network hooks, audit, labels on tmpfs
    "SECURITY_SELINUX", "SECURITY_NETWORK", "AUDIT", "TMPFS_XATTR",
    # firewall (ufw on nftables/iptables) and early microcode
    "NETFILTER", "NF_TABLES", "MICROCODE",
]


def get(name: str) -> Kernel:
    return KERNELS[name]
