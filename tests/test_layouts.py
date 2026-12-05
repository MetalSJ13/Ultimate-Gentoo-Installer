"""The three disk layouts: encrypted, encrypted-lvm and unencrypted."""

import unittest

from ugi import config, render
from ugi.installer import install

from .helpers import quiet_logging
from .test_dryrun import dry_ctx


def transcript(**changes) -> str:
    quiet_logging()
    ctx = dry_ctx(**changes)
    install(ctx)
    return "\n".join(ctx.run.transcript)


class EncryptedLayoutTests(unittest.TestCase):
    def test_default_is_encrypted_btrfs(self):
        self.assertEqual(config.Config().disk.layout, "encrypted")
        text = transcript()
        self.assertIn("cryptsetup luksFormat", text)
        self.assertIn("cryptsetup open /dev/nvme0n1p2 root", text)
        self.assertIn("mkfs.btrfs -f -L UGI_ROOT /dev/mapper/root", text)
        self.assertIn("/etc/crypttab", text)
        self.assertIn('add_dracutmodules+=" crypt btrfs ugi-snapshot-overlay "', text)
        self.assertIn("rd.luks.uuid=<CRYPT_UUID>", text)
        for needle in ("pvcreate", "lvcreate", "rd.lvm", "resume=", "  swap  ", "sys-fs/lvm2", "--changed-use"):
            self.assertNotIn(needle, text)


class LvmLayoutTests(unittest.TestCase):
    def setUp(self):
        self.text = transcript(disk__layout="encrypted-lvm")

    def test_volumes(self):
        t = self.text
        self.assertIn("cryptsetup open /dev/nvme0n1p2 cryptlvm", t)
        self.assertIn("pvcreate -ff -y /dev/mapper/cryptlvm", t)
        self.assertIn("vgcreate ugi /dev/mapper/cryptlvm", t)
        # swap defaults to the RAM size (64 GiB in the test hardware), so it can hibernate
        self.assertIn("lvcreate -y -L 64G -n swap ugi", t)
        self.assertIn("lvcreate -y -l 100%FREE -n root ugi", t)
        self.assertIn("mkswap -L UGI_SWAP /dev/mapper/ugi-swap", t)
        self.assertIn("mkfs.btrfs -f -L UGI_ROOT /dev/mapper/ugi-root", t)
        self.assertLess(t.index("lvcreate -y -l 100%FREE"), t.index("mkfs.btrfs"))

    def test_swap_size_from_config(self):
        self.assertIn("lvcreate -y -L 16G -n swap ugi",
                      transcript(disk__layout="encrypted-lvm", disk__swap_gib=16))

    def test_boot_config(self):
        t = self.text
        self.assertIn("cryptlvm UUID=<CRYPT_UUID> none luks", t)
        self.assertIn("/dev/mapper/ugi-swap  none  swap  sw,pri=10", t)
        self.assertIn('add_dracutmodules+=" crypt lvm resume btrfs ugi-snapshot-overlay "', t)
        self.assertIn("rd.luks.uuid=<CRYPT_UUID> rd.lvm.lv=ugi/root rd.lvm.lv=ugi/swap "
                      "resume=/dev/mapper/ugi-swap", t)
        self.assertIn("sys-fs/lvm2 lvm", t)
        self.assertIn("sys-fs/lvm2", t.split("in_chroot emerge --noreplace app-admin/sudo", 1)[1].splitlines()[0])

    def test_lvm2_rebuilt_with_lvm_flag_before_any_initramfs(self):
        t = self.text
        # flag set before the @world --newuse update, which rebuilds the stage3's lvm2
        self.assertLess(t.index("package.use/lvm2"), t.index("emerge --update --deep --newuse @world"))
        # and checked again right before microcode/kernel trigger dracut
        rebuild = t.index("in_chroot emerge --oneshot --changed-use sys-fs/lvm2")
        self.assertLess(t.index("cat > /mnt/gentoo/etc/dracut.conf.d/10-ugi.conf"), rebuild)
        self.assertLess(rebuild, t.index("emerge --noreplace sys-firmware/intel-microcode"))
        self.assertLess(rebuild, t.index("emerge --noreplace sys-kernel/gentoo-kernel-bin"))

    def test_lvm_service(self):
        self.assertIn("rc-update add lvm boot", self.text)
        systemd = transcript(disk__layout="encrypted-lvm", system__init="systemd")
        self.assertNotIn("lvm.service", systemd)
        self.assertNotIn("rc-update", systemd)

    def test_cleanup_deactivates_volumes_before_closing(self):
        t = self.text
        self.assertLess(t.index("vgchange -an ugi"), t.index("cryptsetup close cryptlvm"))


