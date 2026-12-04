import tempfile
import unittest
from pathlib import Path

from ugi import timezones, wizard
from ugi.config import Config
from ugi.hardware import Hardware

FAKE = ["America/Chicago", "America/New_York", "America/Argentina/Buenos_Aires",
        "America/Indiana/Indianapolis", "America/Indianapolis", "US/Central", "US/Eastern",
        "Etc/GMT+5", "Europe/Berlin", "UTC", "zone.tab", "tzdata.zi", "posix/America/Chicago",
        "right/Europe/Berlin", "posixrules"]


def fake_zoneinfo():
    d = tempfile.TemporaryDirectory()
    root = Path(d.name)
    for name in FAKE:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text("")
    return d, root


class ListZonesTests(unittest.TestCase):
    def test_skips_data_files_and_alt_trees(self):
        d, root = fake_zoneinfo()
        with d:
            zones = timezones.list_zones(root)
        self.assertIn("America/Chicago", zones)
        self.assertIn("UTC", zones)
        self.assertIn("Etc/GMT+5", zones)
        for bad in ("zone.tab", "tzdata.zi", "posixrules", "posix/America/Chicago", "right/Europe/Berlin"):
            self.assertNotIn(bad, zones)

    def test_missing_dir(self):
        self.assertEqual(timezones.list_zones(Path("/nonexistent/zoneinfo")), [])


class ResolveTests(unittest.TestCase):
    def setUp(self):
        d, root = fake_zoneinfo()
        with d:
            self.zones = timezones.list_zones(root)

    def ok(self, typed, expected):
        r = timezones.resolve(typed, self.zones)
        self.assertEqual(r.zone, expected, f"{typed!r}: {r}")
        self.assertIsNone(r.error(typed))

    def test_exact(self):
        self.ok("America/Chicago", "America/Chicago")
        self.ok("US/Central", "US/Central")
        self.ok("Etc/GMT+5", "Etc/GMT+5")
        self.ok("UTC", "UTC")

    def test_case_and_spaces(self):
        self.ok("america/chicago", "America/Chicago")
        self.ok("  America/New York ", "America/New_York")
        self.ok("us/eastern", "US/Eastern")

    def test_city_alone(self):
        self.ok("Chicago", "America/Chicago")
        self.ok("new york", "America/New_York")
        self.ok("buenos aires", "America/Argentina/Buenos_Aires")

    def test_ambiguous_city_lists_choices(self):
        r = timezones.resolve("Indianapolis", self.zones)
        self.assertIsNone(r.zone)
        self.assertEqual(set(r.suggestions), {"America/Indiana/Indianapolis", "America/Indianapolis"})
        self.assertIn("Did you mean", r.error("Indianapolis"))

    def test_typo_suggests(self):
        r = timezones.resolve("America/Chicgo", self.zones)
        self.assertIsNone(r.zone)
        self.assertIn("America/Chicago", r.suggestions)
        r = timezones.resolve("Berln", self.zones)
        self.assertIn("Europe/Berlin", r.suggestions)

    def test_garbage(self):
        r = timezones.resolve("../../etc/passwd", self.zones)
        self.assertIsNone(r.zone)
        self.assertIsNotNone(r.error("x"))

    def test_without_zone_list_checks_format_only(self):
        self.assertEqual(timezones.resolve("America/Chicago", []).zone, "America/Chicago")
        self.assertIsNone(timezones.resolve("../x", []).zone)


@unittest.skipUnless(Path("/usr/share/zoneinfo/America/Chicago").is_file(), "no system zoneinfo")
class SystemZoneinfoTests(unittest.TestCase):
    """Same checks against this machine's real tz database."""

    def test_real_database(self):
        zones = timezones.list_zones(Path("/usr/share/zoneinfo"))
        self.assertGreater(len(zones), 300)
        for typed, expected in [("america/chicago", "America/Chicago"), ("Chicago", "America/Chicago"),
                                ("los angeles", "America/Los_Angeles"), ("europe/london", "Europe/London"),
                                ("Tokyo", "Asia/Tokyo"), ("utc", "UTC")]:
            self.assertEqual(timezones.resolve(typed, zones).zone, expected, typed)
        self.assertTrue(all(z.isascii() and not z.startswith(("posix/", "right/")) for z in zones))


class WizardTypedTimezoneTests(unittest.TestCase):
    def test_typed_city_is_stored_canonically(self):
        from tests.test_wizard import ScriptedUI
        d, root = fake_zoneinfo()
        with d:
            ui = ScriptedUI(["openrc", "box", wizard.OTHER, "chicago", "en_US.UTF-8", "us"])
            w = wizard.Wizard(ui, Config(), Hardware(threads=4, ram_mib=8192, cpu_vendor="amd"),
                              list_disks=lambda: [], zoneinfo=root)
            w.ask_system()
        self.assertEqual(w.cfg.system.timezone, "America/Chicago")
        self.assertEqual(w.cfg.validate(), [])

    def test_us_and_etc_regions_offered(self):
        from tests.test_wizard import ScriptedUI
        d, root = fake_zoneinfo()
        with d:
            ui = ScriptedUI(["openrc", "box", "US", "Central", "en_US.UTF-8", "us"])
            w = wizard.Wizard(ui, Config(), Hardware(threads=4, ram_mib=8192, cpu_vendor="amd"),
                              list_disks=lambda: [], zoneinfo=root)
            w.ask_system()
        self.assertEqual(w.cfg.system.timezone, "US/Central")


if __name__ == "__main__":
    unittest.main()
