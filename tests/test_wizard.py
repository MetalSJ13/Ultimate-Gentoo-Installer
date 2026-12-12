import io
import tempfile
import tomllib
import unittest
from pathlib import Path

from ugi import config, wizard
from ugi.disks import Disk
from ugi.hardware import Hardware
from ugi.ui import BACK, PlainUI

HW = Hardware(threads=24, ram_mib=64 * 1024, cpu_vendor="intel", video_cards=["intel", "nvidia"])
SSD = Disk("/dev/nvme0n1", 1000 * 1024**3, "Fast SSD", rotational=False)
HDD = Disk("/dev/sdb", 2000 * 1024**3, "Big HDD", rotational=True)
SMALL = Disk("/dev/sda", 8 * 1024**3, "USB", removable=True)


class ScriptedUI:
    """Answers questions from a queue and records what was asked."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.asked = []
        self.shown = []

    def _next(self, kind, title, options=None):
        self.asked.append((kind, title))
        if not self.answers:
            raise AssertionError(f"no scripted answer left for {kind} {title!r}")
        answer = self.answers.pop(0)
        if options is not None and answer is not BACK:
            values = [o.value for o in options]
            assert answer in values, f"{answer!r} not offered in {title!r}: {values}"
        return answer

    def select(self, title, prompt, options, default=None):
        self.last_prompt = prompt
        return self._next("select", title, options)

    def text(self, title, prompt, default="", validate=None):
        answer = self._next("text", title)
        if answer is BACK:
            return BACK
        err = validate(answer) if validate else None
        assert err is None, f"scripted answer {answer!r} rejected: {err}"
        return answer

    def show(self, title, lines):
        self.shown.append((title, lines))


def make_zoneinfo():
    d = tempfile.TemporaryDirectory()
    root = Path(d.name)
    for tz in ("Europe/Berlin", "America/New_York", "America/Argentina/Cordoba"):
        (root / tz).parent.mkdir(parents=True, exist_ok=True)
        (root / tz).write_text("")
    return d, root


# Answers for a full first pass: disk, layout, TRIM, libvirt, init, hostname, region, city,
# locale, keymap, user, desktop, build, kernel, security, GRUB password
FULL_PASS = ["/dev/nvme0n1", "encrypted", True, False, "openrc", "workstation", "Europe", "Berlin",
             "de_DE.UTF-8", "de-latin1", "sj", "none", "source", "gentoo-kernel-bin", "hardened", "enforcing", True]


class WizardTests(unittest.TestCase):
    def setUp(self):
        self.tz_dir, self.zoneinfo = make_zoneinfo()

    def tearDown(self):
        self.tz_dir.cleanup()

    def wiz(self, answers, cfg=None, disks=(SSD, HDD, SMALL)):
        ui = ScriptedUI(answers)
        return wizard.Wizard(ui, cfg or config.Config(), HW, list_disks=lambda: list(disks),
                             zoneinfo=self.zoneinfo), ui

    def test_full_pass_then_install(self):
        w, ui = self.wiz(FULL_PASS + [wizard.INSTALL, True])
        action, cfg = w.run()
        self.assertEqual(action, wizard.INSTALL)
        self.assertEqual(cfg.disk.device, "/dev/nvme0n1")
        self.assertTrue(cfg.disk.luks_discard)
        self.assertFalse(cfg.disk.libvirt_subvol)
        self.assertEqual(cfg.system.hostname, "workstation")
        self.assertEqual(cfg.system.timezone, "Europe/Berlin")
        self.assertEqual(cfg.system.locale, "de_DE.UTF-8")
        self.assertEqual(cfg.system.keymap, "de-latin1")
        self.assertEqual(cfg.user.name, "sj")
        self.assertEqual(cfg.security.hardening, "hardened")
        self.assertTrue(cfg.security.grub_password)
        self.assertIn("GRUB editor password", "\n".join(w.summary_lines()))
        self.assertEqual(cfg.validate(), [])
        self.assertEqual(ui.answers, [])

    def test_install_needs_confirmation(self):
        # Say "No" at the confirmation: back to the summary, then save instead
        w, ui = self.wiz(FULL_PASS + [wizard.INSTALL, False, wizard.SAVE])
        action, _ = w.run()
        self.assertEqual(action, wizard.SAVE)
        self.assertIn(("select", "Confirm install"), ui.asked)

    def test_summary_defaults_to_save(self):
        captured = {}

        class Spy(ScriptedUI):
            def select(self, title, prompt, options, default=None):
                if title == "Summary":
                    captured["default"] = default
                return super().select(title, prompt, options, default)

        w = wizard.Wizard(Spy(FULL_PASS + [wizard.SAVE]), config.Config(), HW,
                          list_disks=lambda: [SSD], zoneinfo=self.zoneinfo)
        w.run()
        self.assertEqual(captured["default"], wizard.SAVE)

    def test_small_disk_not_offered(self):
        w, ui = self.wiz(["/dev/sda"])
        with self.assertRaises(AssertionError):
            w.ask_disk()

    def test_hdd_skips_trim_question(self):
        w, ui = self.wiz(["/dev/sdb", "encrypted", True])
        w.ask_disk()
        self.assertEqual(w.cfg.disk.device, "/dev/sdb")
        self.assertEqual([t for _, t in ui.asked], ["Disk", "Disk: layout", "Disk: VM images"])

    def test_unencrypted_skips_trim_question(self):
        start = config.Config()
        start.disk.luks_discard = True
        w, ui = self.wiz(["/dev/nvme0n1", "unencrypted", True], cfg=start)
        w.ask_disk()
        self.assertEqual(w.cfg.disk.layout, "unencrypted")
        self.assertFalse(w.cfg.disk.luks_discard)
        self.assertEqual([t for _, t in ui.asked], ["Disk", "Disk: layout", "Disk: VM images"])
        self.assertIn("NOT encrypted", "\n".join(w.summary_lines()))

    def test_lvm_asks_swap_size(self):
        w, ui = self.wiz(["/dev/nvme0n1", "encrypted-lvm", "32", False, True])
        w.ask_disk()
        self.assertEqual(w.cfg.disk.layout, "encrypted-lvm")
        self.assertEqual(w.cfg.disk.swap_gib, 32)
        self.assertEqual([t for _, t in ui.asked],
                         ["Disk", "Disk: layout", "Disk: swap size", "Disk: SSD TRIM", "Disk: VM images"])
        self.assertIn("32 GiB swap for hibernation", "\n".join(w.summary_lines()))

    def test_lvm_swap_limited_by_disk_size(self):
        small = Disk("/dev/sdc", 64 * 1024**3, "Small SSD", rotational=False)
        w, ui = self.wiz(["/dev/sdc", "encrypted-lvm", "33", False, True])
        w.list_disks = lambda: [small]
        w.ask_disk()                       # 64 - 1 (ESP) - 30 (system) = 33 is the most allowed
        self.assertEqual(w.cfg.disk.swap_gib, 33)
        w, ui = self.wiz(["/dev/sdc", "encrypted-lvm", "34", False, True])
        w.list_disks = lambda: [small]
        with self.assertRaises(AssertionError) as caught:
            w.ask_disk()
        self.assertIn("between 1 and 33", str(caught.exception))

    def test_lvm_swap_same_as_ram_is_stored_as_auto(self):
        w, ui = self.wiz(["/dev/nvme0n1", "encrypted-lvm", "64", False, True])
        w.ask_disk()
        self.assertEqual(w.cfg.disk.swap_gib, 0)   # 0 = follow the RAM size
        self.assertIn("64 GiB swap", "\n".join(w.summary_lines()))

    def test_escape_keeps_values(self):
        start = config.Config()
        start.system.hostname = "keepme"
        start.user.name = "alice"
        # pick the SSD, then Esc on every later question: layout, TRIM, VM images, init,
        # hostname, timezone region, locale, keymap, user, desktop, build, kernel, security, GRUB password
        w, ui = self.wiz(["/dev/nvme0n1"] + [BACK] * 14 + [wizard.SAVE],
                         cfg=start)
        action, cfg = w.run()
        self.assertEqual(action, wizard.SAVE)
        self.assertEqual(cfg.system.hostname, "keepme")
        self.assertEqual(cfg.user.name, "alice")
        self.assertEqual(cfg.system.timezone, "America/New_York")
        self.assertFalse(cfg.disk.luks_discard)

    def test_install_blocked_until_complete(self):
        # skip everything, try to install, get told why, then save instead
        no_disks = ()
        # no disk question (no disks), then Esc on: hostname, timezone region, locale,
        # keymap, user, desktop, build, kernel, security, GRUB password
        w, ui = self.wiz([BACK] * 11 + [wizard.INSTALL, wizard.SAVE], disks=no_disks)
        action, _ = w.run()
        self.assertEqual(action, wizard.SAVE)
        titles = [t for t, _ in ui.shown]
        self.assertIn("Cannot continue yet", titles)
        problems = dict(ui.shown)["Cannot continue yet"]
        self.assertTrue(any("disk" in p for p in problems))
        self.assertTrue(any("user" in p for p in problems))

    def test_desktop_with_extras(self):
        answers = FULL_PASS[:11] + ["kde", True, False, True, True] + ["hybrid", "gentoo-kernel-bin", "baseline", True] \
            + [wizard.SAVE]
        w, ui = self.wiz(answers)
        action, cfg = w.run()
        self.assertEqual(cfg.desktop.profile, "kde")
        self.assertTrue(cfg.desktop.browser)
        self.assertFalse(cfg.desktop.bluetooth)
        self.assertTrue(cfg.desktop.printing)
        self.assertTrue(cfg.desktop.flatpak)
        self.assertIn("KDE Plasma (SDDM login) + Firefox, printing, Flatpak", "\n".join(w.summary_lines()))

    def test_no_desktop_skips_extras(self):
        w, ui = self.wiz(FULL_PASS + [wizard.SAVE])
        w.run()
        titles = [t for _, t in ui.asked]
        self.assertIn("Desktop", titles)
        self.assertNotIn("Desktop: browser", titles)
        self.assertIn("console only", "\n".join(w.summary_lines()))

    def test_desktop_choices_and_nvidia_note(self):
        captured = {}

        class Spy(ScriptedUI):
            def select(self, title, prompt, options, default=None):
                if title == "Desktop":
                    captured["options"] = options
                    captured["prompt"] = prompt
                return super().select(title, prompt, options, default)

        w = wizard.Wizard(Spy(["sway", True, True, False, False]), config.Config(), HW,
                          list_disks=lambda: [SSD], zoneinfo=self.zoneinfo)
        w.ask_desktop()
        values = [o.value for o in captured["options"]]
        self.assertEqual(values, ["none", "kde", "xfce", "mate", "sway"])
        sway = next(o for o in captured["options"] if o.value == "sway")
        self.assertIn("NVIDIA", sway.help)        # HW has an NVIDIA card
        self.assertIn("Hyprland", captured["prompt"])
        self.assertEqual(w.cfg.desktop.profile, "sway")

    def test_change_section_from_summary(self):
        w, ui = self.wiz(FULL_PASS + ["Security", "baseline", False, wizard.SAVE])
        action, cfg = w.run()
        self.assertEqual(cfg.security.hardening, "baseline")

    def test_nested_timezone_and_typed_locale(self):
        w, ui = self.wiz(["systemd", "box", "America", "Argentina/Cordoba", wizard.OTHER, "pt_PT.UTF-8", "us"])
        w.ask_system()
        self.assertEqual(w.cfg.system.timezone, "America/Argentina/Cordoba")
        self.assertEqual(w.cfg.system.locale, "pt_PT.UTF-8")
        self.assertEqual(w.cfg.system.init, "systemd")

    def test_does_not_modify_input_config(self):
        start = config.Config()
        w, _ = self.wiz(FULL_PASS + [wizard.SAVE], cfg=start)
        w.run()
        self.assertEqual(start, config.Config())

    def test_summary_mentions_wipe_and_jobs(self):
        w, _ = self.wiz([])
        w.cfg.disk.device = "/dev/nvme0n1"
        text = "\n".join(w.summary_lines())
        self.assertIn("WILL BE WIPED", text)
        self.assertIn("-j24", text)

    def test_validators(self):
        self.assertIsNone(wizard.validate_username("sj"))
        self.assertIsNotNone(wizard.validate_username("root"))
        self.assertIsNotNone(wizard.validate_username("Bad"))
        self.assertIsNotNone(wizard.validate_hostname("-x"))
        self.assertIsNone(wizard.validate_locale("en_US.UTF-8"))
        self.assertIsNotNone(wizard.validate_keymap("us; rm -rf"))


class PlainUITests(unittest.TestCase):
    def test_select_default_and_number(self):
        inputs = iter(["", "2", "x", "1"])
        out = io.StringIO()
        ui = PlainUI(input_fn=lambda _p: next(inputs), out=out)
        from ugi.ui import Option
        opts = [Option("A", "a"), Option("B", "b")]
        self.assertEqual(ui.select("T", "P", opts, "b"), "b")   # Enter = default
        self.assertEqual(ui.select("T", "P", opts, "a"), "b")   # typed 2
        self.assertEqual(ui.select("T", "P", opts), "a")        # invalid, then 1
        self.assertIn("Please enter", out.getvalue())

    def test_text_validation_loop(self):
        inputs = iter(["Bad Name", "sj"])
        ui = PlainUI(input_fn=lambda _p: next(inputs), out=io.StringIO())
        self.assertEqual(ui.text("User", "name", "", wizard.validate_username), "sj")


class TomlTests(unittest.TestCase):
    def test_round_trip(self):
        cfg = config.Config()
        cfg.user.name = "sj"
        cfg.system.timezone = "Europe/Berlin"
        cfg.disk.device = "/dev/nvme0n1"
        cfg.disk.luks_discard = True
        cfg.disk.esp_size_mib = 2048
        back = config.from_dict(tomllib.loads(config.to_toml(cfg)))
        self.assertEqual(back, cfg)

    def test_escaping(self):
        cfg = config.Config()
        cfg.system.keymap = 'we"ird\\'
        self.assertEqual(config.from_dict(tomllib.loads(config.to_toml(cfg))).system.keymap, 'we"ird\\')


if __name__ == "__main__":
    unittest.main()
