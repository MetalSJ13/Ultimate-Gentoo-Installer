"""Installer configuration: a TOML file, loaded into dataclasses and validated.

The guided menu (planned) will only *write* this file; the installer only
*reads* it. Interactive and unattended installs take the same path.
"""

from __future__ import annotations

import dataclasses
import json
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import kernels
from .errors import UgiError

BUILD_MODES = ("hybrid", "source")
HARDENING_LEVELS = ("baseline", "hardened")
SELINUX_MODES = ("enforcing", "permissive")
# encrypted:     LUKS2 -> Btrfs
# encrypted-lvm: LUKS2 -> LVM -> Btrfs root volume + swap volume (hibernation)
# unencrypted:   Btrfs directly on the partition
DISK_LAYOUTS = ("encrypted", "encrypted-lvm", "unencrypted")
MAX_SWAP_GIB = 1024

HOSTNAME_RE = re.compile(r"^(?!-)[A-Za-z0-9-]{1,63}(?<!-)$")
USERNAME_RE = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")
TIMEZONE_RE = re.compile(r"^[A-Za-z0-9_+\-]+(/[A-Za-z0-9_+\-]+)*$")
LOCALE_RE = re.compile(r"^[A-Za-z]{2,3}(_[A-Z]{2})?(@[a-z]+)?\.[A-Za-z0-9-]+$")


@dataclass
class SystemConfig:
    init: str = "openrc"          # openrc | systemd
    hostname: str = "gentoo"
    timezone: str = "America/New_York"
    locale: str = "en_US.UTF-8"
    keymap: str = "us"


@dataclass
class UserConfig:
    name: str = ""  # empty: ask during the install


@dataclass
class DesktopConfig:
    profile: str = "none"      # none | kde | xfce | mate | sway
    browser: bool = True       # Firefox (prebuilt firefox-bin)
    bluetooth: bool = True
    printing: bool = False     # CUPS
    flatpak: bool = False      # Flatpak + Flathub


@dataclass
class DiskConfig:
    device: str = ""  # e.g. /dev/nvme0n1; may also be given on the command line
    layout: str = "encrypted"     # see DISK_LAYOUTS
    swap_gib: int = 0             # encrypted-lvm only; 0 = same as RAM (enough to hibernate)
    esp_size_mib: int = 1024
    luks_discard: bool = False
    libvirt_subvol: bool = True


@dataclass
class BuildConfig:
    mode: str = "hybrid"
    kernel: str = "gentoo-kernel-bin"   # see ugi.kernels
    kernel_menuconfig: bool = True      # gentoo-sources only: open menuconfig during the install


@dataclass
class SecurityConfig:
    hardening: str = "baseline"
    selinux_mode: str = "enforcing"   # hardened only: mode after the first-boot relabel
    grub_password: bool = False   # protect GRUB's editor/console; normal boots need no GRUB password