class UnencryptedLayoutTests(unittest.TestCase):
    def setUp(self):
        self.text = transcript(disk__layout="unencrypted")

    def test_no_encryption(self):
        t = self.text
        self.assertIn("mkfs.btrfs -f -L UGI_ROOT /dev/nvme0n1p2", t)
        self.assertIn("mount -o subvol=@,compress=zstd:3,noatime /dev/nvme0n1p2 /mnt/gentoo", t)
        for needle in ("luksFormat", "cryptsetup open", "cryptsetup close", "/etc/crypttab",
                       "rd.luks", "pvcreate", "crypt btrfs"):
            self.assertNotIn(needle, t)
        self.assertIn('add_dracutmodules+=" btrfs ugi-snapshot-overlay "', t)
        self.assertIn("GRUB_CMDLINE_LINUX 'apparmor=1 lsm=", t)


class LvmPreflightTests(unittest.TestCase):
    def test_swap_too_big_for_disk(self):
        from unittest import mock
        from ugi.steps import preflight
        quiet_logging()
        ctx = dry_ctx(disk__layout="encrypted-lvm")       # 64 GiB RAM -> 64 GiB swap
        ctx.dry_run = False
        ctx.run.dry_run = False
        sizes = {"TYPE": "disk", "SIZE": str(80 * 1024**3)}
        fake_output = lambda cmd, **kw: sizes["TYPE"] if "TYPE" in cmd else sizes["SIZE"]
        with mock.patch.object(preflight, "_is_block_device", return_value=True), \
             mock.patch.object(ctx.run, "output", side_effect=fake_output), \
             mock.patch.object(preflight, "_holds_live_medium", return_value=False), \
             mock.patch("os.geteuid", return_value=0), \
             mock.patch("urllib.request.urlopen"), \
             mock.patch.object(preflight, "_sync_clock"):
            with self.assertRaises(Exception) as caught:
                preflight.run(ctx)
        self.assertIn("swap volume leaves less than 30 GiB", str(caught.exception))


class LayoutConfigTests(unittest.TestCase):
    def test_validation(self):
        cfg = config.Config()
        cfg.disk.layout = "zfs"
        cfg.disk.swap_gib = -1
        errors = "\n".join(cfg.validate())
        self.assertIn("disk.layout", errors)
        self.assertIn("disk.swap_gib", errors)

    def test_example_config_lists_layouts(self):
        for name in config.DISK_LAYOUTS:
            self.assertIn(f'"{name}"', config.EXAMPLE)

    def test_cmdline_unencrypted_has_no_luks(self):
        cfg = config.Config()
        cfg.disk.layout = "unencrypted"
        cfg.disk.luks_discard = True   # ignored without LUKS
        linux, _ = render.kernel_cmdline(cfg, None)
        self.assertTrue(linux.startswith("apparmor=1"))

    def test_fstab_swap_line_only_when_given(self):
        self.assertNotIn("swap", render.fstab("R", "E", "o", False, "250", "250"))
        self.assertIn("/dev/mapper/ugi-swap  none  swap", render.fstab("R", "E", "o", False, "250", "250",
                                                                       "/dev/mapper/ugi-swap"))


if __name__ == "__main__":
    unittest.main()
