import re
import tempfile
from unittest import mock
import unittest
from pathlib import Path

from ugi import cli, config, desktops
from ugi.context import MNT, Context
from ugi.hardware import Hardware
from ugi.installer import install
from ugi.runner import Runner
from ugi.state import State

from .helpers import quiet_logging

ATOM = re.compile(r"^[a-z0-9-]+/[A-Za-z0-9_+-]+$")


class ProfileDefinitionTests(unittest.TestCase):
    def test_offered_desktops(self):
        self.assertEqual(desktops.NAMES, ("kde", "xfce", "mate", "sway"))
        self.assertEqual(desktops.CHOICES[0], "none")
        self.assertNotIn("hyprland", desktops.NAMES)

    def test_definitions_are_consistent(self):
        for d in desktops.DESKTOPS.values():
            with self.subTest(d.name):
                self.assertIn(d.display_manager, ("sddm", "lightdm"))
                if d.display_manager == "lightdm":
                    self.assertTrue(d.session)
                    self.assertIn("x11-misc/lightdm", d.packages)
                self.assertTrue(d.portage_profile.startswith("default/linux/amd64/23.0/desktop"))
                for pkg in d.packages + d.optional:
                    self.assertRegex(pkg, ATOM)
                for line in d.package_use:
                    self.assertRegex(line.split()[0], ATOM)
        self.assertTrue(desktops.DESKTOPS["kde"].portage_profile.endswith("/plasma"))
        for pkg in desktops.COMMON_PACKAGES:
            self.assertRegex(pkg, ATOM)

    def test_package_sets(self):
        kde, sway = desktops.DESKTOPS["kde"], desktops.DESKTOPS["sway"]
        req, opt = desktops.package_sets(kde, browser=True, bluetooth=True, printing=False, flatpak=False)
        self.assertIn("www-client/firefox-bin", req)
        self.assertIn("net-wireless/bluez", req)
        self.assertNotIn("net-wireless/blueman", req + opt)      # KDE has bluedevil
        self.assertNotIn("gnome-extra/nm-applet", req)          # KDE has plasma-nm
        req, opt = desktops.package_sets(sway, browser=False, bluetooth=True, printing=True, flatpak=True)
        self.assertNotIn("www-client/firefox-bin", req)
        self.assertIn("gnome-extra/nm-applet", req)
        self.assertIn("net-wireless/blueman", opt)
        self.assertIn("net-print/cups", req)
        self.assertIn("sys-apps/flatpak", req)
        self.assertEqual(len(req), len(set(req)))

    def test_use_lines(self):
        lines = desktops.package_use_lines(desktops.DESKTOPS["sway"], bluetooth=False, printing=True)
        self.assertIn("media-video/pipewire sound-server", lines)
        self.assertIn("gui-wm/sway tray wallpapers", lines)
        self.assertIn("*/* cups", lines)
        self.assertNotIn("*/* bluetooth", lines)

    def test_xkb_mapping(self):
        self.assertEqual(desktops.xkb_layout("us"), ("us", ""))
        self.assertEqual(desktops.xkb_layout("uk"), ("gb", ""))
        self.assertEqual(desktops.xkb_layout("de-latin1"), ("de", ""))
        self.assertEqual(desktops.xkb_layout("br-abnt2"), ("br", ""))
        self.assertEqual(desktops.xkb_layout("dvorak"), ("us", "dvorak"))
        self.assertIn('Option "XkbVariant" "dvorak"', desktops.x11_keyboard_conf("dvorak"))
        self.assertIn("xkb_layout gb", desktops.sway_conf("uk"))
        self.assertIn("gentoo-pipewire-launcher", desktops.sway_conf("us"))

    def test_config_validation(self):
        cfg = config.Config()
        cfg.desktop.profile = "hyprland"
        self.assertTrue(any("desktop.profile" in e for e in cfg.validate()))
        cfg.desktop.profile = "sway"
        self.assertEqual(cfg.validate(), [])


def dry_install(profile, **extras):
    cfg = config.Config()
    cfg.disk.device = "/dev/nvme0n1"
    cfg.user.name = "sj"
    cfg.system.keymap = "de-latin1"
    cfg.desktop.profile = profile
    for k, v in extras.items():
        setattr(cfg.desktop, k, v)
    hw = Hardware(threads=24, ram_mib=64 * 1024, cpu_vendor="intel", video_cards=["intel"],
                  binhost_level="x86-64-v3")
    runner = Runner(MNT, dry_run=True)
    ctx = Context(cfg=cfg, hw=hw, run=runner, state=State(MNT, dry_run=True), dry_run=True)
    install(ctx)
    return runner.transcript, runner.transcript_text()