@dataclass
class Config:
    system: SystemConfig = field(default_factory=SystemConfig)
    user: UserConfig = field(default_factory=UserConfig)
    desktop: DesktopConfig = field(default_factory=DesktopConfig)
    disk: DiskConfig = field(default_factory=DiskConfig)
    build: BuildConfig = field(default_factory=BuildConfig)
    security: SecurityConfig = field(default_factory=SecurityConfig)

    def validate(self) -> list[str]:
        errors: list[str] = []
        s, u, d, b, sec = self.system, self.user, self.disk, self.build, self.security
        from .desktops import CHOICES as DESKTOP_CHOICES
        from .initsys import NAMES as INIT_NAMES
        if s.init not in INIT_NAMES:
            errors.append(f"system.init: must be one of {', '.join(INIT_NAMES)}")
        if self.desktop.profile not in DESKTOP_CHOICES:
            errors.append(f"desktop.profile: must be one of {', '.join(DESKTOP_CHOICES)}")
        if not HOSTNAME_RE.match(s.hostname):
            errors.append(f"system.hostname: invalid hostname {s.hostname!r}")
        if not TIMEZONE_RE.match(s.timezone) or ".." in s.timezone:
            errors.append(f"system.timezone: invalid timezone {s.timezone!r} (e.g. 'Europe/Berlin')")
        if not LOCALE_RE.match(s.locale):
            errors.append(f"system.locale: invalid locale {s.locale!r} (e.g. 'en_US.UTF-8')")
        if not re.match(r"^[A-Za-z0-9_.-]+$", s.keymap):
            errors.append(f"system.keymap: invalid keymap {s.keymap!r}")
        if u.name and not USERNAME_RE.match(u.name):
            errors.append(f"user.name: invalid user name {u.name!r} (lowercase letters, digits, _ and -)")
        if u.name == "root":
            errors.append("user.name: 'root' cannot be used as the user account")
        if d.device and not d.device.startswith("/dev/"):
            errors.append(f"disk.device: {d.device!r} must be a /dev path")
        if self.build.kernel not in kernels.NAMES:
            errors.append(f"build.kernel: must be one of {', '.join(kernels.NAMES)}")
        if d.layout not in DISK_LAYOUTS:
            errors.append(f"disk.layout: must be one of {', '.join(DISK_LAYOUTS)}")
        if not 0 <= d.swap_gib <= MAX_SWAP_GIB:
            errors.append(f"disk.swap_gib: must be between 0 (same as RAM) and {MAX_SWAP_GIB}")
        if not 512 <= d.esp_size_mib <= 8192:
            errors.append("disk.esp_size_mib: must be between 512 and 8192")
        if b.mode not in BUILD_MODES:
            errors.append(f"build.mode: must be one of {', '.join(BUILD_MODES)}")
        if sec.hardening not in HARDENING_LEVELS:
            errors.append(f"security.hardening: must be one of {', '.join(HARDENING_LEVELS)}")
        if sec.selinux_mode not in SELINUX_MODES:
            errors.append(f"security.selinux_mode: must be one of {', '.join(SELINUX_MODES)}")
        if sec.hardening == "hardened":
            # SELinux: Gentoo's SELinux stage3 is OpenRC-only; desktops aren't tested
            # under SELinux yet; binary packages aren't built with the hardened toolchain.
            if s.init != "openrc":
                errors.append('security.hardening = "hardened" (SELinux) needs system.init = "openrc" for now')
            if self.desktop.profile != "none":
                errors.append('security.hardening = "hardened" (SELinux) is for minimal and server installs; '
                              'set desktop.profile = "none"')
            if b.mode != "source":
                errors.append('security.hardening = "hardened" builds everything with the hardened toolchain; '
                              'set build.mode = "source"')
        return errors


def _build(cls: type, data: dict[str, Any], where: str) -> Any:
    if not isinstance(data, dict):
        raise UgiError(f"[{where}] must be a table")
    known = {f.name: f for f in dataclasses.fields(cls)}
    unknown = set(data) - set(known)
    if unknown:
        raise UgiError(f"Unknown setting(s) in [{where}]: {', '.join(sorted(unknown))}")
    kwargs: dict[str, Any] = {}
    for name, value in data.items():
        f = known[name]
        default = f.default_factory() if f.default_factory is not dataclasses.MISSING else f.default
        if dataclasses.is_dataclass(default):
            kwargs[name] = _build(type(default), value, f"{where}.{name}" if where else name)
            continue
        expected = type(default)
        if expected is int and isinstance(value, bool):
            raise UgiError(f"{where}.{name}: expected a number, got {value!r}")
        if not isinstance(value, expected):
            raise UgiError(f"{where}.{name}: expected {expected.__name__}, got {type(value).__name__}")
        kwargs[name] = value
    return cls(**kwargs)


def from_dict(data: dict[str, Any]) -> Config:
    cfg = Config()
    known = {f.name for f in dataclasses.fields(Config)}
    unknown = set(data) - known
    if unknown:
        raise UgiError(f"Unknown section(s): {', '.join(sorted(unknown))}")
    for name, value in data.items():
        section_cls = type(getattr(cfg, name))
        setattr(cfg, name, _build(section_cls, value, name))
    return cfg


