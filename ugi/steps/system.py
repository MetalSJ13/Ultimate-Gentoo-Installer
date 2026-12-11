"""Host identity, network, firewall, swap, hardening, services and users."""

from __future__ import annotations

import re

from .. import render
from ..config import USERNAME_RE
from ..context import Context
from ..errors import UgiError
from ..log import LOG

# Logical names, mapped to OpenRC scripts or systemd units by ugi.initsys
SERVICES = ["zram", "logind", "network", "timesync", "cron", "firewall",
            "grub-btrfsd", "nvidia", "snapper-timeline", "snapper-cleanup"]
INCLUDEDIR_RE = re.compile(r"^[@#]includedir\s+/etc/sudoers\.d\s*$", re.MULTILINE)
USER_GROUPS = ["users", "wheel", "audio", "video", "input", "usb"]


def identity(ctx: Context) -> None:
    run, t, s = ctx.run, ctx.target, ctx.cfg.system
    run.write_file(t("/etc/hostname"), s.hostname + "\n")
    run.set_kv(t("/etc/conf.d/hostname"), "hostname", s.hostname)
    run.set_kv(t("/etc/conf.d/keymaps"), "keymap", s.keymap)
    if ctx.init.is_systemd:
        run.write_file(t("/etc/vconsole.conf"), f"KEYMAP={s.keymap}\n")
        run.write_file(t("/etc/locale.conf"), f"LANG={s.locale}\n")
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
    if ctx.init.is_systemd:
        from ..initsys import zram_generator_conf
        ctx.run.write_file(ctx.target("/etc/systemd/zram-generator.conf"), zram_generator_conf())
    else:
        ctx.run.write_file(ctx.target("/etc/conf.d/zram-init"), render.zram_conf(ctx.hw.ram_mib))


def sysctl(ctx: Context) -> None:
    run, t = ctx.run, ctx.target
    run.write_file(t("/etc/sysctl.d/90-ugi-baseline.conf"), render.data_file("sysctl-baseline.conf"))
    if ctx.cfg.security.hardening == "hardened":
        run.write_file(t("/etc/sysctl.d/91-ugi-hardened.conf"), render.data_file("sysctl-hardened.conf"))


def sudo(ctx: Context) -> None:
    """sudo does not always create /etc/sudoers.d (seen with sudo 1.9.17_p2-r1),
    so create it and make sure /etc/sudoers reads it."""
    run, t = ctx.run, ctx.target
    sudoers = t("/etc/sudoers")
    if not ctx.dry_run:
        if not sudoers.is_file():
            raise UgiError("/etc/sudoers is missing; app-admin/sudo did not install correctly.")
        if not INCLUDEDIR_RE.search(sudoers.read_text(errors="replace")):
            run.ensure_line(sudoers, "@includedir /etc/sudoers.d")
    else:
        run.comment("(adds '@includedir /etc/sudoers.d' to /etc/sudoers if it is missing)")
    run.run(["install", "-d", "-m", "0750", "/etc/sudoers.d"], chroot=True)

    # Validate before installing, so a broken file can never lock out sudo.
    staged = "/root/ugi-sudoers.tmp"
    run.write_file(t(staged), render.data_file("sudoers"), mode=0o440)
    run.run(["visudo", "-cf", staged], chroot=True)
    run.run(["install", "-m", "0440", staged, "/etc/sudoers.d/10-ugi"], chroot=True)
    run.run(["rm", "-f", staged], chroot=True)
    run.run(["visudo", "-c"], chroot=True)


def enable_services(ctx: Context, logical: list[str], check: bool = True) -> None:
    """Enable services at boot with rc-update or systemctl, skipping ones not installed."""
    init = ctx.init
    for name in logical:
        cmd = init.enable_command(name)
        if cmd is None:
            continue
        path = init.service_file(name)
        if ctx.dry_run or (path and ctx.target(path).exists()):
            ctx.run.run(cmd, chroot=True, check=check)
        else:
            LOG.info("Service '%s' is not installed; not enabled.", cmd[-2] if not init.is_systemd else cmd[-1])


def services(ctx: Context) -> None:
    if ctx.init.is_systemd:
        # Handbook: give the system its machine ID and apply systemd's default presets
        # without disabling anything already configured.
        ctx.run.run(["systemd-machine-id-setup"], chroot=True)
        ctx.run.run(["systemctl", "preset-all", "--preset-mode=enable-only"], chroot=True)
    security = ["selinux-relabel", "auditd"] if ctx.selinux else ["apparmor"]
    enable_services(ctx, security + (["lvm"] if ctx.lvm else []) + SERVICES)


def selinux(ctx: Context) -> None:
    """Hardened level: the first-boot relabel service, ugi-selinux, and the marker
    that holds the mode to switch to once every file is labelled."""
    if not ctx.selinux:
        return
    run, t = ctx.run, ctx.target
    run.write_file(t("/etc/init.d/ugi-selinux-relabel"), render.data_file("ugi-selinux-relabel.initd"), mode=0o755)
    run.write_file(t("/usr/local/sbin/ugi-selinux"), render.data_file("ugi-selinux"), mode=0o755)
    run.write_file(t("/.ugi-selinux-relabel"), ctx.cfg.security.selinux_mode + "\n")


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

    from .desktop import extra_user_groups
    wanted = USER_GROUPS + extra_user_groups(ctx)
    groups = wanted if ctx.dry_run else _existing_groups(ctx, wanted)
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
    if ctx.selinux:
        # Labels work again once the installed system boots with its policy
        ctx.run.run(["sed", "-i", f"/^{render.INSTALL_ONLY_BEGIN}$/,/^{render.INSTALL_ONLY_END}$/d",
                     str(ctx.target("/etc/portage/make.conf"))])
