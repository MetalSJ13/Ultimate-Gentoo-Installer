"""Kernel choice: three distribution kernels and a manual gentoo-sources build."""

import unittest

from ugi import config, kernels, render, wizard
from ugi.installer import install

from .helpers import quiet_logging
from .test_dryrun import dry_ctx
from .test_wizard import FULL_PASS, HW, ScriptedUI


def transcript(**changes) -> str:
    quiet_logging()
    ctx = dry_ctx(**changes)
    install(ctx)
    return "\n".join(ctx.run.transcript)


def file_body(text: str, path: str) -> str:
    start = text.index(f"cat > /mnt/gentoo{path} <<'UGI_EOF'\n") + len(f"cat > /mnt/gentoo{path} <<'UGI_EOF'\n")
    return text[start:text.index("UGI_EOF", start)]


class DistKernelTests(unittest.TestCase):
    def test_default_is_prebuilt(self):
        self.assertEqual(config.Config().build.kernel, "gentoo-kernel-bin")
        t = transcript()
        self.assertIn("in_chroot emerge --noreplace sys-kernel/gentoo-kernel-bin", t)
        mask = file_body(t, "/etc/portage/package.mask/ugi-kernel")
        self.assertIn("sys-kernel/gentoo-kernel\n", mask)
        self.assertIn("sys-kernel/vanilla-kernel", mask)
        self.assertNotIn("sys-kernel/gentoo-kernel-bin", mask)
        self.assertNotIn("package.use/ugi-kernel", t)
        self.assertIn('USE="dist-kernel ', t)

    def test_mask_written_before_world_update(self):
        t = transcript(build__kernel="gentoo-kernel")
        self.assertLess(t.index("package.mask/ugi-kernel"), t.index("emerge --update --deep --newuse @world"))

    def test_gentoo_kernel_hardened_only_with_hardened_tier(self):
        self.assertNotIn("package.use/ugi-kernel", transcript(build__kernel="gentoo-kernel"))
        t = transcript(build__kernel="gentoo-kernel", security__hardening="hardened")
        self.assertEqual(file_body(t, "/etc/portage/package.use/ugi-kernel"), "sys-kernel/gentoo-kernel hardened\n")
        self.assertIn("in_chroot emerge --noreplace sys-kernel/gentoo-kernel\n", t + "\n")
        self.assertIn("sys-kernel/gentoo-kernel-bin", file_body(t, "/etc/portage/package.mask/ugi-kernel"))

    def test_vanilla_accepts_testing_keyword(self):
        t = transcript(build__kernel="vanilla-kernel")
        self.assertEqual(file_body(t, "/etc/portage/package.accept_keywords/ugi-kernel"),
                         "sys-kernel/vanilla-kernel ~amd64\n")
        self.assertIn("in_chroot emerge --noreplace sys-kernel/vanilla-kernel", t)


class ManualKernelTests(unittest.TestCase):
    def setUp(self):
        self.t = transcript(build__kernel="gentoo-sources")

    def test_no_dist_kernel(self):
        t = self.t
        self.assertNotIn("dist-kernel", file_body(t, "/etc/portage/make.conf"))
        mask = file_body(t, "/etc/portage/package.mask/ugi-kernel")
        for pkg in kernels.DIST_PACKAGES:
            self.assertIn(pkg, mask)
        self.assertEqual(file_body(t, "/etc/portage/package.use/ugi-kernel"), "sys-kernel/gentoo-sources symlink\n")

    def test_build_sequence(self):
        t = self.t
        order = [
            "in_chroot emerge --noreplace sys-kernel/gentoo-sources",
            "zcat /proc/config.gz > /mnt/gentoo/usr/src/linux/.config",
            "make defconfig",
            "scripts/config --enable BLK_DEV_DM --enable DM_CRYPT",
            "make olddefconfig",
            "in_chroot make -C /usr/src/linux menuconfig",
            "in_chroot make -C /usr/src/linux -j24",
            "in_chroot make -C /usr/src/linux modules_install",
            "in_chroot make -C /usr/src/linux install",
            "emerge --noreplace x11-drivers/nvidia-drivers",   # out-of-tree modules after the kernel
        ]
        positions = [t.index(n) for n in order]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("dev-util/pahole", t.split("emerge --noreplace sys-kernel/gentoo-sources", 1)[1].splitlines()[0])
        for opt in ("BTRFS_FS", "OVERLAY_FS", "SECURITY_APPARMOR", "EFI_STUB", "ZRAM"):
            self.assertIn(f"--enable {opt}", t)

    def test_unattended_skips_menuconfig(self):
        t = transcript(build__kernel="gentoo-sources", build__kernel_menuconfig=False)
        self.assertNotIn("menuconfig", t)
        self.assertIn("in_chroot make -C /usr/src/linux -j24", t)


class KernelConfigTests(unittest.TestCase):
    def test_validation(self):
        cfg = config.Config()
        cfg.build.kernel = "linux-zen"
        self.assertIn("build.kernel", "\n".join(cfg.validate()))

    def test_example_lists_every_kernel(self):
        for name in kernels.NAMES:
            self.assertIn(f'"{name}"', config.EXAMPLE)

    def test_make_conf_use(self):
        cfg = config.Config()
        self.assertIn('USE="dist-kernel ', render.make_conf(cfg, HW))
        cfg.build.kernel = "gentoo-sources"
        self.assertIn('USE="cryptsetup ', render.make_conf(cfg, HW))


class KernelWizardTests(unittest.TestCase):
    def _wiz(self, answers):
        import tempfile
        from pathlib import Path
        from ugi.disks import Disk
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        for tz in ("Europe/Berlin",):
            (Path(d.name) / tz).parent.mkdir(parents=True, exist_ok=True)
            (Path(d.name) / tz).write_text("")
        ui = ScriptedUI(answers)
        w = wizard.Wizard(ui, config.Config(), HW, zoneinfo=Path(d.name),
                          list_disks=lambda: [Disk("/dev/nvme0n1", 1000 * 1024**3, "SSD", rotational=False)])
        return w, ui

    def test_manual_kernel_asks_about_menuconfig(self):
        answers = FULL_PASS[:13] + ["gentoo-sources", False] + FULL_PASS[14:] + [wizard.SAVE]
        w, ui = self._wiz(answers)
        action, cfg = w.run()
        self.assertEqual(cfg.build.kernel, "gentoo-sources")
        self.assertFalse(cfg.build.kernel_menuconfig)
        self.assertIn("Build: kernel configuration", [t for _, t in ui.asked])
        self.assertIn("gentoo-sources, starting config as-is (compiled during the install)",
                      "\n".join(w.summary_lines()))

    def test_hardened_gentoo_kernel_summary(self):
        answers = FULL_PASS[:13] + ["gentoo-kernel"] + FULL_PASS[14:] + [wizard.SAVE]
        w, ui = self._wiz(answers)
        w.run()
        self.assertIn("gentoo-kernel with KSPP hardening options", "\n".join(w.summary_lines()))
        self.assertNotIn("Build: kernel configuration", [t for _, t in ui.asked])


if __name__ == "__main__":
    unittest.main()
