import tempfile
import unittest
from pathlib import Path

from ugi import hardware

from .helpers import quiet_logging


def make_root(devices, cpuinfo="", meminfo="MemTotal:       16384000 kB\n"):
    d = tempfile.TemporaryDirectory()
    root = Path(d.name)
    for i, (cls, vendor) in enumerate(devices):
        dev = root / f"sys/bus/pci/devices/0000:00:{i:02x}.0"
        dev.mkdir(parents=True)
        (dev / "class").write_text(cls + "\n")
        (dev / "vendor").write_text(vendor + "\n")
    (root / "proc").mkdir(parents=True, exist_ok=True)
    (root / "proc/cpuinfo").write_text(cpuinfo)
    (root / "proc/meminfo").write_text(meminfo)
    return d, root


class HardwareTests(unittest.TestCase):
    def setUp(self):
        quiet_logging()

    def test_hybrid_laptop(self):
        d, root = make_root([("0x030000", "0x8086"), ("0x030200", "0x10de")])
        with d:
            self.assertEqual(hardware.detect_video_cards(root), ["intel", "nvidia"])

    def test_amd_chipset_is_not_a_gpu(self):
        # Old bash script matched "amd" anywhere in lspci; a USB controller must not count.
        d, root = make_root([("0x0c0330", "0x1022"), ("0x030000", "0x8086")])
        with d:
            self.assertEqual(hardware.detect_video_cards(root), ["intel"])

    def test_amd_gpu_and_vms(self):
        d, root = make_root([("0x030000", "0x1002"), ("0x030000", "0x1af4"), ("0x030000", "0x1b36")])
        with d:
            self.assertEqual(hardware.detect_video_cards(root), ["amdgpu", "radeonsi", "virgl", "qxl"])

    def test_unknown_vendor_ignored(self):
        d, root = make_root([("0x030000", "0xabcd")])
        with d:
            self.assertEqual(hardware.detect_video_cards(root), [])

    def test_cpu_and_memory(self):
        cpuinfo = "processor\t: 0\nvendor_id\t: GenuineIntel\n\nprocessor\t: 1\nvendor_id\t: GenuineIntel\n"
        d, root = make_root([], cpuinfo=cpuinfo)
        with d:
            self.assertEqual(hardware.detect_cpu_vendor(root), "intel")
            self.assertEqual(hardware.detect_threads(root), 2)
            self.assertEqual(hardware.detect_ram_mib(root), 16000)

    def test_amd_cpu(self):
        d, root = make_root([], cpuinfo="processor : 0\nvendor_id : AuthenticAMD\n")
        with d:
            self.assertEqual(hardware.detect_cpu_vendor(root), "amd")


if __name__ == "__main__":
    unittest.main()
