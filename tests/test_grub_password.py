import unittest

from ugi import config
from ugi.context import MNT, Context
from ugi.hardware import Hardware
from ugi.installer import install
from ugi.runner import Runner
from ugi.state import State
from ugi.steps import grub_password as gp

from .helpers import quiet_logging

GOOD_CFG = """\
### BEGIN /etc/grub.d/00_header ###
if [ x"${feature_menuentry_id}" = xy ]; then
  menuentry_id_option="--id"
fi
### BEGIN /etc/grub.d/01_ugi_password ###
set superusers="root"
password_pbkdf2 root grub.pbkdf2.sha512.600000.ABC.DEF
### BEGIN /etc/grub.d/04_ugi_unrestricted ###
menuentry_id_option="--unrestricted $menuentry_id_option"
### BEGIN /etc/grub.d/10_linux ###
menuentry 'Gentoo GNU/Linux' --class gentoo --class gnu-linux --class gnu --class os $menuentry_id_option 'gnulinux-simple-x' {
\tlinux /vmlinuz-6.18.65-gentoo-dist root=UUID=x ro
}
menuentry 'Gentoo GNU/Linux, with Linux 6.18.65-gentoo-dist' --class gentoo --class gnu-linux $menuentry_id_option 'gnulinux-6.18.65-advanced-x' {
\tlinux /vmlinuz-6.18.65-gentoo-dist root=UUID=x ro
}
### BEGIN /etc/grub.d/41_snapshots-btrfs ###
"""
BTRFS_CFG = """\
submenu 'Gentoo snapshots' {
    menuentry 'snapshot 1' --class snapshots {
    }
}
"""


class ConfigCheckTests(unittest.TestCase):
    def test_good_config_passes(self):
        self.assertEqual(gp.config_problems([GOOD_CFG, BTRFS_CFG]), [])

    def test_unrestricted_submenu_is_rejected(self):
        # The 10_linux "Advanced options" submenu uses $menuentry_id_option too;
        # unrestricted, anyone could edit its entries.
        bad = GOOD_CFG + "submenu 'Advanced options for Gentoo' $menuentry_id_option 'gnulinux-advanced-x' {\n}\n"
        problems = gp.config_problems([bad])
        self.assertTrue(any("submenu would be unprotected" in p for p in problems))
        bad2 = BTRFS_CFG.replace("submenu 'Gentoo snapshots' {", "submenu 'Gentoo snapshots' --unrestricted {")
        self.assertTrue(gp.config_problems([GOOD_CFG, bad2]))

    def test_entry_without_variable_would_need_password(self):
        bad = GOOD_CFG + "menuentry 'Custom' --class os {\n}\n"
        problems = gp.config_problems([bad])
        self.assertTrue(any("would ask for the GRUB password" in p for p in problems))

    def test_missing_pieces(self):
        self.assertTrue(any("superuser" in p for p in gp.config_problems(["menuentry 'x' $menuentry_id_option {"])))
        self.assertTrue(any("--unrestricted" in p for p in gp.config_problems(['set superusers="root"'])))

    def test_parse_hash(self):
        out = "Enter password: \nReenter password: \nPBKDF2 hash of your password is grub.pbkdf2.sha512.600000.AB.CD\n"
        self.assertEqual(gp.parse_hash(out), "grub.pbkdf2.sha512.600000.AB.CD")
        self.assertIsNone(gp.parse_hash("error: passwords don't match"))

    def test_scripts(self):
        self.assertIn('set superusers="root"', gp.password_script("grub.pbkdf2.X"))
        self.assertIn("password_pbkdf2 root grub.pbkdf2.X", gp.password_script("grub.pbkdf2.X"))
        self.assertIn('menuentry_id_option="--unrestricted $menuentry_id_option"', gp.UNRESTRICT_SCRIPT_TEXT)


def dry(grub_password: bool):
    cfg = config.Config()
    cfg.disk.device = "/dev/sda"
    cfg.user.name = "sj"
    cfg.security.grub_password = grub_password
    runner = Runner(MNT, dry_run=True)
    ctx = Context(cfg=cfg, hw=Hardware(threads=4, ram_mib=8192, cpu_vendor="amd"), run=runner,
                  state=State(MNT, dry_run=True), dry_run=True)
    install(ctx)
    return runner.transcript


class DryRunTests(unittest.TestCase):
    def setUp(self):
        quiet_logging()

    def test_enabled(self):
        lines = dry(True)
        text = "\n".join(lines)
        idx = {needle: next(i for i, l in enumerate(lines) if needle in l) for needle in (
            "in_chroot passwd root",
            "# GRUB password: hashed with grub-mkpasswd-pbkdf2",
            "cat > /mnt/gentoo/etc/grub.d/01_ugi_password",
            "cat > /mnt/gentoo/etc/grub.d/04_ugi_unrestricted",
            "GRUB_DISABLE_SUBMENU y",
        )}
        self.assertLess(idx["in_chroot passwd root"], idx["# GRUB password: hashed with grub-mkpasswd-pbkdf2"])
        self.assertLess(idx["# GRUB password: hashed with grub-mkpasswd-pbkdf2"],
                        idx["cat > /mnt/gentoo/etc/grub.d/01_ugi_password"])
        self.assertIn("chmod 700 /mnt/gentoo/etc/grub.d/01_ugi_password", text)
        self.assertGreater(text.rindex("in_chroot grub-mkconfig"), idx["GRUB_DISABLE_SUBMENU y"])
        self.assertNotIn("GRUB_BTRFS_DISABLE_PROTECTION_SUBMENU", text)

    def test_disabled_by_default(self):
        text = "\n".join(dry(False))
        self.assertNotIn("01_ugi_password", text)
        self.assertNotIn("GRUB_DISABLE_SUBMENU", text)

    def test_default_config_is_off(self):
        self.assertFalse(config.Config().security.grub_password)


if __name__ == "__main__":
    unittest.main()
