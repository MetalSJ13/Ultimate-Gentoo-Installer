import tempfile
import unittest
from unittest import mock
from pathlib import Path

from ugi import cli, config, desktops, initsys
from ugi.context import MNT, Context
from ugi.hardware import Hardware
from ugi.installer import install
from ugi.runner import Runner
from ugi.state import State
from ugi.steps.stage3 import stage3_urls

from .helpers import quiet_logging


def dry(init: str, desktop: str = "none", **desk):
    cfg = config.Config()
    cfg.disk.device = "/dev/nvme0n1"
    cfg.user.name = "sj"
    cfg.system.init = init
    cfg.system.keymap = "uk"
    cfg.desktop.profile = desktop
    for k, v in desk.items():
        setattr(cfg.desktop, k, v)
    runner = Runner(MNT, dry_run=True)
    ctx = Context(cfg=cfg, hw=Hardware(threads=8, ram_mib=16384, cpu_vendor="amd", video_cards=["amdgpu", "radeonsi"]),
                  run=runner, state=State(MNT, dry_run=True), dry_run=True)
    install(ctx)
    return runner.transcript, runner.transcript_text()


class InitDefinitionTests(unittest.TestCase):
    def test_names_and_default(self):
        self.assertEqual(initsys.NAMES, ("openrc", "systemd"))
        self.assertEqual(config.Config().system.init, "openrc")
        cfg = config.Config()
        cfg.system.init = "runit"
        self.assertTrue(any("system.init" in e for e in cfg.validate()))

    def test_every_logical_service_is_mapped_for_both(self):
        names = set(initsys.OPENRC.services) | set(initsys.SYSTEMD.services)
        for init in (initsys.OPENRC, initsys.SYSTEMD):
            for name in names - {"snapper-timeline", "snapper-cleanup"}:
                self.assertIn(name, init.services, f"{init.name} lacks {name}")

    def test_enable_commands(self):
        self.assertEqual(initsys.OPENRC.enable_command("network"), ["rc-update", "add", "NetworkManager", "default"])
        self.assertEqual(initsys.SYSTEMD.enable_command("network"), ["systemctl", "enable", "NetworkManager.service"])
        self.assertIsNone(initsys.SYSTEMD.enable_command("logind"))
        self.assertIsNone(initsys.OPENRC.enable_command("snapper-timeline"))
        self.assertEqual(initsys.SYSTEMD.service_file("firewall"), "/usr/lib/systemd/system/ufw.service")
        self.assertEqual(initsys.OPENRC.service_file("firewall"), "/etc/init.d/ufw")

    def test_stage3_urls(self):
        base, index, pattern = stage3_urls("desktop-systemd")
        self.assertTrue(base.endswith("/current-stage3-amd64-desktop-systemd"))
        self.assertEqual(index, "latest-stage3-amd64-desktop-systemd.txt")
        self.assertTrue(pattern.search("stage3-amd64-desktop-systemd-20261201T170000Z.tar.xz"))
        self.assertFalse(pattern.search("stage3-amd64-desktop-openrc-20261201T170000Z.tar.xz"))


class SystemdInstallTests(unittest.TestCase):
    def setUp(self):
        quiet_logging()

    def test_base_install(self):
        lines, text = dry("systemd")
        self.assertIn("current-stage3-amd64-desktop-systemd/latest-stage3-amd64-desktop-systemd.txt", text)
        self.assertIn("in_chroot eselect profile set default/linux/amd64/23.0/desktop/systemd", text)
        self.assertIn("sys-apps/zram-generator", text)
        self.assertIn("cat > /mnt/gentoo/etc/systemd/zram-generator.conf", text)
        self.assertIn("cat > /mnt/gentoo/etc/vconsole.conf", text)
        self.assertIn("KEYMAP=uk", text)
        self.assertIn("in_chroot systemd-machine-id-setup", text)
        self.assertIn("in_chroot systemctl preset-all --preset-mode=enable-only", text)
        for unit in ("apparmor.service", "NetworkManager.service", "systemd-timesyncd.service", "ufw.service",
                     "grub-btrfsd.service", "snapper-timeline.timer", "snapper-cleanup.timer"):
            self.assertIn(f"in_chroot systemctl enable {unit}", text)
        # nothing OpenRC-specific installed or enabled. (The live CD may sync its clock
        # with chronyd before installing; that's the live system, not the new one.)
        for needle in ("rc-update", "sys-process/cronie", "net-misc/chrony", "sys-block/zram-init", "elogind",
                       "/etc/cron.hourly", "display-manager-init"):
            self.assertNotIn(needle, text)
        # machine ID before enabling services, all before the password prompts
        self.assertLess(lines.index("in_chroot systemd-machine-id-setup"),
                        lines.index("in_chroot systemctl enable NetworkManager.service"))
        self.assertLess(lines.index("in_chroot systemctl enable NetworkManager.service"),
                        lines.index("in_chroot passwd root || true"))

    def test_kde_on_systemd(self):
        _, text = dry("systemd", "kde")
        self.assertIn("eselect profile set default/linux/amd64/23.0/desktop/plasma/systemd", text)
        self.assertIn("in_chroot systemctl enable sddm.service", text)
        self.assertIn("systemctl --global enable pipewire.socket pipewire-pulse.socket", text)
        self.assertIn("systemctl --global --force enable wireplumber.service", text)
        self.assertNotIn("/etc/conf.d/display-manager", text)
        self.assertNotIn("display-manager-init", text)

    def test_sway_on_systemd_has_no_openrc_launcher(self):
        _, text = dry("systemd", "sway", printing=True)
        self.assertIn("systemctl enable lightdm.service", text)
        self.assertIn("systemctl enable cups.service", text)
        self.assertNotIn("exec gentoo-pipewire-launcher", text)
        self.assertIn("PipeWire starts through systemd user units", text)
        self.assertNotIn("exec gentoo-pipewire-launcher", desktops.sway_conf("us", systemd=True))
        self.assertIn("exec gentoo-pipewire-launcher", desktops.sway_conf("us", systemd=False))

    def test_openrc_unchanged(self):
        _, text = dry("openrc", "kde")
        self.assertIn("current-stage3-amd64-desktop-openrc", text)
        self.assertIn("eselect profile set default/linux/amd64/23.0/desktop/plasma\n", text)
        self.assertIn("in_chroot rc-update add display-manager default", text)
        self.assertIn("gui-libs/display-manager-init", text)
        self.assertIn("/etc/cron.hourly/ugi-snapper-timeline", text)
        self.assertNotIn("systemctl", text)
        self.assertNotIn("vconsole.conf", text)


class ProfileApplyOnSystemdTests(unittest.TestCase):
    def test_apply_uses_systemd_units(self):
        quiet_logging()
        with tempfile.TemporaryDirectory() as d, mock.patch.object(cli, "_installed_init", return_value="systemd"):
            script = Path(d) / "plan.sh"
            self.assertEqual(cli.main(["profile", "apply", "kde", "--dry-run", "--script", str(script)]), 0)
            text = script.read_text()
        self.assertIn("eselect profile set default/linux/amd64/23.0/desktop/plasma/systemd", text)
        self.assertIn("systemctl enable sddm.service", text)
        self.assertNotIn("rc-update", text)


class InstalledInitDetectionTests(unittest.TestCase):
    def test_detect(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self.assertEqual(cli._installed_init(root), "openrc")
            (root / "run/systemd/system").mkdir(parents=True)
            self.assertEqual(cli._installed_init(root), "systemd")


if __name__ == "__main__":
    unittest.main()
