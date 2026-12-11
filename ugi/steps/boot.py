"""fstab, initramfs, kernel, GPU drivers, snapper and GRUB with the snapshot menu.

Boot design: GRUB and kernels live on the unencrypted ESP mounted at /boot.
GRUB never touches the encrypted disk; the dracut initramfs asks for the
passphrase, unlocks LUKS2 (argon2id) and, on the LVM layout, activates the
volumes. grub-btrfs adds a snapshot submenu.
"""

from __future__ import annotations

from .. import kernels, render
from ..context import BTRFS_OPTS, VG_NAME, Context
from ..log import LOG
from . import disk, portage


def fstab(ctx: Context) -> None:
    run, t = ctx.run, ctx.target
    root_uuid = disk.uuid(ctx, ctx.root_dev, "ROOT_UUID")
    efi_uuid = disk.uuid(ctx, ctx.efi_part, "EFI_UUID")
    uid = run.output(["id", "-u", "portage"], chroot=True, placeholder="250")
    gid = run.output(["id", "-g", "portage"], chroot=True, placeholder="250")
    libvirt = ctx.cfg.disk.libvirt_subvol

    swap = ctx.swap_dev if ctx.lvm else None
    run.write_file(t("/etc/fstab"), render.fstab(root_uuid, efi_uuid, BTRFS_OPTS, libvirt, uid, gid, swap,
                                                  selinux=ctx.selinux))
    if ctx.encrypted:
        crypt_uuid = disk.uuid(ctx, ctx.root_part, "CRYPT_UUID")
        run.write_file(t("/etc/crypttab"), render.crypttab(ctx.crypt_name, crypt_uuid, ctx.cfg.disk.luks_discard))
    if libvirt:
        run.run(["chattr", "+C", str(t("/var/lib/libvirt/images"))], check=False)


DRACUT_MODULE_DIR = "/usr/lib/dracut/modules.d/90ugi-snapshot-overlay"


def dracut(ctx: Context) -> None:
    """Initramfs config. Must run before the kernel is installed, which builds the
    first initramfs. Includes the ugi-snapshot-overlay module, which makes
    snapshots booted from the GRUB menu writable (in RAM) so they boot cleanly."""
    run, t = ctx.run, ctx.target
    for name in ("module-setup.sh", "ugi-snapshot-overlay.sh"):
        run.write_file(t(f"{DRACUT_MODULE_DIR}/{name}"),
                       render.data_file(f"dracut-snapshot-overlay/{name}"), mode=0o755)
    run.write_file(t("/etc/dracut.conf.d/10-ugi.conf"), render.dracut_conf(ctx.layout))


def microcode(ctx: Context) -> None:
    # Installing microcode (or a kernel) rebuilds the initramfs, which needs the lvm command
    portage.ensure_lvm_tools(ctx)
    if ctx.hw.cpu_vendor == "intel":
        ctx.run.run(["emerge", "--noreplace", "sys-firmware/intel-microcode"], chroot=True)
    elif ctx.hw.cpu_vendor == "amd":
        LOG.info("AMD microcode comes from sys-kernel/linux-firmware (loaded early by dracut)")
    else:
        LOG.warning("Unknown CPU vendor; skipping microcode")


def grub_defaults(ctx: Context) -> None:
    crypt_uuid = disk.uuid(ctx, ctx.root_part, "CRYPT_UUID") if ctx.encrypted else None
    linux, default = render.kernel_cmdline(ctx.cfg, crypt_uuid, VG_NAME)
    grub = ctx.target("/etc/default/grub")
    ctx.run.set_kv(grub, "GRUB_DISTRIBUTOR", "Gentoo")
    ctx.run.set_kv(grub, "GRUB_CMDLINE_LINUX", linux)
    ctx.run.set_kv(grub, "GRUB_CMDLINE_LINUX_DEFAULT", default)
    ctx.run.set_kv(grub, "GRUB_TIMEOUT", "5")
    # GRUB never unlocks the disk: kernels are on the unencrypted ESP.
    ctx.run.run(["sed", "-i", "/^GRUB_ENABLE_CRYPTODISK=/d", str(grub)])


def kernel(ctx: Context) -> None:
    # installkernel[dracut,grub] builds the initramfs and refreshes grub.cfg.
    k = kernels.get(ctx.cfg.build.kernel)
    if k.builds:
        LOG.info("Building the %s from source; this takes a while.", k.title.split(",")[0])
    if k.dist:
        ctx.run.run(["emerge", "--noreplace", k.package], chroot=True)
    else:
        manual_kernel(ctx)


SRC = "/usr/src/linux"


