#!/usr/bin/env python3
"""Offline checks for the A2 OwnerData mount and first boot contract."""
import hashlib
import plistlib
import runpy
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class FirstBoot(unittest.TestCase):
    def test_owner_data(self):
        seed = runpy.run_path(str(ROOT / 'scripts/prepare-data-seed.py'))
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            for name in ('bbk-skip-mcm.dylib', 'bbk-rbd-launcher'):
                (tmp / 'build').mkdir(exist_ok=True)
                (tmp / 'build' / name).write_bytes(b'test')
            (tmp / 'seed-overrides').mkdir()
            policy = ROOT / 'seed-overrides/disabled.plist'
            (tmp / 'seed-overrides/disabled.plist').write_bytes(policy.read_bytes())
            mount = tmp / 'volume'
            mount.mkdir()
            seed['populate_data_root'](mount, tmp)
            for name in ('keybags', 'mobile/Library/Preferences', 'ngpu/rbd-launcher',
                         'mobile/Library/Caches/MappedImageCache/Session'):
                self.assertTrue((mount / name).exists(), name)
            for name in ('private/var', 'keybags/systembag.kb', 'ngpu/daemons/com.bbk.late-mount.plist',
                         'mobile/Library/Preferences/com.apple.purplebuddy.plist'):
                self.assertFalse((mount / name).exists(), name)
            self.assertFalse(plistlib.loads((mount / 'db/com.apple.xpc.launchd/disabled.plist').read_bytes()).get('com.apple.datamigrator'))
            (mount / 'private/var').mkdir(parents=True)
            with self.assertRaises(ValueError):
                seed['populate_data_root'](mount, tmp)

    def test_boot(self):
        payload = tomllib.loads((ROOT / 'board.toml').read_text(encoding='utf8'))['payload']
        self.assertTrue(payload['adt']['persistent_data'])
        self.assertIn('sheng-data-persist=2', payload['kernel_args'])
        self.assertIn('aks-sls=3', payload['kernel_args'])
        self.assertNotIn('data-reset=1', payload['kernel_args'])
        self.assertNotIn('vol.fs_ephemeral;', (ROOT / 'dts/bbk-a2.dts').read_text(encoding='utf8'))
        data_uuid = runpy.run_path(str(ROOT / 'scripts/prepare-preboot-tree.py'))['DATA_UUID']
        self.assertIn(f'CONFIG_XNU_OWNER_DATA_VOLUME_UUID="{data_uuid}"',
                      (ROOT / 'configs/bbk-a2_defconfig').read_text(encoding='utf8'))
        patches = ROOT / 'patches/xnu'
        series = (patches / 'series').read_text(encoding='utf8').splitlines()
        for name in ('late-data-remount', 'ignore-umd-panic', 'no-data-tmpfs', 'owner-data-real-volume', 'owner-data-keybag'):
            self.assertNotIn(f'bbk-a2-{name}.patch', series)
        self.assertNotIn('psignal(p, SIGKILL)', (patches / 'bbk-a2-ui-ipc-depth.patch').read_text(encoding='utf8'))
        aks = ROOT / 'drivers/A2KeyStoreState/upstream/NativeKeyStoreEvents.cpp'
        self.assertEqual(hashlib.sha256(aks.read_bytes()).hexdigest(),
                         '6d564b710c5e2143c2ce99ee456b4d93f588b87b7de5599b79199e82fb497213')


if __name__ == '__main__':
    unittest.main()
