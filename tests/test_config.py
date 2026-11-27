import tempfile
import tomllib
import unittest
from pathlib import Path

from ugi import config
from ugi.errors import UgiError


class ConfigTests(unittest.TestCase):
    def test_defaults_are_valid(self):
        self.assertEqual(config.Config().validate(), [])

    def test_example_parses_and_is_valid(self):
        cfg = config.from_dict(tomllib.loads(config.EXAMPLE))
        self.assertEqual(cfg.validate(), [])
        self.assertEqual(cfg.build.mode, "hybrid")

    def test_load_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "ugi.toml"
            p.write_text('[system]\nhostname = "box"\n[disk]\ndevice = "/dev/sda"\nluks_discard = true\n')
            cfg = config.load(p)
        self.assertEqual(cfg.system.hostname, "box")
        self.assertTrue(cfg.disk.luks_discard)
        self.assertEqual(cfg.system.timezone, "America/New_York")  # default kept

    def test_unknown_key_rejected(self):
        with self.assertRaisesRegex(UgiError, "Unknown setting"):
            config.from_dict({"system": {"hostnmae": "x"}})

    def test_unknown_section_rejected(self):
        with self.assertRaisesRegex(UgiError, "Unknown section"):
            config.from_dict({"sytem": {}})

    def test_wrong_type_rejected(self):
        with self.assertRaisesRegex(UgiError, "expected int"):
            config.from_dict({"disk": {"esp_size_mib": "1024"}})
        with self.assertRaisesRegex(UgiError, "expected a number"):
            config.from_dict({"disk": {"esp_size_mib": True}})

    def test_validation_errors(self):
        cfg = config.Config()
        cfg.system.hostname = "-bad-"
        cfg.user.name = "Bad User"
        cfg.build.mode = "fast"
        cfg.security.hardening = "max"
        cfg.disk.device = "sda"
        errors = "\n".join(cfg.validate())
        for field in ("hostname", "user.name", "build.mode", "security.hardening", "disk.device"):
            self.assertIn(field, errors)

    def test_root_user_rejected(self):
        cfg = config.Config()
        cfg.user.name = "root"
        self.assertTrue(any("root" in e for e in cfg.validate()))

    def test_missing_file(self):
        with self.assertRaisesRegex(UgiError, "not found"):
            config.load(Path("/nonexistent/ugi.toml"))


if __name__ == "__main__":
    unittest.main()
