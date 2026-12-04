import subprocess
import unittest

from ugi import config
from ugi.context import MNT, Context
from ugi.hardware import Hardware
from ugi.installer import PLAN, install
from ugi.runner import Runner
from ugi.state import State

from .helpers import quiet_logging


def dry_ctx(**cfg_changes):
    cfg = config.Config()
    cfg.disk.device = "/dev/nvme0n1"
    cfg.user.name = "sj"
    for path, value in cfg_changes.items():
        section, key = path.split("__")
        setattr(getattr(cfg, section), key, value)
    hw = Hardware(threads=24, ram_mib=64 * 1024, cpu_vendor="intel",
                  video_cards=["intel", "nvidia"], binhost_level="x86-64-v3")
    runner = Runner(MNT, dry_run=True)
    return Context(cfg=cfg, hw=hw, run=runner, state=State(MNT, dry_run=True), dry_run=True)


def index_of(lines, needle):
    for i, line in enumerate(lines):
        if needle in line:
            return i
    raise AssertionError(f"{needle!r} not in transcript")


class DryRunTests(unittest.TestCase):
    def setUp(self):
        quiet_logging()

    def test_full_install_order(self):
        ctx = dry_ctx()
        install(ctx)
        lines = ctx.run.transcript
        order = [
            "wipefs -af /dev/nvme0n1",
            "cryptsetup luksFormat",
            "mkfs.btrfs",
            "gpg --batch --verify",
            "tar xpf",
            "cat > /mnt/gentoo/etc/portage/make.conf",
            "in_chroot emerge-webrsync",
            "in_chroot emerge --update --deep --newuse @world",
            "in_chroot emerge --noreplace app-admin/sudo",
            "app-backup/grub-btrfs",
            "cat > /mnt/gentoo/etc/fstab",
            "sys-kernel/gentoo-kernel-bin",
            "in_chroot emerge --noreplace x11-drivers/nvidia-drivers",  # after the kernel
            "snapper --no-dbus -c root create-config /",
            "in_chroot grub-install",
            "in_chroot grub-mkconfig",
            "rc-update add NetworkManager default",
            "passwd root",
            "useradd",
            "umount -R /mnt/gentoo",
        ]
        positions = [index_of(lines, n) for n in order]
        self.assertEqual(positions, sorted(positions), "steps out of order")

    def test_no_known_bad_commands(self):
        ctx = dry_ctx()
        install(ctx)
        text = ctx.run.transcript_text()
        self.assertNotIn("ufw enable", text)      # would touch the live system's firewall
        self.assertNotIn("CC=\"clang\"", text)
        self.assertNotIn("GRUB_ENABLE_CRYPTODISK=y", text)
        self.assertNotIn("pti=on", text)

    def test_all_steps_marked(self):
        ctx = dry_ctx()
        install(ctx)
        for step in PLAN:
            self.assertTrue(ctx.state.done(step.name), step.name)

    def test_resume_skips_completed_steps(self):
        ctx = dry_ctx()
        for step in PLAN[:6]:          # pretend stage3 ... @world finished earlier
            ctx.state.mark(step.name)
        install(ctx)
        text = ctx.run.transcript_text()
        self.assertNotIn("tar xpf", text)
        self.assertNotIn("in_chroot emerge --update --deep --newuse @world", text)
        self.assertIn("app-admin/sudo", text)

    def test_sudoers_dir_created_before_rule(self):
        ctx = dry_ctx()
        install(ctx)
        lines = ctx.run.transcript
        mkdir = index_of(lines, "in_chroot install -d -m 0750 /etc/sudoers.d")
        check = index_of(lines, "in_chroot visudo -cf /root/ugi-sudoers.tmp")
        place = index_of(lines, "in_chroot install -m 0440 /root/ugi-sudoers.tmp /etc/sudoers.d/10-ugi")
        self.assertLess(mkdir, check)
        self.assertLess(check, place)

    def test_snapshot_tools_installed(self):
        ctx = dry_ctx()
        install(ctx)
        lines = ctx.run.transcript
        text = ctx.run.transcript_text()
        module = index_of(lines, "cat > /mnt/gentoo/usr/lib/dracut/modules.d/90ugi-snapshot-overlay/ugi-snapshot-overlay.sh")
        conf = index_of(lines, "cat > /mnt/gentoo/etc/dracut.conf.d/10-ugi.conf")
        kernel = index_of(lines, "in_chroot emerge --noreplace sys-kernel/gentoo-kernel-bin")
        self.assertLess(module, kernel, "dracut module must exist before the first initramfs is built")
        self.assertLess(conf, kernel)
        self.assertIn("ugi-snapshot-overlay", lines[conf])
        for path in ("/usr/local/sbin/ugi-rollback", "/etc/cron.hourly/ugi-snapper-timeline",
                     "/etc/cron.daily/ugi-snapper-cleanup", "/etc/profile.d/ugi-snapshot-notice.sh"):
            self.assertIn(f"cat > /mnt/gentoo{path} ", text)
        self.assertIn("chmod 755 /mnt/gentoo/usr/local/sbin/ugi-rollback", text)

    def test_hardened_and_discard(self):
        ctx = dry_ctx(security__hardening="hardened", disk__luks_discard=True)
        install(ctx)
        text = ctx.run.transcript_text()
        self.assertIn("91-ugi-hardened.conf", text)
        self.assertIn("rd.luks.allow-discards", text)
        self.assertIn("--allow-discards --persistent", text)

    def test_source_mode_has_no_binhost(self):
        ctx = dry_ctx(build__mode="source")
        install(ctx)
        text = ctx.run.transcript_text()
        self.assertNotIn("gentoobinhost.conf", text)
        self.assertNotIn("getuto", text)

    def test_transcript_is_valid_shell(self):
        ctx = dry_ctx()
        install(ctx)
        result = subprocess.run(["bash", "-n"], input=ctx.run.transcript_text(), text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
