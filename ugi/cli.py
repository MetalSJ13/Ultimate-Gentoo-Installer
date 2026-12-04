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
