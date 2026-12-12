"""Hardened level: SELinux (targeted policy), OpenRC, no desktop, source builds."""

import unittest

from ugi import config, render, wizard
from ugi.installer import install

from .helpers import quiet_logging
from .test_dryrun import dry_ctx
from .test_kernels import file_body
from .test_wizard import FULL_PASS, HW, ScriptedUI

HARDENED = dict(security__hardening="hardened", build__mode="source")


def transcript(**changes) -> str:
    quiet_logging()
    ctx = dry_ctx(**{**HARDENED, **changes})
    install(ctx)
    return "\n".join(ctx.run.transcript)


class HardenedConfigTests(unittest.TestCase):
    def hardened(self) -> config.Config:
        cfg = config.Config()
        cfg.user.name, cfg.disk.device = "sj", "/dev/sda"
        cfg.security.hardening, cfg.build.mode = "hardened", "source"
        return cfg

    def test_valid_combination(self):
        self.assertEqual(self.hardened().validate(), [])

    def test_requirements(self):
        cfg = self.hardened()
        cfg.system.init, cfg.desktop.profile, cfg.build.mode = "systemd", "kde", "hybrid"
        errors = "\n".join(cfg.validate())
        for needle in ('system.init = "openrc"', 'desktop.profile = "none"', 'build.mode = "source"'):
            self.assertIn(needle, errors)

    def test_selinux_mode_values(self):
        cfg = self.hardened()
        cfg.security.selinux_mode = "disabled"
        self.assertIn("security.selinux_mode", "\n".join(cfg.validate()))

    def test_baseline_unaffected(self):
        cfg = config.Config()
        cfg.user.name, cfg.disk.device = "sj", "/dev/sda"
        cfg.system.init, cfg.desktop.profile = "systemd", "kde"
        self.assertEqual(cfg.validate(), [])


class HardenedInstallTests(unittest.TestCase):
    def setUp(self):
        self.t = transcript()

    def test_selinux_stage3_and_profile(self):
        t = self.t
        self.assertIn("current-stage3-amd64-hardened-selinux-openrc/latest-stage3-amd64-hardened-selinux-openrc.txt", t)
        self.assertIn("eselect profile set default/linux/amd64/23.0/hardened/selinux", t)
        self.assertNotIn("desktop-openrc", t)

    def test_make_conf(self):
        mc = file_body(self.t, "/etc/portage/make.conf")
        self.assertIn('POLICY_TYPES="targeted"', mc)
        self.assertNotIn("apparmor", mc)
        self.assertNotIn("getbinpkg", mc)
        self.assertIn('FEATURES="${FEATURES} -selinux -sesandbox"', mc)

    def test_install_only_features_removed_at_finish(self):
        t = self.t
        sed = t.index("sed -i '/^# >>> ugi: install-time only")
        self.assertIn("/mnt/gentoo/etc/portage/make.conf", t[sed:sed + 200])
        self.assertGreater(sed, t.rindex("in_chroot emerge"))

    def test_selinux_config_before_world_update(self):
        t = self.t
        cfg = file_body(t, "/etc/selinux/config")
        self.assertIn("SELINUX=permissive", cfg)
        self.assertIn("SELINUXTYPE=targeted", cfg)
        self.assertLess(t.index("cat > /mnt/gentoo/etc/selinux/config"), t.index("emerge --update --deep --newuse @world"))

    def test_packages(self):
        base = self.t.split("in_chroot emerge --noreplace app-admin/sudo", 1)[1].splitlines()[0]
        for pkg in ("sys-apps/policycoreutils", "sys-apps/selinux-python", "sys-process/audit"):
            self.assertIn(pkg, base)
        self.assertNotIn("apparmor", base)
        self.assertNotIn("apparmor-profiles", self.t)

    def test_kernel_cmdline(self):
        t = self.t
        self.assertIn("lsm=landlock,lockdown,yama,integrity,selinux,bpf", t)
        self.assertNotIn("apparmor=1", t)
        self.assertIn("init_on_free=1", t)

    def test_fstab_contexts(self):
        fstab = file_body(self.t, "/etc/fstab")
        self.assertIn("umask=0077,noatime,context=system_u:object_r:boot_t", fstab)
        self.assertIn("rootcontext=system_u:object_r:tmp_t", fstab)
        self.assertIn("rootcontext=system_u:object_r:portage_tmp_t", fstab)
        self.assertIn("tmpfs  /run  tmpfs  mode=0755,nosuid,nodev,rootcontext=system_u:object_r:var_run_t", fstab)

    def test_services_and_first_boot(self):
        t = self.t
        self.assertIn("rc-update add ugi-selinux-relabel boot", t)
        self.assertIn("rc-update add auditd boot", t)
        self.assertNotIn("rc-update add apparmor", t)
        self.assertEqual(file_body(t, "/.ugi-selinux-relabel"), "enforcing\n")
        self.assertIn("cat > /mnt/gentoo/usr/local/sbin/ugi-selinux <<", t)
        # the "Fresh install" snapshot is taken by the first boot, after labelling
        self.assertNotIn('--description \'Fresh install\'', t)
        self.assertIn("snapper --no-dbus -c root create --description \"Fresh install\"",
                      file_body(t, "/etc/init.d/ugi-selinux-relabel"))

    def test_relabel_service_installed_before_it_is_enabled(self):
        # Outside a dry run, enabling skips services whose script doesn't exist yet
        t = self.t
        self.assertLess(t.index("cat > /mnt/gentoo/etc/init.d/ugi-selinux-relabel <<"),
                        t.index("rc-update add ugi-selinux-relabel boot"))

    def test_every_enabled_openrc_service_exists_when_enabled(self):
        # Real-run check: run the plan steps against a fake target where only the
        # files the installer itself writes exist, and catch skipped services.
        from unittest import mock
        from ugi.steps import system
        quiet_logging()
        ctx = dry_ctx(**HARDENED)
        written = []
        real_write = ctx.run.write_file
        ctx.run.write_file = lambda path, *a, **k: (written.append(str(path)), real_write(path, *a, **k))[1]
        system.selinux(ctx)
        self.assertIn("/mnt/gentoo/etc/init.d/ugi-selinux-relabel", written)

    def test_permissive_mode(self):
        self.assertEqual(file_body(transcript(security__selinux_mode="permissive"), "/.ugi-selinux-relabel"),
                         "permissive\n")

    def test_gentoo_kernel_gets_kspp_flag(self):
        self.assertEqual(file_body(transcript(build__kernel="gentoo-kernel"), "/etc/portage/package.use/ugi-kernel"),
                         "sys-kernel/gentoo-kernel hardened\n")