def pos(lines, needle):
    for i, line in enumerate(lines):
        if needle in line:
            return i
    raise AssertionError(f"{needle!r} not found")


class DesktopInstallTests(unittest.TestCase):
    def setUp(self):
        quiet_logging()

    def test_kde(self):
        lines, text = dry_install("kde")
        order = [
            "in_chroot eselect profile set default/linux/amd64/23.0/desktop/plasma",
            "in_chroot emerge --noreplace gui-libs/display-manager-init",
            "set_kv /mnt/gentoo/etc/conf.d/display-manager DISPLAYMANAGER sddm",
            "in_chroot rc-update add display-manager default",
            "in_chroot passwd root",                 # desktop finishes before the password prompts
        ]
        positions = [pos(lines, n) for n in order]
        self.assertEqual(positions, sorted(positions))
        self.assertGreater(pos(lines, "desktop/plasma"), pos(lines, "rc-update add NetworkManager"))
        self.assertIn("kde-plasma/plasma-meta", text)
        self.assertIn("www-client/firefox-bin", text)
        self.assertIn("rc-update add bluetooth default", text)
        self.assertNotIn("lightdm", text)
        self.assertIn('Option "XkbLayout" "de"', text)

    def test_sway_and_extras(self):
        lines, text = dry_install("sway", printing=True, flatpak=True, browser=False)
        self.assertIn("user-session=sway", text)
        self.assertIn("cat > /mnt/gentoo/etc/sway/config.d/50-ugi.conf", text)
        self.assertIn("input type:keyboard xkb_layout de", text)
        self.assertIn("gui-wm/sway tray wallpapers", text)
        self.assertIn("flatpak remote-add --if-not-exists flathub", text)
        self.assertIn("rc-update add cupsd default", text)
        self.assertNotIn("firefox-bin", text)
        self.assertIn("useradd -m -s /bin/bash -G users,wheel,audio,video,input,usb,lpadmin sj", text)

    def test_xfce_and_mate_sessions(self):
        for name in ("xfce", "mate"):
            _, text = dry_install(name)
            self.assertIn(f"user-session={name}", text)
            self.assertIn("DISPLAYMANAGER lightdm", text)

    def test_no_desktop(self):
        _, text = dry_install("none")
        for needle in ("display-manager", "lightdm", "sddm", "firefox-bin", "20-ugi-desktop"):
            self.assertNotIn(needle, text)


class ProfileCommandTests(unittest.TestCase):
    def setUp(self):
        quiet_logging()

    def test_apply_dry_run_runs_on_this_system(self):
        # The dry run describes *this* machine; pin its init so the test doesn't depend
        # on whether the test runner itself runs systemd (GitHub's does).
        with tempfile.TemporaryDirectory() as d, mock.patch.object(cli, "_installed_init", return_value="openrc"):
            script = Path(d) / "plan.sh"
            rc = cli.main(["profile", "apply", "xfce", "--dry-run", "--script", str(script), "--printing"])
            self.assertEqual(rc, 0)
            text = script.read_text()
        self.assertNotIn("in_chroot", text.split("ensure_line()")[1])   # no chroot after the preamble
        self.assertIn("\neselect profile set default/linux/amd64/23.0/desktop\n", text)
        self.assertIn("cat > /etc/lightdm/lightdm.conf.d/50-ugi.conf", text)
        self.assertIn("xfce-base/xfce4-meta", text)
        self.assertIn("rc-update add cupsd default", text)
        self.assertNotIn("/mnt/gentoo", text.split("ensure_line()")[1])

    def test_unknown_desktop(self):
        self.assertEqual(cli.main(["profile", "apply", "hyprland", "--dry-run"]), 1)

    def test_live_system_detection(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "cmdline"
            p.write_text("BOOT_IMAGE=/boot/gentoo root=live:CDLABEL=ISOIMAGE rd.live.image\n")
            self.assertTrue(cli._is_live_system(p))
            p.write_text("initrd=/boot/gentoo.igz cdroot dokeymap\n")
            self.assertTrue(cli._is_live_system(p))
            p.write_text("BOOT_IMAGE=/vmlinuz root=UUID=x ro rootflags=subvol=@\n")
            self.assertFalse(cli._is_live_system(p))

    def test_installed_keymap(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "etc/conf.d").mkdir(parents=True)
            (root / "etc/conf.d/keymaps").write_text('# comment\nkeymap="uk"\nwindowkeys="YES"\n')
            self.assertEqual(cli._installed_keymap(root), "uk")
            self.assertEqual(cli._installed_keymap(root / "missing"), "us")


if __name__ == "__main__":
    unittest.main()
