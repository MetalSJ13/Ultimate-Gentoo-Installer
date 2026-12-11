"""The guided menu: asks the install questions, shows a summary, and returns
a Config plus what to do with it. It only produces a config; the installer
itself is unchanged, so a menu-made config installs exactly like a
hand-written one. Passwords are never asked here or stored in the config:
the installer asks for them at the end of the install.
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from pathlib import Path

from . import config, desktops, disks, kernels, render, timezones
from .config import MAX_SWAP_GIB, Config
from .steps.preflight import MIN_ROOT_GIB
from .hardware import Hardware
from .ui import BACK, UI, Option

ZONEINFO = Path("/usr/share/zoneinfo")
TZ_REGIONS = ["Africa", "America", "Antarctica", "Asia", "Atlantic", "Australia",
              "Europe", "Indian", "Pacific", "US", "Etc"]
COMMON_LOCALES = ["en_US.UTF-8", "en_GB.UTF-8", "de_DE.UTF-8", "fr_FR.UTF-8",
                  "es_ES.UTF-8", "it_IT.UTF-8", "pt_BR.UTF-8", "nl_NL.UTF-8", "pl_PL.UTF-8"]
COMMON_KEYMAPS = ["us", "uk", "de", "de-latin1", "fr", "es", "it", "br-abnt2", "dvorak"]
OTHER = "__other__"

# Actions returned by Wizard.run()
INSTALL, DRY_RUN, SAVE, QUIT = "install", "dry-run", "save", "quit"


def validate_hostname(v: str) -> str | None:
    return None if config.HOSTNAME_RE.match(v) else \
        "Use letters, digits and '-' (no leading/trailing '-'), at most 63 characters."


def validate_username(v: str) -> str | None:
    if v == "root":
        return "Choose a name other than 'root'."
    return None if config.USERNAME_RE.match(v) else \
        "Start with a lowercase letter or '_'; then lowercase letters, digits, '_' or '-'."


def validate_locale(v: str) -> str | None:
    return None if config.LOCALE_RE.match(v) else "Use a form like en_US.UTF-8."


def validate_keymap(v: str) -> str | None:
    return None if v and all(c.isalnum() or c in "_.-" for c in v) else "Use a keymap name like 'us' or 'de-latin1'."


def _yes_no(ui: UI, title: str, prompt: str, current: bool, yes_help: str = "", no_help: str = "") -> bool:
    answer = ui.select(title, prompt, [Option("Yes", True, yes_help), Option("No", False, no_help)], current)
    return current if answer is BACK else answer


class Wizard:
    def __init__(
        self,
        ui: UI,
        cfg: Config,
        hw: Hardware,
        list_disks: Callable[[], list[disks.Disk]] = disks.list_disks,
        zoneinfo: Path = ZONEINFO,
    ):
        self.ui = ui
        self.cfg = copy.deepcopy(cfg)
        self.hw = hw
        self.list_disks = list_disks
        self.zoneinfo = zoneinfo
        self.sections: list[tuple[str, Callable[[], None]]] = [
            ("Disk", self.ask_disk),
            ("System", self.ask_system),
            ("User", self.ask_user),
            ("Desktop", self.ask_desktop),
            ("Build", self.ask_build),
            ("Security", self.ask_security),
        ]

    # -- flow -----------------------------------------------------------------
    def run(self) -> tuple[str, Config]:
        self.ui.show("Welcome", [
            "This menu asks a few questions and writes a config file (ugi.toml).",
            "Nothing is changed on any disk until you choose 'Install' and confirm.",
            "",
            "Press Esc on any question to keep the value shown.",
            "Passwords are not asked here: you set them at the end of the install.",
        ])
        for _, ask in self.sections:
            ask()
        return self.summary_loop()

    def summary_loop(self) -> tuple[str, Config]:
        while True:
            options = [
                Option("Install now", INSTALL, f"WIPES {self.cfg.disk.device or '(no disk chosen)'} and installs Gentoo"),
                Option("Dry run (write the commands to plan.sh, change nothing)", DRY_RUN),
                Option("Save config and exit", SAVE),
            ]
            options += [Option(f"Change: {name}", name) for name, _ in self.sections]
            options.append(Option("Quit without saving", QUIT))
            # Default to saving, never to installing: one stray Enter must not start an install.
            choice = self.ui.select("Summary", "\n".join(self.summary_lines()), options, SAVE)
            if choice is BACK:
                continue
            if choice in (INSTALL, DRY_RUN):
                problems = self.problems()
                if problems:
                    self.ui.show("Cannot continue yet", ["Please fix:"] + [f"  - {p}" for p in problems])
                    continue
                if choice == INSTALL and not self.confirm_install():
                    continue
                return choice, self.cfg
            if choice in (SAVE, QUIT):
                return choice, self.cfg
            dict(self.sections)[choice]()

    def confirm_install(self) -> bool:
        disk = self.cfg.disk.device
        answer = self.ui.select(
            "Confirm install",
            f"Erase ALL data on {disk} and install Gentoo?\n"
            "The installer will ask you once more (type 'yes') before it wipes the disk.",
            [Option("No, go back to the summary", False), Option(f"Yes, erase {disk} and install", True)],
            False,
        )
        return answer is True

    def problems(self) -> list[str]:
        problems = self.cfg.validate()
        if not self.cfg.disk.device:
            problems.append("No target disk chosen (Change: Disk).")
        if not self.cfg.user.name:
            problems.append("No user account name (Change: User).")
        return problems

    def summary_lines(self) -> list[str]:
        c, hw = self.cfg, self.hw
        jobs, _ = render.compute_jobs(hw.threads, hw.ram_mib)
        build = "hybrid (binary packages + local builds)" if c.build.mode == "hybrid" else "source (compile everything)"
        return [
            f"Disk:      {c.disk.device or '(not chosen)'}  - WILL BE WIPED",
            f"           {self.layout_summary()}, "
            f"VM-image subvolume: {'yes' if c.disk.libvirt_subvol else 'no'}",
            f"System:    {c.system.hostname}, {c.system.timezone}, {c.system.locale}, keymap {c.system.keymap}, "
            f"{'systemd' if c.system.init == 'systemd' else 'OpenRC'}",
            f"User:      {c.user.name or '(not set)'} (member of wheel, can use sudo)",
            f"Desktop:   {self.desktop_summary()}",
            f"Build:     {build}",
            f"Kernel:    {self.kernel_summary()}",
            f"Security:  {self.security_summary()}",
            f"Hardware:  {hw.threads} threads, {hw.ram_gib} GiB RAM, GPU: {' '.join(hw.video_cards) or 'none'}"
            f" -> make -j{jobs}",
        ]

    def _accept_hardened_requirements(self) -> bool:
        """Hardened (SELinux) needs OpenRC, no desktop and source builds; offer to switch."""
        c = self.cfg
        changes = []
        if c.system.init != "openrc":
            changes.append("init system: systemd -> OpenRC (SELinux is OpenRC-only for now)")
        if c.desktop.profile != "none":
            changes.append(f"desktop: {c.desktop.profile} -> none (Hardened is for minimal and server installs)")
        if c.build.mode != "source":
            changes.append("build mode: hybrid -> source (binary packages aren't built with the hardened "
                           "compiler; the install takes several hours)")
        if not changes:
            return True
        ok = _yes_no(
            self.ui, "Security: Hardened needs changes",
            "Hardened needs these changes:\n  - " + "\n  - ".join(changes) + "\nMake them?",
            True, yes_help="Switch to Hardened", no_help="Stay on Baseline",
        )
        if ok:
            c.system.init, c.desktop.profile, c.build.mode = "openrc", "none", "source"
        return ok

    def security_summary(self) -> str:
        s = self.cfg.security
        text = "hardened: SELinux (targeted), " + s.selinux_mode + " after first-boot labelling" \
            if s.hardening == "hardened" else "baseline: AppArmor"
        return text + (", GRUB editor password" if s.grub_password else "")

    def kernel_summary(self) -> str:
        b, k = self.cfg.build, kernels.get(self.cfg.build.kernel)
        text = k.package.split("/")[1]
        if k.hardened_flag and self.cfg.security.hardening == "hardened":
            text += " with KSPP hardening options"
        if not k.dist:
            text += ", menuconfig during install" if b.kernel_menuconfig else ", starting config as-is"
        if k.builds:
            text += " (compiled during the install)"
        return text

    # -- sections ---------------------------------------------------------------
    def ask_disk(self) -> None:
        found = self.list_disks()
        usable = [d for d in found if d.usable]
        unusable = [d for d in found if not d.usable]
        if not usable:
            lines = ["No disk of at least 40 GiB was found."]
            lines += [f"  {d.path}: {d.problem}" for d in unusable]
            lines += ["", "You can still save the config and set [disk] device by hand."]
            self.ui.show("Disk", lines)
            return
        prompt = "Choose the disk to install Gentoo on. EVERYTHING ON IT WILL BE ERASED."
        if unusable:
            prompt += "\nNot shown: " + ", ".join(f"{d.path} ({d.problem})" for d in unusable)
        choice = self.ui.select("Disk", prompt, [Option(d.label(), d.path) for d in usable],
                                self.cfg.disk.device or None)
        if choice is not BACK:
            self.cfg.disk.device = choice

        d = self.cfg.disk
        layout = self.ui.select("Disk: layout", "How should the disk be set up?", [
            Option("Encrypted (recommended)", "encrypted",
                   "LUKS2 + Btrfs; one passphrase at boot protects everything if the computer is lost"),
            Option("Encrypted with LVM + swap", "encrypted-lvm",
                   "Like above, plus a swap volume so the computer can hibernate"),
            Option("Unencrypted", "unencrypted",
                   "Btrfs only, no passphrase at boot; anyone holding the disk can read it"),
        ], d.layout)
        if layout is not BACK:
            d.layout = layout
        chosen = next((x for x in usable if x.path == d.device), None)
        if d.layout == "encrypted-lvm":
            self.ask_swap(chosen.size // 1024**3 if chosen else None)
        if d.layout == "unencrypted":
            d.luks_discard = False   # no LUKS to pass TRIM through; Btrfs discards on its own

        if d.layout != "unencrypted" and chosen is not None and not chosen.rotational:
            self.cfg.disk.luks_discard = _yes_no(
                self.ui, "Disk: SSD TRIM",
                "This disk is an SSD. Pass TRIM through the encryption?\n"
                "Yes keeps the SSD fast over time, but someone holding the disk can see which "
                "blocks are in use (not their contents).",
                self.cfg.disk.luks_discard,
                yes_help="Faster SSD, small privacy trade-off",
                no_help="Most private (default)",
            )
        self.cfg.disk.libvirt_subvol = _yes_no(
            self.ui, "Disk: VM images",
            "Create a separate Btrfs subvolume for virtual machine images (/var/lib/libvirt/images)?\n"
            "It has copy-on-write turned off, which VMs need for good performance, "
            "and is left out of system snapshots.",
            self.cfg.disk.libvirt_subvol,
        )

    def ask_swap(self, disk_gib: int | None = None) -> None:
        d, ram = self.cfg.disk, max(1, -(-self.hw.ram_mib // 1024))
        limit = MAX_SWAP_GIB if disk_gib is None else max(1, min(MAX_SWAP_GIB, disk_gib - 1 - MIN_ROOT_GIB))

        def check(text: str) -> str | None:
            if not text.isdigit() or not 1 <= int(text) <= limit:
                why = "" if limit == MAX_SWAP_GIB else f" (leaves at least {MIN_ROOT_GIB} GiB for the system)"
                return f"Enter a whole number of GiB between 1 and {limit}{why}."
            return None

        v = self.ui.text(
            "Disk: swap size",
            f"Size of the swap volume in GiB. To hibernate it should be at least the RAM size ({ram} GiB).\n"
            "Compressed swap in RAM (zram) is still used first; the disk is used when that is full.",
            str(min(d.swap_gib or ram, limit)), check,
        )
        if v is not BACK:
            d.swap_gib = 0 if int(v) == ram else int(v)

    def layout_summary(self) -> str:
        d = self.cfg.disk
        if d.layout == "unencrypted":
            return "Btrfs, NOT encrypted"
        text = "LUKS2 + Btrfs" if d.layout == "encrypted" else \
            f"LUKS2 + LVM (Btrfs + {d.swap_gib or max(1, -(-self.hw.ram_mib // 1024))} GiB swap for hibernation)"
        return f"{text}, TRIM through LUKS: {'yes' if d.luks_discard else 'no'}"

    def ask_system(self) -> None:
        s = self.cfg.system
        init = self.ui.select("System: init system", "Which init system should the new system use?", [
            Option("OpenRC (recommended)", "openrc", "Gentoo's default; simple shell-based service scripts"),
            Option("systemd", "systemd", "Used by most other distributions; services, timers, logging in one"),
        ], s.init)
        if init is not BACK:
            s.init = init
        v = self.ui.text("System: hostname", "Name of this computer on the network:", s.hostname, validate_hostname)
        if v is not BACK:
            s.hostname = v
        tz = self.ask_timezone(s.timezone)
        if tz is not BACK:
            s.timezone = tz
        loc = self._choose_or_type("System: language", "System language (locale):",
                                   COMMON_LOCALES, s.locale, validate_locale)
        if loc is not BACK:
            s.locale = loc
        km = self._choose_or_type("System: keyboard", "Console keyboard layout:",
                                  COMMON_KEYMAPS, s.keymap, validate_keymap)
        if km is not BACK:
            s.keymap = km

    def _zones(self) -> list[str]:
        if not hasattr(self, "_zone_cache"):
            self._zone_cache = timezones.list_zones(self.zoneinfo)
        return self._zone_cache

    def _type_timezone(self, current: str):
        zones = self._zones()
        typed = self.ui.text(
            "System: timezone",
            "Timezone, e.g. America/Chicago or Europe/Berlin.\n"
            "Any capitalization works, and a city alone is fine if it is unique (e.g. Chicago).",
            current, lambda v: timezones.resolve(v, zones).error(v))
        if typed is BACK:
            return BACK
        return timezones.resolve(typed, zones).zone

    def ask_timezone(self, current: str):
        regions = [r for r in TZ_REGIONS if (self.zoneinfo / r).is_dir()]
        if not regions:
            return self._type_timezone(current)
        cur_region = current.split("/", 1)[0]
        options = [Option(r, r) for r in regions] + [Option("UTC", "UTC"), Option("Type it in...", OTHER)]
        region = self.ui.select("System: timezone", "Choose your region:", options,
                                cur_region if cur_region in regions else current)
        if region is BACK or region == "UTC":
            return region
        if region == OTHER:
            return self._type_timezone(current)
        prefix = region + "/"
        cities = [z[len(prefix):] for z in self._zones() if z.startswith(prefix)]
        if not cities:
            return self._type_timezone(current)
        city = self.ui.select("System: timezone", f"Choose the city/zone in {region}:",
                              [Option(c.replace("_", " "), c) for c in cities],
                              current[len(prefix):] if current.startswith(prefix) else None)
        return city if city is BACK else f"{region}/{city}"

    def _choose_or_type(self, title: str, prompt: str, common: list[str], current: str, validate):
        values = common if current in common else [current, *common]
        options = [Option(v, v) for v in values] + [Option("Type it in...", OTHER)]
        choice = self.ui.select(title, prompt, options, current)
        if choice == OTHER:
            return self.ui.text(title, prompt, current, validate)
        return choice

    def ask_user(self) -> None:
        v = self.ui.text(
            "User", "Name of your everyday user account (lowercase). It can use sudo.\n"
                    "You set its password at the end of the install.",
            self.cfg.user.name, validate_username)
        if v is not BACK:
            self.cfg.user.name = v

    def desktop_summary(self) -> str:
        dc = self.cfg.desktop
        d = desktops.get(dc.profile)
        if d is None:
            return "none (console only; add one later with ./ugi.sh profile apply)"
        extras = [name for name, on in (("Firefox", dc.browser), ("Bluetooth", dc.bluetooth),
                                        ("printing", dc.printing), ("Flatpak", dc.flatpak)) if on]
        dm = "SDDM" if d.display_manager == "sddm" else "LightDM"
        return f"{d.title} ({dm} login)" + (f" + {', '.join(extras)}" if extras else "")

    def ask_desktop(self) -> None:
        dc = self.cfg.desktop
        options = [Option("None (console only)", "none", "You can add a desktop later: ./ugi.sh profile apply <name>")]
        for d in desktops.DESKTOPS.values():
            help_text = d.description
            if d.wayland_only and "nvidia" in self.hw.video_cards:
                help_text += " Note: NVIDIA's driver is not officially supported."
            options.append(Option(d.title, d.name, help_text))
        choice = self.ui.select("Desktop", "Which desktop environment should be installed?\n"
                                "Hyprland is not offered: it left Gentoo's main repository in 2026.",
                                options, dc.profile)
        if choice is not BACK:
            dc.profile = choice
        if dc.profile == "none":
            return
        dc.browser = _yes_no(self.ui, "Desktop: browser", "Install Firefox?\n"
                             "Mozilla's prebuilt version is used, so it doesn't compile for hours.", dc.browser)
        dc.bluetooth = _yes_no(self.ui, "Desktop: Bluetooth", "Set up Bluetooth?", dc.bluetooth)
        dc.printing = _yes_no(self.ui, "Desktop: printing", "Set up printing (CUPS)?", dc.printing)
        dc.flatpak = _yes_no(self.ui, "Desktop: Flatpak",
                             "Install Flatpak with the Flathub app store?\n"
                             "Handy for apps Gentoo doesn't package; they run sandboxed.", dc.flatpak)

    def ask_build(self) -> None:
        choice = self.ui.select("Build", "How should packages be built?", [
            Option("Hybrid (recommended)", "hybrid",
                   "Official Gentoo binary packages when they match; compile the rest for this CPU"),
            Option("Source only", "source", "Compile everything locally (much slower install)"),
        ], self.cfg.build.mode)
        if choice is not BACK:
            self.cfg.build.mode = choice
        self.ask_kernel()

    def ask_kernel(self) -> None:
        b = self.cfg.build
        choice = self.ui.select("Build: kernel", "Which Linux kernel?", [
            Option(k.title, k.name, k.help) for k in kernels.KERNELS.values()
        ], b.kernel)
        if choice is not BACK:
            b.kernel = choice
        if b.kernel == "gentoo-sources":
            b.kernel_menuconfig = _yes_no(
                self.ui, "Build: kernel configuration",
                "Open the kernel configuration menu (menuconfig) during the install?\n"
                "The installer starts from the live system's kernel config and turns on what "
                "disk encryption, Btrfs, snapshots and the security settings need.",
                b.kernel_menuconfig,
                yes_help="Review or change the config before it is built",
                no_help="Build the starting config as it is (unattended)",
            )

    def ask_security(self) -> None:
        c = self.cfg
        choice = self.ui.select("Security", "Security level:", [
            Option("Baseline (recommended)", "baseline",
                   "AppArmor, firewall, kernel hardening that won't break a desktop"),
            Option("Hardened (servers, minimal installs)", "hardened",
                   "SELinux, hardened compiler, stricter kernel; OpenRC, no desktop, compiles everything"),
        ], c.security.hardening)
        if choice == "hardened" and self._accept_hardened_requirements():
            c.security.hardening = "hardened"
        elif choice == "baseline":
            c.security.hardening = "baseline"
        if c.security.hardening == "hardened":
            mode = self.ui.select("Security: SELinux mode", (
                "SELinux mode after the first boot labels every file?\n"
                "Either way, 'ugi-selinux' shows what SELinux blocked or would block."), [
                Option("Enforcing (recommended)", "enforcing", "Blocks what the policy doesn't allow"),
                Option("Permissive", "permissive", "Only logs what it would block; switch later with ugi-selinux"),
            ], c.security.selinux_mode)
            if mode is not BACK:
                c.security.selinux_mode = mode
        self.cfg.security.grub_password = _yes_no(
            self.ui, "Security: GRUB password",
            "Password-protect editing the boot menu?\n"
            "Without it, anyone at the keyboard can edit a boot entry to get a root shell. "
            "Normal boots never ask for this password, only for the disk passphrase. "
            "Booting a snapshot from the GRUB menu does ask for it.",
            self.cfg.security.grub_password,
            yes_help="Recommended for laptops and shared computers",
            no_help="Default",
        )