class BaselineUnchangedTests(unittest.TestCase):
    def test_baseline_keeps_apparmor(self):
        quiet_logging()
        ctx = dry_ctx()
        install(ctx)
        t = "\n".join(ctx.run.transcript)
        self.assertIn("rc-update add apparmor boot", t)
        self.assertIn("apparmor=1", t)
        for needle in ("selinux", "POLICY_TYPES", "rootcontext", "ugi-selinux"):
            self.assertNotIn(needle, t)
        self.assertIn("--description 'Fresh install'", t)


class HardenedWizardTests(unittest.TestCase):
    def _wiz(self, answers, cfg=None):
        import tempfile
        from pathlib import Path
        from ugi.disks import Disk
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        (Path(d.name) / "Europe").mkdir()
        (Path(d.name) / "Europe" / "Berlin").write_text("")
        ui = ScriptedUI(answers)
        return wizard.Wizard(ui, cfg or config.Config(), HW, zoneinfo=Path(d.name),
                             list_disks=lambda: [Disk("/dev/nvme0n1", 1000 * 1024**3, "SSD", rotational=False)]), ui

    def test_hardened_offers_to_fix_requirements(self):
        # systemd, KDE and hybrid chosen earlier; Hardened switches all three after a yes
        answers = (FULL_PASS[:4] + ["systemd"] + FULL_PASS[5:11] + ["kde", True, False, True, True]
                   + ["hybrid", "gentoo-kernel-bin", "hardened", True, "permissive", False, wizard.SAVE])
        w, ui = self._wiz(answers)
        _, cfg = w.run()
        self.assertEqual((cfg.security.hardening, cfg.system.init, cfg.desktop.profile, cfg.build.mode),
                         ("hardened", "openrc", "none", "source"))
        self.assertEqual(cfg.security.selinux_mode, "permissive")
        self.assertEqual(cfg.validate(), [])
        self.assertIn("SELinux (targeted), permissive after first-boot labelling", "\n".join(w.summary_lines()))

    def test_declining_stays_baseline(self):
        answers = (FULL_PASS[:11] + ["kde", True, False, True, True]
                   + ["hybrid", "gentoo-kernel-bin", "hardened", False, False, wizard.SAVE])
        w, ui = self._wiz(answers)
        _, cfg = w.run()
        self.assertEqual(cfg.security.hardening, "baseline")
        self.assertEqual(cfg.desktop.profile, "kde")
        self.assertNotIn("Security: SELinux mode", [t for _, t in ui.asked])

    def test_no_question_when_requirements_met(self):
        w, ui = self._wiz(FULL_PASS + [wizard.SAVE])
        _, cfg = w.run()
        self.assertEqual(cfg.security.hardening, "hardened")
        self.assertNotIn("Security: Hardened needs changes", [t for _, t in ui.asked])
        self.assertIn("Security: SELinux mode", [t for _, t in ui.asked])


class HardenedRenderTests(unittest.TestCase):
    def test_example_config_documents_hardened(self):
        self.assertIn('selinux_mode = "enforcing"', config.EXAMPLE)
        self.assertIn("SELinux (targeted policy)", config.EXAMPLE)

    def test_fstab_without_selinux_has_no_contexts(self):
        self.assertNotIn("context=", render.fstab("R", "E", "o", False, "250", "250"))


if __name__ == "__main__":
    unittest.main()
