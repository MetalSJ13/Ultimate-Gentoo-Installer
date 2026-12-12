"""The install plan: which steps run, in what order, and how resume works.

Two kinds of step:
- "ensure" steps (unlock, mount, chroot binds) run on every invocation and
  are idempotent, because their effect is lost on reboot;
- "once" steps are recorded in the state directory on the target disk and
  skipped when re-running.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable
from dataclasses import dataclass

from . import log
from .context import Context
from .errors import UgiError
from .log import LOG
from .steps import boot, desktop, disk, grub_password, portage, preflight, stage3, system


@dataclass(frozen=True)
class Step:
    name: str
    func: Callable[[Context], None]
    title: str


# Steps after the disk is set up, in order.
PLAN: list[Step] = [
    Step("install_stage3", stage3.run, "Download, verify and extract stage3"),
    Step("make_conf", portage.make_conf, "Write make.conf"),
    Step("portage_sync", portage.sync, "Sync the Gentoo repository"),
    Step("portage_config", portage.configure, "Configure Portage"),
    Step("locale", portage.locale, "Timezone and locale"),
    Step("world", portage.world, "Update @world"),
    Step("base_packages", portage.base_packages, "Install base packages"),
    Step("grub_btrfs", portage.grub_btrfs, "Install grub-btrfs (GURU)"),
    Step("fstab", boot.fstab, "Write fstab and crypttab"),
    Step("dracut", boot.dracut, "Configure the initramfs"),
    Step("microcode", boot.microcode, "CPU microcode"),
    Step("grub_defaults", boot.grub_defaults, "Kernel command line"),
    Step("kernel", boot.kernel, "Install the kernel"),
    Step("gpu", boot.gpu, "GPU drivers"),
    Step("snapper", boot.snapper, "Snapper and @snapshots"),
    Step("bootloader", boot.bootloader, "Install GRUB and the snapshot menu"),
    Step("identity", system.identity, "Hostname and keymap"),
    Step("network", system.network, "NetworkManager"),
    Step("firewall", system.firewall, "Firewall"),
    Step("zram", system.zram, "zram swap"),
    Step("sysctl", system.sysctl, "Kernel hardening (sysctl)"),
    Step("sudo", system.sudo, "sudo"),
    # Before "services": it installs the first-boot labelling service, which "services"
    # then enables (services whose script doesn't exist yet are skipped as not installed)
    Step("selinux", system.selinux, "SELinux first-boot labelling (Hardened)"),
    Step("services", system.services, "Enable services"),
    # Desktop before the password prompts, so the long part runs unattended
    Step("desktop_profile", desktop.configure, "Desktop: Portage profile and USE flags"),
    Step("desktop_world", desktop.world, "Desktop: update @world"),
    Step("desktop_packages", desktop.packages, "Desktop: install packages"),
    Step("desktop_setup", desktop.setup, "Desktop: login screen, keyboard, services"),
    Step("users", system.users, "Users and passwords"),
    Step("grub_password", grub_password.run, "Optional GRUB password"),
    Step("finish", system.finish, "Clean up"),
]

# Steps that run inside the chroot need the bind mounts first.
CHROOT_FROM = "portage_sync"


def run_step(ctx: Context, step: Step) -> None:
    if ctx.state.done(step.name):
        LOG.info("Skipping '%s' (already completed)", step.title)
        return
    LOG.info("===== %s =====", step.title)
    ctx.run.comment(f"Step: {step.title}")
    step.func(ctx)
    ctx.state.mark(step.name)
    save_log(ctx)


def save_log(ctx: Context) -> None:
    src = log.log_file_path()
    dest_dir = ctx.target("/var/log/ugi")
    if ctx.dry_run or src is None or not ctx.target("/var/log").is_dir():
        return
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest_dir / "install.log")
    except OSError as exc:
        LOG.debug("Could not copy log: %s", exc)


def choose_resume(ctx: Context) -> bool:
    if not disk.has_existing_install(ctx):
        return False
    kind = "an encrypted (LUKS)" if ctx.encrypted else "a Btrfs"
    LOG.warning("%s already contains %s partition from an earlier install (%s).", ctx.disk, kind, ctx.root_part)
    print("  resume - " + ("unlock it and " if ctx.encrypted else "") + "continue a previous installation")
    print("  wipe   - destroy everything and start over")
    answer = input("Choice (resume/wipe): ").strip()
    if answer == "resume":
        return True
    if answer == "wipe":
        return False
    raise UgiError("Aborted.")


def install(ctx: Context) -> None:
    preflight.run(ctx)

    if choose_resume(ctx):
        disk.open_storage(ctx)
        disk.mount_all(ctx)
        done = ctx.state.completed()
        LOG.info("Resuming. Completed steps: %s", ", ".join(done) or "none")
    else:
        disk.confirm_wipe(ctx)
        disk.partition(ctx)
        disk.setup_storage(ctx)
        disk.mount_all(ctx)
        ctx.state.mark("disk_setup")

    try:
        for step in PLAN:
            if step.name == CHROOT_FROM:
                disk.prepare_chroot(ctx)
            run_step(ctx, step)
    finally:
        save_log(ctx)

    disk.cleanup(ctx)
    LOG.info("Installation finished. Remove the installation medium and reboot.")
    LOG.info("The install log is in /var/log/ugi/install.log on the new system.")
