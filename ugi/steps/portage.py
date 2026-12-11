"""Portage configuration, @world update and base packages."""

from __future__ import annotations

from .. import kernels, render
from ..context import Context
from ..log import LOG

PROFILE = "default/linux/amd64/23.0/desktop"   # + "/systemd" for systemd
SELINUX_PROFILE = "default/linux/amd64/23.0/hardened/selinux"
SELINUX_TYPE = "targeted"
# For the targeted policy, until the first boot has labelled every file
SELINUX_CONFIG = f"""\
# Written by Ultimate Gentoo Installer. Starts permissive; the first boot labels
# every file, then switches to the mode chosen in the installer (ugi-selinux shows status).
SELINUX=permissive
SELINUXTYPE={SELINUX_TYPE}
"""


def base_profile(ctx: Context) -> str:
    if ctx.selinux:
        return SELINUX_PROFILE
    return PROFILE + ctx.init.profile_suffix


APPARMOR_PACKAGES = ["sys-apps/apparmor", "sys-apps/apparmor-utils"]
SELINUX_PACKAGES = [
    "sys-apps/policycoreutils",    # restorecon, semodule, sestatus, setsebool, rlpkg
    "sys-apps/selinux-python",     # semanage, audit2why, audit2allow
    "sys-process/audit",           # auditd: the denial log ugi-selinux reads
]

BASE_PACKAGES = [
    "app-admin/sudo",
    "app-backup/snapper",
    "app-eselect/eselect-repository",
    "app-portage/gentoolkit",
    "app-shells/bash-completion",
    "dev-vcs/git",
    "net-firewall/ufw",
    "net-misc/networkmanager",
    "net-wireless/iwd",
    "sys-apps/pciutils",
    "sys-boot/efibootmgr",
    "sys-boot/grub",
    "sys-fs/btrfs-progs",
    "sys-fs/cryptsetup",
    "sys-fs/dosfstools",
    "sys-fs/inotify-tools",
    "sys-kernel/dracut",
    "sys-kernel/installkernel",
    "sys-kernel/linux-firmware",
]
OPTIONAL_PACKAGES = ["sec-policy/apparmor-profiles"]


def make_conf(ctx: Context) -> None:
    """Host side: write make.conf (and the binhost config) into the extracted stage3."""
    ctx.run.comment("make.conf")
    jobs, _ = render.compute_jobs(ctx.hw.threads, ctx.hw.ram_mib)
    LOG.info("VIDEO_CARDS: %s", " ".join(ctx.hw.video_cards) or "<none>")
    LOG.info("MAKEOPTS: -j%d -l%d", jobs, ctx.hw.threads)
    ctx.run.write_file(ctx.target("/etc/portage/make.conf"), render.make_conf(ctx.cfg, ctx.hw))
    if ctx.cfg.build.mode == "hybrid":
        LOG.info("Binary packages: official Gentoo binhost (%s)", ctx.hw.binhost_level)
        ctx.run.write_file(
            ctx.target("/etc/portage/binrepos.conf/gentoobinhost.conf"),
            render.binrepos_conf(ctx.hw.binhost_level),
        )


def sync(ctx: Context) -> None:
    ctx.run.run(["emerge-webrsync"], chroot=True)


def configure(ctx: Context) -> None:
    run, t = ctx.run, ctx.target
    run.run(["eselect", "profile", "set", base_profile(ctx)], chroot=True)

    run.write_file(t("/etc/portage/package.use/installkernel"), "sys-kernel/installkernel dracut grub\n")
    run.write_file(t("/etc/portage/package.use/networkmanager"), "net-misc/networkmanager iwd -wpa_supplicant\n")
    kernel_config(ctx)
    if ctx.selinux:
        # Before the @world update: building policy for a store that isn't the
        # configured one fails (the stage3's default is "strict").
        run.write_file(t("/etc/selinux/config"), SELINUX_CONFIG)
    if ctx.lvm:
        # The stage3 already has lvm2 built with USE=-lvm (device-mapper only, Gentoo's
        # default since 2023). Set the flag before the @world update so --newuse rebuilds it.
        run.write_file(t("/etc/portage/package.use/lvm2"), LVM2_USE)
    if "nvidia" in ctx.hw.video_cards:
        run.write_file(t("/etc/portage/package.license/nvidia"), "x11-drivers/nvidia-drivers NVIDIA-r2 NVIDIA-2023\n")
    if ctx.hw.cpu_vendor == "intel":
        run.write_file(t("/etc/portage/package.license/intel-microcode"), "sys-firmware/intel-microcode intel-ucode\n")

    run.write_file(t("/etc/portage/env/notmpfs.conf"), 'PORTAGE_TMPDIR="/var/tmp/notmpfs"\n')
    run.write_file(t("/etc/portage/package.env/notmpfs"), render.data_file("notmpfs.package.env"))
    run.run(["mkdir", "-p", str(t("/var/tmp/notmpfs"))])

    if ctx.cfg.build.mode == "hybrid":
        run.run(["getuto"], chroot=True)

    run.run(["emerge", "--oneshot", "--quiet-build", "app-portage/cpuid2cpuflags"], chroot=True)
    flags = run.output(["cpuid2cpuflags"], chroot=True, placeholder="CPU_FLAGS_X86: <DETECTED>")
    run.write_file(t("/etc/portage/package.use/00cpu-flags"), f"*/* {flags}\n")


