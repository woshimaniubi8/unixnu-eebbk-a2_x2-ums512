#!/usr/bin/env python3
"""Regress the counted trust-cache index before constructing a Data seed."""
import hashlib
import importlib.util
import os
import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "prepare_data_seed", Path(__file__).with_name("prepare-data-seed.py"))
seed = importlib.util.module_from_spec(spec)
spec.loader.exec_module(seed)


def module(*hashes):
    return (struct.pack("<I16sI", 2, b"\0" * 16, len(hashes))
            + b"".join(h + bytes([2, 0, 0, 0]) for h in hashes))


class TrustBundleTests(unittest.TestCase):
    def setUp(self):
        self.owner = module(b"\x01" * 20)
        self.static = module(b"\x02" * 20)
        self.system = module(b"\x03" * 20)

    def test_original_two_module_format(self):
        bundle = seed._pack_trust_modules([self.static, self.system])
        self.assertEqual(struct.unpack_from("<3I", bundle), (2, 12, 60))
        self.assertEqual(bundle[12:], self.static + self.system)

    def test_owner_three_module_format(self):
        bundle = seed._pack_trust_modules([self.owner, self.static, self.system])
        self.assertEqual(struct.unpack_from("<4I", bundle), (3, 16, 64, 112))
        self.assertEqual(bundle[16:], self.owner + self.static + self.system)

    def test_m62_wrong_count_and_offsets_are_rejected(self):
        bundle = (struct.pack("<4I", 2, 12, 60, 108)
                  + self.owner + self.static + self.system)
        with self.assertRaises(ValueError):
            seed._validate_trust_bundle(bundle)

    def test_malformed_modules_are_rejected(self):
        for modules in ([], [self.owner[:-1]],
                        [module(b"\x02" * 20, b"\x01" * 20)],
                        [module(b"\x01" * 20, b"\x01" * 20)]):
            with self.subTest(modules=modules), self.assertRaises(ValueError):
                seed._pack_trust_modules(modules)
        bad_type = self.owner[:44] + b"\0" + self.owner[45:]
        with self.assertRaises(ValueError):
            seed._pack_trust_modules([bad_type])

    def test_production_builder_uses_the_counted_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "trustcache.bundle"
            build = Path(tmp) / "build"
            build.mkdir()
            probe = build / "mali-user-probe" / "mali-user-probe"
            probe.parent.mkdir()
            probe.write_bytes(b"probe")
            # Old artifacts may still be present in a reused workspace. They
            # must neither add trust modules nor be required by the builder.
            for name in ("bbk-skip-mcm.dylib", "bbk-rbd-launcher"):
                (build / name).write_bytes(b"stale artifact")
            watchdogd = Path(tmp) / "watchdogd"
            watchdogd.write_bytes(b"patched watchdog")
            inputs = {"StaticTrustCache": self.static,
                      "Cryptex1,SystemTrustCache": self.system}
            expected = seed._pack_trust_modules([
                seed._metal_probe_trust_module(b"\x01" * 20),
                seed._watchdog_trust_module(b"\x01" * 20),
                self.static, self.system,
            ])
            pin = hashlib.sha256(expected).hexdigest()
            board = {"payload": {"trust_cache_sha256": [pin]}}
            ipsw = SimpleNamespace(read=inputs.__getitem__)
            with patch.object(seed, "open_ipsw", return_value=(ipsw, board)), \
                 patch.object(seed, "im4p_payload", side_effect=lambda value, _: value), \
                 patch.object(seed, "_cdhash", return_value=b"\x01" * 20) as cdhash:
                seed.build_trust_bundle(Path(tmp), Path(tmp), output, watchdogd)
            bundle = output.read_bytes()
            self.assertEqual(struct.unpack_from("<5I", bundle), (4, 20, 68, 116, 164))
            seed._validate_trust_bundle(bundle)
            self.assertEqual(bundle, expected)
            # Only the probe and watchdog contribute owner modules; stale lsd
            # interposer/launcher artifacts are never hashed into the cache.
            self.assertEqual(cdhash.call_count, 2)
            self.assertEqual(bundle[44:64], b"\x01" * 20)
            self.assertEqual(bundle[64:68], bytes([2, 0, 5, 0]))
            self.assertEqual(bundle[116:], self.static + self.system)
            self.assertFalse(hasattr(seed, "_lsd_interposer_trust_module"))

    def test_pin_mismatch_stops_before_writing(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "trustcache.bundle"
            inputs = {"StaticTrustCache": self.static,
                      "Cryptex1,SystemTrustCache": self.system}
            board = {"payload": {"trust_cache_sha256": ["0" * 64]}}
            ipsw = SimpleNamespace(read=inputs.__getitem__)
            with patch.dict(os.environ, {"BBK_ALLOW_TRUST_DIGEST": "1"}), \
                 patch.object(seed, "open_ipsw", return_value=(ipsw, board)), \
                 patch.object(seed, "im4p_payload", side_effect=lambda value, _: value), \
                 self.assertRaises(SystemExit):
                seed.build_trust_bundle(Path(tmp), None, output)
            self.assertFalse(output.exists())

    def test_missing_board_pin_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "trustcache.bundle"
            inputs = {"StaticTrustCache": self.static,
                      "Cryptex1,SystemTrustCache": self.system}
            ipsw = SimpleNamespace(read=inputs.__getitem__)
            for payload in ({}, {"trust_cache_sha256": []}):
                with self.subTest(payload=payload), \
                     patch.object(seed, "open_ipsw",
                                  return_value=(ipsw, {"payload": payload})), \
                     patch.object(seed, "im4p_payload",
                                  side_effect=lambda value, _: value), \
                     self.assertRaises(SystemExit):
                    seed.build_trust_bundle(Path(tmp), None, output)
                self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
