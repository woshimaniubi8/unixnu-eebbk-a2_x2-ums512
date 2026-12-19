#!/usr/bin/env python3
import importlib.util
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "patch-bringup-kernel.py"
SPEC = importlib.util.spec_from_file_location("patch_bringup_kernel", SCRIPT)
PATCHER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PATCHER)


class BringupKernelPatchTests(unittest.TestCase):
    def test_dt_mode_accepts_absent_static_panic_address(self):
        image = bytearray(b"kernel-with-dt-panic-region")
        self.assertTrue(PATCHER.patch_vram_panic_log(image, [], dt_panic_region=True))
        self.assertEqual(image, b"kernel-with-dt-panic-region")

    def test_dt_mode_rejects_legacy_or_framebuffer_address(self):
        for pattern in (PATCHER.VRAM_OLD, PATCHER.VRAM_NEW):
            with self.subTest(pattern=pattern.hex()):
                image = bytearray(b"prefix" + pattern + b"suffix")
                before = bytes(image)
                self.assertFalse(PATCHER.patch_vram_panic_log(image, [], dt_panic_region=True))
                self.assertEqual(bytes(image), before)

    def test_legacy_mode_retargets_once_and_is_idempotent(self):
        image = bytearray(b"prefix" + PATCHER.VRAM_OLD + b"suffix")
        self.assertTrue(PATCHER.patch_vram_panic_log(image, []))
        self.assertIn(PATCHER.VRAM_NEW, image)
        self.assertNotIn(PATCHER.VRAM_OLD, image)
        self.assertTrue(PATCHER.patch_vram_panic_log(image, []))


if __name__ == "__main__":
    unittest.main()