def locale(ctx: Context) -> None:
    run, t, s = ctx.run, ctx.target, ctx.cfg.system
    run.run(["ln", "-sf", f"/usr/share/zoneinfo/{s.timezone}", "/etc/localtime"], chroot=True)
    run.write_file(t("/etc/timezone"), s.timezone + "\n")

    charset = s.locale.split(".", 1)[1]
    run.ensure_line(t("/etc/locale.gen"), f"{s.locale} {charset}")
    run.ensure_line(t("/etc/locale.gen"), "C.UTF-8 UTF-8")
    run.run(["locale-gen"], chroot=True)

    listing = run.output(["eselect", "locale", "list"], chroot=True, placeholder="")
    wanted = s.locale.split(".")[0].lower() + ".utf"
    name = next(
        (line.split()[1] for line in listing.splitlines()
         if len(line.split()) > 1 and line.split()[1].lower().startswith(wanted)),
        None,
    )
    if name:
        run.run(["eselect", "locale", "set", name], chroot=True)
    elif ctx.dry_run:
        run.run(["eselect", "locale", "set", f"<{s.locale}>"], chroot=True)
    else:
        LOG.warning("Locale %s not found in 'eselect locale list'; leaving the default.", s.locale)
    run.run(["env-update"], chroot=True)


def world(ctx: Context) -> None:
    LOG.info("Updating @world with the new profile and USE flags (this can take a while)")
    ctx.run.run(["emerge", "--update", "--deep", "--newuse", "@world"], chroot=True)


LVM2_USE = "sys-fs/lvm2 lvm\n"


def kernel_config(ctx: Context) -> None:
    """Portage settings for the chosen kernel, written before anything can pull one in."""
    k = kernels.get(ctx.cfg.build.kernel)
    run, t = ctx.run, ctx.target
    # Mask the other distribution kernels so a dependency on virtual/dist-kernel can
    # only ever resolve to the chosen one (or to none, for a manual kernel).
    others = [p for p in kernels.DIST_PACKAGES if p != k.package]
    run.write_file(t("/etc/portage/package.mask/ugi-kernel"),
                   "# Kernel chosen in the installer: " + k.name + "\n" + "\n".join(others) + "\n")
    if k.keyword:
        run.write_file(t("/etc/portage/package.accept_keywords/ugi-kernel"), f"{k.package} {k.keyword}\n")
    use = []
    if k.hardened_flag and ctx.cfg.security.hardening == "hardened":
        use.append("hardened")          # Kernel Self Protection Project recommended options
    if not k.dist:
        use.append("symlink")           # point /usr/src/linux at the installed sources
    if use:
        run.write_file(t("/etc/portage/package.use/ugi-kernel"), f"{k.package} {' '.join(use)}\n")


def ensure_lvm_tools(ctx: Context) -> None:
    """Make sure lvm2 is built with USE=lvm before dracut needs the lvm command.

    `emerge --noreplace` never rebuilds an installed package, so the flag alone is not
    enough. --changed-use rebuilds only if the flags differ, so this is cheap to repeat
    (and lets installs that started with an older installer version resume)."""
    if not ctx.lvm:
        return
    ctx.run.write_file(ctx.target("/etc/portage/package.use/lvm2"), LVM2_USE)
    ctx.run.run(["emerge", "--oneshot", "--changed-use", "sys-fs/lvm2"], chroot=True)


def base_packages(ctx: Context) -> None:
    extra = list(ctx.init.extra_packages) + (SELINUX_PACKAGES if ctx.selinux else APPARMOR_PACKAGES)
    if ctx.lvm:
        extra.append("sys-fs/lvm2")   # recorded in @world so it is never removed
    ctx.run.run(["emerge", "--noreplace", *BASE_PACKAGES, *extra], chroot=True)
    for pkg in ([] if ctx.selinux else OPTIONAL_PACKAGES):
        if ctx.run.run(["emerge", "--noreplace", pkg], chroot=True, check=False) != 0:
            LOG.warning("Could not install optional package %s; continuing.", pkg)


def grub_btrfs(ctx: Context) -> None:
    """grub-btrfs lives in the GURU overlay; enable GURU but allow only this package from it."""
    run, t = ctx.run, ctx.target
    run.run(["eselect", "repository", "enable", "guru"], chroot=True)
    run.run(["emaint", "sync", "--repo", "guru"], chroot=True)
    run.write_file(t("/etc/portage/package.mask/guru"), "*/*::guru\n")
    run.write_file(t("/etc/portage/package.unmask/grub-btrfs"), "app-backup/grub-btrfs::guru\n")
    run.write_file(t("/etc/portage/package.accept_keywords/grub-btrfs"), "app-backup/grub-btrfs ~amd64\n")
    run.run(["emerge", "--noreplace", "app-backup/grub-btrfs"], chroot=True)
