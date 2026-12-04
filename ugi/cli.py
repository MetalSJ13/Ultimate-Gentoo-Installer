"""Command-line interface.

    python -m ugi                       (no arguments: the guided menu)
    python -m ugi menu [-c ugi.toml] [--plain]
    python -m ugi install --config ugi.toml [--disk /dev/sdX] [--dry-run]
    python -m ugi validate --config ugi.toml
    python -m ugi config-example > ugi.toml
    python -m ugi detect
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__, config, hardware, log, render
from .context import MNT, Context
from .errors import CommandError, UgiError
from .installer import PLAN, install
from .log import LOG
from .runner import Runner
from .state import State

DEFAULT_LOG = Path("/tmp/ugi-install.log")


def _load_config(path: Path | None, disk: str | None) -> config.Config:
    cfg = config.load(path) if path else config.Config()
    if disk:
        cfg.disk.device = disk
    errors = cfg.validate()
    if errors:
        raise UgiError("Invalid configuration:\n  - " + "\n  - ".join(errors))
    return cfg


def cmd_install(args: argparse.Namespace) -> int:
    dry = args.dry_run
    log.setup(None if dry else Path(args.log), verbose=args.verbose, quiet_output=dry)
    cfg = _load_config(args.config, args.disk)
    hw = hardware.detect()
    runner = Runner(MNT, dry_run=dry)
    ctx = Context(cfg=cfg, hw=hw, run=runner, state=State(MNT, dry_run=dry),
                  dry_run=dry, assume_yes=args.yes)
    LOG.info("Ultimate Gentoo Installer %s%s", __version__, " (DRY RUN: nothing will be changed)" if dry else "")
    LOG.info("Hardware: %s", hw.summary())

    try:
        install(ctx)
    except CommandError as exc:
        LOG.error("%s", exc)
        if not dry:
            LOG.error("Full log: %s", args.log)
            LOG.error("Fix the problem and run the same command again; choose 'resume' to continue.")
        return 1

    if dry:
        text = runner.transcript_text()
        if args.script:
            Path(args.script).write_text(text, encoding="utf-8")
            LOG.info("Dry-run transcript written to %s", args.script)
        else:
            sys.stdout.write(text)
    return 0


def cmd_menu(args: argparse.Namespace) -> int:
    from . import ui, wizard

    path: Path = args.config or Path("ugi.toml")
    cfg = config.load(path) if path.exists() else config.Config()
    if args.disk:
        cfg.disk.device = args.disk
    hw = hardware.detect()

    with ui.open_ui(force_plain=args.plain) as screen:
        action, cfg = wizard.Wizard(screen, cfg, hw).run()

    if action == wizard.QUIT:
        print("Quit without saving.")
        return 0
    path.write_text(config.to_toml(cfg), encoding="utf-8")
    print(f"Config saved to {path}")

    install_args = argparse.Namespace(
        config=path, disk=None, dry_run=False, script=None,
        log=str(DEFAULT_LOG), yes=False, verbose=False,
    )
    if action == wizard.DRY_RUN:
        install_args.dry_run = True
        install_args.script = "plan.sh"
        rc = cmd_install(install_args)
        if rc == 0:
            print("Review plan.sh, then run the menu again and choose 'Install now'"
                  f" (or: ./ugi.sh install -c {path}).")
        return rc
    if action == wizard.INSTALL:
        return cmd_install(install_args)
    print(f"Install later with: ./ugi.sh install -c {path}")
    return 0


def _is_live_system(cmdline_path: Path = Path("/proc/cmdline")) -> bool:
    """Gentoo live media boot with 'cdroot' (genkernel) or 'root=live:' (dracut)."""
    try:
        cmdline = cmdline_path.read_text().split()
    except OSError:
        return False
    return "cdroot" in cmdline or any(arg.startswith(("cdroot=", "root=live:")) for arg in cmdline)


def _installed_init(root: Path = Path("/")) -> str:
    """systemd if it is the running init (it creates /run/systemd/system), else OpenRC."""
    return "systemd" if (root / "run/systemd/system").is_dir() else "openrc"


def _installed_keymap(root: Path = Path("/")) -> str:
    try:
        for line in (root / "etc/conf.d/keymaps").read_text().splitlines():
            line = line.strip()
            if line.startswith("keymap="):
                return line.split("=", 1)[1].strip().strip('"\'') or "us"
    except OSError:
        pass
    return "us"


def cmd_profile(args: argparse.Namespace) -> int:
    import os

    from . import desktops
    from .steps import desktop as desktop_steps

    if args.action == "list":
        for d in desktops.DESKTOPS.values():
            print(f"{d.name:<6} {d.title:<11} {d.description}")
        return 0

    if args.name not in desktops.NAMES:
        raise UgiError(f"Unknown desktop {args.name!r}. Choose one of: {', '.join(desktops.NAMES)}")
    dry = args.dry_run
    if not dry and os.geteuid() != 0:
        raise UgiError("Run as root (sudo ./ugi.sh profile apply ...), or use --dry-run.")
    if not dry and _is_live_system():
        raise UgiError("This is the live CD. Pick a desktop in the installer menu instead, "
                       "or run this command on the installed system.")

    log.setup(None if dry else Path("/var/log/ugi/profile.log"), verbose=args.verbose, quiet_output=dry)
    cfg = config.Config()
    cfg.system.keymap = _installed_keymap()
    cfg.system.init = _installed_init()
    cfg.desktop = config.DesktopConfig(
        profile=args.name, browser=not args.no_browser, bluetooth=not args.no_bluetooth,
        printing=args.printing, flatpak=args.flatpak,
    )
    root = Path("/")
    runner = Runner(root, dry_run=dry)
    ctx = Context(cfg=cfg, hw=hardware.detect(), run=runner, state=State(root, dry_run=True),
                  mnt=root, dry_run=dry)
    d = desktops.DESKTOPS[args.name]
    LOG.info("Adding the %s desktop to this system%s", d.title, " (DRY RUN)" if dry else "")
    try:
        for step in desktop_steps.STEPS:
            runner.comment(step.__doc__.splitlines()[0] if step.__doc__ else step.__name__)
            step(ctx)
    except CommandError as exc:
        LOG.error("%s", exc)
        LOG.error("Fix the problem and run the same command again; finished parts are skipped quickly.")
        return 1

    if dry:
        text = runner.transcript_text()
        if args.script:
            Path(args.script).write_text(text, encoding="utf-8")
            LOG.info("Dry-run transcript written to %s", args.script)
        else:
            sys.stdout.write(text)
        return 0
    start = (f"systemctl start {d.display_manager}" if cfg.system.init == "systemd"
             else "rc-service display-manager start")
    LOG.info("%s is installed. Reboot, or start the login screen now with: %s", d.title, start)
    if args.printing:
        LOG.info("To manage printers, add your user to the lpadmin group: usermod -aG lpadmin <user>")
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    log.setup(None)
    _load_config(args.config, None)
    print(f"{args.config}: OK")
    return 0


def cmd_config_example(_args: argparse.Namespace) -> int:
    sys.stdout.write(config.EXAMPLE)
    return 0


def cmd_detect(args: argparse.Namespace) -> int:
    log.setup(None)
    hw = hardware.detect()
    cfg = _load_config(args.config, None)
    jobs, emerge_jobs = render.compute_jobs(hw.threads, hw.ram_mib)
    print(f"Hardware:   {hw.summary()}")
    print(f"MAKEOPTS:   -j{jobs} -l{hw.threads}   (parallel emerge jobs: {emerge_jobs})")
    print("\n--- make.conf that would be written ---")
    print(render.make_conf(cfg, hw))
    return 0


def cmd_steps(_args: argparse.Namespace) -> int:
    print("Disk setup: preflight, partition, LUKS2, Btrfs subvolumes, mount")
    for i, step in enumerate(PLAN, 1):
        print(f"{i:2}. {step.name:<16} {step.title}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m ugi", description="Ultimate Gentoo Installer")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="command")

    pm = sub.add_parser("menu", help="guided menu that writes the config and can start the install (default)")
    pm.add_argument("-c", "--config", type=Path, help="config file to edit/write (default ./ugi.toml)")
    pm.add_argument("--disk", help="preselect the target disk")
    pm.add_argument("--plain", action="store_true", help="numbered prompts instead of the full-screen menu")
    pm.set_defaults(func=cmd_menu)

    pi = sub.add_parser("install", help="install Gentoo (wipes the target disk)")
    pi.add_argument("-c", "--config", type=Path, help="TOML config file")
    pi.add_argument("--disk", help="target disk, overrides [disk] device")
    pi.add_argument("--dry-run", action="store_true",
                    help="change nothing; print the commands and files a real install would run/write")
    pi.add_argument("--script", help="with --dry-run: write the transcript to this file")
    pi.add_argument("--log", default=str(DEFAULT_LOG), help=f"log file (default {DEFAULT_LOG})")
    pi.add_argument("--yes", action="store_true", help="do not ask before wiping the disk (unattended installs)")
    pi.add_argument("-v", "--verbose", action="store_true")
    pi.set_defaults(func=cmd_install)

    pv = sub.add_parser("validate", help="check a config file")
    pv.add_argument("-c", "--config", type=Path, required=True)
    pv.set_defaults(func=cmd_validate)

    pe = sub.add_parser("config-example", help="print an example config file")
    pe.set_defaults(func=cmd_config_example)

    pd = sub.add_parser("detect", help="show detected hardware and the make.conf that would be written")
    pd.add_argument("-c", "--config", type=Path)
    pd.set_defaults(func=cmd_detect)

    pp = sub.add_parser("profile", help="add a desktop environment to an installed system")
    pp_sub = pp.add_subparsers(dest="action", required=True)
    pp_sub.add_parser("list", help="list the available desktops")
    pa = pp_sub.add_parser("apply", help="install and set up a desktop (run as root on the installed system)")
    pa.add_argument("name", help="kde, xfce, mate or sway")
    pa.add_argument("--no-browser", action="store_true", help="don't install Firefox")
    pa.add_argument("--no-bluetooth", action="store_true", help="don't set up Bluetooth")
    pa.add_argument("--printing", action="store_true", help="set up printing (CUPS)")
    pa.add_argument("--flatpak", action="store_true", help="install Flatpak with Flathub")
    pa.add_argument("--dry-run", action="store_true", help="change nothing; print the commands")
    pa.add_argument("--script", help="with --dry-run: write the commands to this file")
    pa.add_argument("-v", "--verbose", action="store_true")
    pp.set_defaults(func=cmd_profile)

    ps = sub.add_parser("steps", help="list the install steps")
    ps.set_defaults(func=cmd_steps)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command is None:  # no arguments: start the guided menu
        args = build_parser().parse_args(["menu", *(argv or [])])
    try:
        return args.func(args)
    except UgiError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted. Run the same command again and choose 'resume' to continue.", file=sys.stderr)
        return 130
