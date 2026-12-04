import json
import unittest

from ugi import disks

SAMPLE = json.dumps({"blockdevices": [
    {"path": "/dev/zram0", "size": 0, "model": None, "type": "disk", "rm": False, "rota": False, "tran": None},
    {"path": "/dev/loop0", "size": 900000000, "model": None, "type": "loop", "rm": False, "rota": False, "tran": None},
    {"path": "/dev/sr0", "size": 1000000000, "model": "DVD", "type": "rom", "rm": True, "rota": True, "tran": "sata"},
    {"path": "/dev/nvme0n1", "size": 1000204886016, "model": "Samsung SSD 990 PRO 1TB ", "type": "disk",
     "rm": False, "rota": False, "tran": "nvme"},
    {"path": "/dev/sda", "size": "32017047552", "model": "USB Stick", "type": "disk", "rm": "1", "rota": "0",
     "tran": "usb"},
    {"path": "/dev/sdb", "size": 2000398934016, "model": "WDC HDD", "type": "disk", "rm": "0", "rota": "1",
     "tran": "sata"},
]})


class DiskTests(unittest.TestCase):
    def test_parse_filters_non_disks(self):
        found = disks.parse_lsblk(SAMPLE)
        self.assertEqual([d.path for d in found], ["/dev/nvme0n1", "/dev/sda", "/dev/sdb"])

    def test_flags_both_formats(self):
        nvme, usb, hdd = disks.parse_lsblk(SAMPLE)
        self.assertFalse(nvme.rotational)
        self.assertTrue(usb.removable)
        self.assertFalse(usb.rotational)   # "0" string
        self.assertTrue(hdd.rotational)    # "1" string
        self.assertEqual(nvme.model, "Samsung SSD 990 PRO 1TB")

    def test_usable(self):
        nvme, usb, hdd = disks.parse_lsblk(SAMPLE)
        self.assertTrue(nvme.usable)
        self.assertFalse(usb.usable)
        self.assertEqual(usb.problem, "smaller than 40 GiB")
        hdd.live_medium = True
        self.assertFalse(hdd.usable)
        self.assertIn("live", hdd.problem)

    def test_label(self):
        nvme = disks.parse_lsblk(SAMPLE)[0]
        label = nvme.label()
        self.assertIn("/dev/nvme0n1", label)
        self.assertIn("931.5 GiB", label)
        self.assertIn("SSD", label)
        self.assertEqual(disks.human_size(2 * 1024**4), "2.0 TiB")


if __name__ == "__main__":
    unittest.main()
