"""Host identity, network, firewall, swap, hardening, services and users."""

from __future__ import annotations

from .. import render
from ..config import USERNAME_RE
from ..context import Context
from ..log import LOG

SERVICES = [
    ("apparmor", "boot"),
    ("zram-init", "boot"),
    ("elogind", "boot"),
    ("NetworkManager", "default"),
    ("chronyd", "default"),
    ("cronie", "default"),
    ("ufw", "default"),
    ("grub-btrfsd", "default"),
    ("nvidia-persistenced", "default"),
]
USER_GROUPS = ["users", "wheel", "audio", "video", "input", "usb"]


def identity(ctx: Context) -> None:
    run, t, s = ctx.run, ctx.target, ctx.cfg.system
    run.write_file(t("/etc/hostname"), s.hostname + "\n")
    run.set_kv(t("/etc/conf.d/hostname"), "hostname", s.hostname)
    run.set_kv(t("/etc/conf.d/keymaps"), "keymap", s.keymap)
    run.write_file(t("/etc/hosts"), render.hosts(s.hostname))


def network(ctx: Context) -> None:
    ctx.run.write_file(ctx.target("/etc/NetworkManager/conf.d/99-ugi.conf"), render.data_file("networkmanager.conf"))


def firewall(ctx: Context) -> None:
    """Configure ufw through its files. `ufw enable` inside the chroot would
    change the LIVE system's firewall, not the new one."""
    run, t = ctx.run, ctx.target
    run.set_kv(t("/etc/default/ufw"), "DEFAULT_INPUT_POLICY", "DROP")
    run.set_kv(t("/etc/default/ufw"), "DEFAULT_OUTPUT_POLICY", "ACCEPT")
    run.set_kv(t("/etc/default/ufw"), "DEFAULT_FORWARD_POLICY", "DROP")
    run.set_kv(t("/etc/ufw/ufw.conf"), "ENABLED", "yes", quote=False)


def zram(ctx: Context) -> None:
    ctx.run.write_file(ctx.target("/etc/conf.d/zram-init"), render.zram_conf(ctx.hw.ram_mib))


def sysctl(ctx: Context) -> None:
    run, t = ctx.run, ctx.target
    run.write_file(t("/etc/sysctl.d/90-ugi-baseline.conf"), render.data_file("sysctl-baseline.conf"))
    if ctx.cfg.security.hardening == "hardened":
        run.write_file(t("/etc/sysctl.d/91-ugi-hardened.conf"), render.data_file("sysctl-hardened.conf"))


def sudo(ctx: Context) -> None:
    ctx.run.write_file(ctx.target("/etc/sudoers.d/10-ugi"), render.data_file("sudoers"), mode=0o440)
    ctx.run.run(["visudo", "-cf", "/etc/sudoers.d/10-ugi"], chroot=True)


def services(ctx: Context) -> None:
    for name, runlevel in SERVICES:
        if ctx.dry_run or ctx.target(f"/etc/init.d/{name}").exists():
            ctx.run.run(["rc-update", "add", name, runlevel], chroot=True)
        else:
            LOG.info("Service '%s' is not installed; not enabled.", name)


def users(ctx: Context) -> None:
    run = ctx.run
    run.comment("Users (interactive password prompts)")
    LOG.info("Set the ROOT password")
    _passwd(ctx, "root")

    name = ctx.cfg.user.name
    while not USERNAME_RE.match(name):
        if ctx.dry_run:
            name = "<USER>"
            break
        if name:
            LOG.warning("Invalid user name %r.", name)
        name = input("Name of your user account (lowercase): ").strip()

    groups = USER_GROUPS if ctx.dry_run else _existing_groups(ctx, USER_GROUPS)
    if ctx.dry_run or not run.succeeds(["id", name], chroot=True):
        run.run(["useradd", "-m", "-s", "/bin/bash", "-G", ",".join(groups), name], chroot=True)
    LOG.info("Set the password for '%s'", name)
    _passwd(ctx, name)


def _passwd(ctx: Context, user: str) -> None:
    while ctx.run.run(["passwd", user], chroot=True, interactive=True, check=False) != 0:
        LOG.warning("Password not set, try again.")


def _existing_groups(ctx: Context, wanted: list[str]) -> list[str]:
    try:
        lines = ctx.target("/etc/group").read_text().splitlines()
    except OSError:
        return ["users", "wheel"]
    present = {line.split(":", 1)[0] for line in lines if line}
    return [g for g in wanted if g in present]


def finish(ctx: Context) -> None:
    ctx.run.run(["sh", "-c", "rm -f /stage3-*.tar.*"], chroot=True, check=False)