def manual_kernel(ctx: Context) -> None:
    """gentoo-sources: start from the live system's kernel config (it boots this
    machine), or the upstream defaults, then turn on what this installer's system
    needs. The user can change anything in menuconfig before it is built."""
    run = ctx.run
    run.run(["emerge", "--noreplace", "sys-kernel/gentoo-sources", *kernels.BUILD_TOOLS], chroot=True)
    run.comment("Starting config: the live system's kernel config if it has one, else the upstream defaults")
    run.run(["sh", "-c", f"zcat /proc/config.gz > {ctx.target(SRC)}/.config"], check=False)
    run.run(["sh", "-c", f"cd {SRC} && {{ [ -s .config ] || make defconfig; }}"], chroot=True)
    enable = " ".join(f"--enable {opt}" for opt in kernels.REQUIRED_OPTIONS)
    run.run(["sh", "-c", f"cd {SRC} && scripts/config {enable} && make olddefconfig"], chroot=True)
    if ctx.cfg.build.kernel_menuconfig:
        LOG.info("Opening the kernel configuration. Save and exit when done; the installer then builds it.")
        run.run(["make", "-C", SRC, "menuconfig"], chroot=True, interactive=True)
    missing = [] if ctx.dry_run else _missing_options(ctx)
    if missing:
        LOG.warning("The kernel config lacks options this system relies on: %s. "
                    "It may not boot or some features may not work.", ", ".join("CONFIG_" + o for o in missing))
    run.run(["make", "-C", SRC, f"-j{ctx.hw.threads}"], chroot=True)
    run.run(["make", "-C", SRC, "modules_install"], chroot=True)
    run.run(["make", "-C", SRC, "install"], chroot=True)   # installkernel: initramfs + grub.cfg


def _missing_options(ctx: Context) -> list[str]:
    try:
        text = ctx.target(f"{SRC}/.config").read_text()
    except OSError:
        return []
    return [o for o in kernels.REQUIRED_OPTIONS
            if f"CONFIG_{o}=y" not in text and f"CONFIG_{o}=m" not in text]


def gpu(ctx: Context) -> None:
    if "nvidia" in ctx.hw.video_cards:
        # Built against the installed kernel, so this must come after kernel().
        ctx.run.run(["emerge", "--noreplace", "x11-drivers/nvidia-drivers"], chroot=True)
    # Mesa/Xorg drivers for intel, amdgpu, virgl, qxl and vmware come with a
    # desktop profile through VIDEO_CARDS.


def snapper(ctx: Context) -> None:
    """snapper wants to create /.snapshots itself. Replace that nested subvolume
    with the top-level @snapshots subvolume, so snapshots are not part of @."""
    run = ctx.run
    run.run(["umount", "/.snapshots"], chroot=True, check=False)
    run.run(["btrfs", "subvolume", "delete", "/.snapshots"], chroot=True, check=False)
    run.run(["rmdir", "/.snapshots"], chroot=True, check=False)
    run.run(["snapper", "--no-dbus", "-c", "root", "create-config", "/"], chroot=True)
    run.run(["btrfs", "subvolume", "delete", "/.snapshots"], chroot=True)
    run.run(["mkdir", "/.snapshots"], chroot=True)
    run.run(["mount", "/.snapshots"], chroot=True)  # via fstab
    run.run(["chmod", "750", "/.snapshots"], chroot=True)

    cfg = ctx.target("/etc/snapper/configs/root")
    for key, value in {
        "ALLOW_GROUPS": "wheel",
        "TIMELINE_CREATE": "yes",
        "TIMELINE_CLEANUP": "yes",
        "NUMBER_CLEANUP": "yes",
        "NUMBER_LIMIT": "10",
        "NUMBER_LIMIT_IMPORTANT": "5",
        "TIMELINE_LIMIT_HOURLY": "5",
        "TIMELINE_LIMIT_DAILY": "7",
        "TIMELINE_LIMIT_WEEKLY": "4",
        "TIMELINE_LIMIT_MONTHLY": "3",
        "TIMELINE_LIMIT_YEARLY": "0",
        "EMPTY_PRE_POST_CLEANUP": "yes",
    }.items():
        run.set_kv(cfg, key, value)

    t = ctx.target
    run.write_file(t("/usr/local/sbin/ugi-emerge"), render.data_file("ugi-emerge"), mode=0o755)
    run.write_file(t("/usr/local/sbin/ugi-rollback"), render.data_file("ugi-rollback"), mode=0o755)
    if not ctx.init.is_systemd:
        # Timeline snapshots and cleanup via cron (skip themselves if snapper ships its own
        # cron jobs). On systemd, snapper's own timers are enabled with the other services.
        run.write_file(t("/etc/cron.hourly/ugi-snapper-timeline"), render.data_file("cron-snapper-hourly"), mode=0o755)
        run.write_file(t("/etc/cron.daily/ugi-snapper-cleanup"), render.data_file("cron-snapper-daily"), mode=0o755)
    run.write_file(t("/etc/profile.d/ugi-snapshot-notice.sh"), render.data_file("profile-snapshot-notice.sh"))


def bootloader(ctx: Context) -> None:
    run = ctx.run
    gb = ctx.target("/etc/default/grub-btrfs/config")
    if ctx.dry_run or gb.exists():
        run.set_kv(gb, "GRUB_BTRFS_SUBMENUNAME", "Gentoo snapshots")
    run.run(["grub-install", "--target=x86_64-efi", "--efi-directory=/boot", "--bootloader-id=gentoo"], chroot=True)
    # Fallback path for firmware that ignores NVRAM boot entries
    run.run(["grub-install", "--target=x86_64-efi", "--efi-directory=/boot", "--removable"], chroot=True)
    # A first snapshot, so the snapshot menu is never empty. With SELinux the files
    # have no labels yet, so the first boot takes this snapshot after labelling them.
    if not ctx.selinux:
        run.run(["snapper", "--no-dbus", "-c", "root", "create", "--description", "Fresh install",
                 "--userdata", "important=yes"], chroot=True)
    run.run(["grub-mkconfig", "-o", "/boot/grub/grub.cfg"], chroot=True)
