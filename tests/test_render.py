import unittest

from ugi import config, render
from ugi.hardware import Hardware
from ugi.runner import set_kv_text


def hw(**kw):
    base = dict(threads=24, ram_mib=64 * 1024, cpu_vendor="intel", video_cards=["intel", "nvidia"])
    base.update(kw)
    return Hardware(**base)


class JobsTests(unittest.TestCase):
    def test_compute_jobs(self):
        self.assertEqual(render.compute_jobs(24, 64 * 1024), (24, 2))   # i9, 64 GiB
        self.assertEqual(render.compute_jobs(8, 12 * 1024), (6, 1))     # RAM-limited VM
        self.assertEqual(render.compute_jobs(2, 1024), (1, 1))          # tiny VM
        self.assertEqual(render.compute_jobs(32, 16 * 1024), (8, 2))


class MakeConfTests(unittest.TestCase):
    def test_hybrid(self):
        text = render.make_conf(config.Config(), hw())
        self.assertIn('COMMON_FLAGS="-O2 -pipe -march=native"', text)
        self.assertIn('MAKEOPTS="-j24 -l24"', text)
        self.assertIn("getbinpkg", text)
        self.assertIn('VIDEO_CARDS="intel nvidia"', text)
        self.assertNotIn("clang", text)
        self.assertNotIn("ccache", text)

    def test_source(self):
        cfg = config.Config()
        cfg.build.mode = "source"
        self.assertNotIn("getbinpkg", render.make_conf(cfg, hw()))

    def test_binrepos(self):
        self.assertIn("/23.0/x86-64-v3/", render.binrepos_conf("x86-64-v3"))


class BootRenderTests(unittest.TestCase):
    def test_cmdline_baseline(self):
        linux, default = render.kernel_cmdline(config.Config(), "abc")
        self.assertIn("rd.luks.uuid=abc", linux)
        self.assertIn("lsm=landlock,lockdown,yama,integrity,apparmor,bpf", linux)
        self.assertNotIn("allow-discards", linux)
        self.assertNotIn("init_on_free", default)
        self.assertNotIn("pti=on", default)

    def test_cmdline_hardened_discard(self):
        cfg = config.Config()
        cfg.security.hardening = "hardened"
        cfg.disk.luks_discard = True
        linux, default = render.kernel_cmdline(cfg, "abc")
        self.assertIn("rd.luks.allow-discards", linux)
        self.assertIn("init_on_free=1", default)

    def test_fstab(self):
        text = render.fstab("R", "E", "compress=zstd:3,noatime", libvirt=False, portage_uid="250", portage_gid="250")
        self.assertIn("UUID=R  /  btrfs  subvol=@,", text)
        self.assertIn("/.snapshots", text)
        self.assertIn("UUID=E  /boot  vfat", text)
        self.assertNotIn("libvirt", text)
        self.assertIn("libvirt", render.fstab("R", "E", "o", True, "250", "250"))

    def test_crypttab(self):
        self.assertEqual(render.crypttab("root", "U", False), "root UUID=U none luks\n")
        self.assertIn("luks,discard", render.crypttab("root", "U", True))

    def test_data_files_present(self):
        for name in ("sysctl-baseline.conf", "sysctl-hardened.conf", "dracut.conf",
                     "networkmanager.conf", "sudoers", "notmpfs.package.env", "ugi-emerge",
                     "ugi-rollback", "cron-snapper-hourly", "cron-snapper-daily",
                     "profile-snapshot-notice.sh", "dracut-snapshot-overlay/module-setup.sh",
                     "dracut-snapshot-overlay/ugi-snapshot-overlay.sh"):
            self.assertTrue(render.data_file(name).strip(), name)
        self.assertIn("kernel.yama.ptrace_scope", render.data_file("sysctl-baseline.conf"))
        self.assertNotIn("panic_on_oops", render.data_file("sysctl-baseline.conf"))


class SetKvTests(unittest.TestCase):
    def test_uncomments_existing(self):
        out = set_kv_text('A="1"\n#GRUB_CMDLINE_LINUX=""\n', "GRUB_CMDLINE_LINUX", "x y")
        self.assertEqual(out, 'A="1"\nGRUB_CMDLINE_LINUX="x y"\n')

    def test_appends_missing(self):
        self.assertEqual(set_kv_text("", "K", "v"), 'K="v"\n')

    def test_no_quote(self):
        self.assertEqual(set_kv_text("ENABLED=no\n", "ENABLED", "yes", quote=False), "ENABLED=yes\n")

    def test_does_not_touch_prefix_keys(self):
        out = set_kv_text('GRUB_CMDLINE_LINUX_DEFAULT="q"\n', "GRUB_CMDLINE_LINUX", "x")
        self.assertIn('GRUB_CMDLINE_LINUX_DEFAULT="q"', out)
        self.assertIn('GRUB_CMDLINE_LINUX="x"', out)


if __name__ == "__main__":
    unittest.main()