def load(path: Path) -> Config:
    try:
        with open(path, "rb") as fh:
            data = tomllib.load(fh)
    except FileNotFoundError:
        raise UgiError(f"Config file not found: {path}") from None
    except tomllib.TOMLDecodeError as exc:
        raise UgiError(f"{path}: invalid TOML: {exc}") from None
    return from_dict(data)


EXAMPLE = """\
# Ultimate Gentoo Installer configuration (TOML).
# Every setting is optional; the values shown are the defaults.

[system]
init     = "openrc"             # openrc (Gentoo's default) | systemd
hostname = "gentoo"
timezone = "America/New_York"   # see /usr/share/zoneinfo
locale   = "en_US.UTF-8"
keymap   = "us"                 # console keymap

[user]
name = ""                       # empty = ask during the install

[desktop]
profile = "none"                # none | kde | xfce | mate | sway
browser = true                  # Firefox (Mozilla's prebuilt build, no long compile)
bluetooth = true
printing = false                # CUPS
flatpak = false                 # Flatpak with the Flathub repository

[disk]
device = ""                     # e.g. "/dev/nvme0n1" (THE WHOLE DISK IS WIPED)
# "encrypted":     LUKS2-encrypted Btrfs (recommended)
# "encrypted-lvm": LUKS2 -> LVM with a Btrfs root volume and a swap volume,
#                  so the system can hibernate
# "unencrypted":   plain Btrfs, no passphrase at boot
layout = "encrypted"
swap_gib = 0                    # encrypted-lvm only: swap volume size; 0 = same as RAM
esp_size_mib = 1024             # holds GRUB, kernels and initramfs
luks_discard = false            # encrypted layouts: pass SSD TRIM through LUKS
                                # (faster SSD, reveals which blocks are in use)
libvirt_subvol = true           # separate no-CoW subvolume for VM images

[build]
# "hybrid": official Gentoo binary packages when they match your USE flags,
#           everything else compiled locally with -march=native (recommended)
# "source": compile everything locally
mode = "hybrid"
# "gentoo-kernel-bin": prebuilt Gentoo kernel, no compiling (recommended)
# "gentoo-kernel":     the same kernel built from source; with hardening = "hardened"
#                      it is built with the KSPP-recommended hardening options
# "vanilla-kernel":    unpatched upstream kernel, built from source (testing branch)
# "gentoo-sources":    manual kernel: you configure it (menuconfig) and maintain it
kernel = "gentoo-kernel-bin"
kernel_menuconfig = true        # gentoo-sources: false = build the starting config as-is

[security]
# "baseline": AppArmor and defaults that should not break a desktop
# "hardened": for minimal and server installs (no desktop, OpenRC, build.mode = "source").
#             SELinux (targeted policy) instead of AppArmor, Gentoo's hardened toolchain
#             (_FORTIFY_SOURCE=3, C++ assertions), init_on_free=1, reboot on kernel oops,
#             kexec off, SysRq off
hardening = "baseline"
# hardened only: SELinux mode after the first boot labels every file
# "enforcing" (recommended) or "permissive" (only logs what it would block)
selinux_mode = "enforcing"
# true: password-protect editing boot entries and GRUB's command line.
# Normal boots still need no GRUB password (only the disk passphrase);
# booting a snapshot from the GRUB menu does ask for it.
grub_password = false
"""


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        # JSON string escaping is valid TOML basic-string syntax
        return json.dumps(value, ensure_ascii=False)
    raise TypeError(f"cannot write {type(value).__name__} to TOML")


def to_toml(cfg: Config, header: str = "Written by the Ultimate Gentoo Installer menu.") -> str:
    """Serialize a Config back to TOML (the stdlib can read TOML but not write it)."""
    lines = [f"# {header}", "# Edit by hand or run `./ugi.sh menu -c <this file>` again.", ""]
    for section in dataclasses.fields(Config):
        lines.append(f"[{section.name}]")
        obj = getattr(cfg, section.name)
        for f in dataclasses.fields(obj):
            lines.append(f"{f.name} = {_toml_value(getattr(obj, f.name))}")
        lines.append("")
    return "\n".join(lines)
