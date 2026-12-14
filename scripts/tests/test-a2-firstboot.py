#!/usr/bin/env python3
"""Offline checks for the A2 OwnerData mount and first boot contract."""
import hashlib
import plistlib
import runpy
import tempfile
import tomllib
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class FirstBoot(unittest.TestCase):
    def test_legacy_lsd_and_rbd_paths_are_removed(self):
        workflow = (ROOT / '.github/workflows/macos.yml').read_text(encoding='utf8')
        seed_builder = (ROOT / 'scripts/prepare-data-seed.py').read_text(encoding='utf8')
        for token in ('bbk-skip-mcm.c', 'bbk-skip-mcm.dylib',
                      'bbk-rbd-launcher.c', 'bbk-rbd-launcher'):
            self.assertNotIn(token, workflow)
            self.assertNotIn(token, seed_builder)
        self.assertNotIn('BBK_ALLOW_TRUST_DIGEST', workflow)
        self.assertNotIn('BBK_ALLOW_TRUST_DIGEST', seed_builder)
        self.assertFalse((ROOT / 'scripts/bbk-skip-mcm.c').exists())
        self.assertFalse((ROOT / 'scripts/bbk-rbd-launcher.c').exists())

    def test_owner_data(self):
        seed = runpy.run_path(str(ROOT / 'scripts/prepare-data-seed.py'))
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            # Stale CI artifacts must not be copied into a new OwnerData seed.
            (tmp / 'build').mkdir()
            for name in ('bbk-skip-mcm.dylib', 'bbk-rbd-launcher'):
                (tmp / 'build' / name).write_bytes(b'stale artifact')
            (tmp / 'seed-overrides').mkdir()
            policy = ROOT / 'seed-overrides/disabled.plist'
            (tmp / 'seed-overrides/disabled.plist').write_bytes(policy.read_bytes())
            mount = tmp / 'volume'
            mount.mkdir()
            seed['populate_data_root'](mount, tmp)
            for name in ('keybags', 'mobile/Library/Preferences',
                         'mobile/Library/Caches/MappedImageCache/Session'):
                self.assertTrue((mount / name).exists(), name)
            for name in ('usr/lib/bbk-skip-mcm.dylib', 'ngpu/rbd-launcher'):
                self.assertFalse((mount / name).exists(), name)
            for name in ('private/var', 'keybags/systembag.kb', 'ngpu/daemons/com.bbk.late-mount.plist',
                         'mobile/Library/Preferences/com.apple.purplebuddy.plist'):
                self.assertFalse((mount / name).exists(), name)
            self.assertFalse(plistlib.loads((mount / 'db/com.apple.xpc.launchd/disabled.plist').read_bytes()).get('com.apple.datamigrator'))
            (mount / 'private/var').mkdir(parents=True)
            with self.assertRaises(ValueError):
                seed['populate_data_root'](mount, tmp)

    def test_var_owners(self):
        owners = runpy.run_path(str(ROOT / 'scripts/restore-var-owners.py'))
        with tempfile.TemporaryDirectory() as temp:
            src, dst = Path(temp) / 'original', Path(temp) / 'seed'
            for root in (src, dst):
                (root / 'db/lsd').mkdir(parents=True)
                (root / 'db/lsd/config').touch()
            (src / 'staged_system_apps').mkdir()
            (dst / 'extra').touch()
            with mock.patch('os.chown', create=True) as change:
                self.assertEqual(owners['restore'](src, dst), 3)
                info = (src / 'db/lsd').lstat()
                change.assert_any_call(dst / 'db/lsd', info.st_uid, info.st_gid, follow_symlinks=False)
                with self.assertRaisesRegex(ValueError, 'wrong service directory'):
                    owners['check_service_dirs'](dst)
                (dst / 'db/lsd/config').unlink()
                (dst / 'db/lsd').rmdir()
                (dst / 'db/lsd').touch()
                with self.assertRaisesRegex(ValueError, 'unexpected file type'):
                    owners['restore'](src, dst)

    def test_reject_symlink_in_data(self):
        owners = runpy.run_path(str(ROOT / 'scripts/restore-var-owners.py'))
        with tempfile.TemporaryDirectory() as temp:
            src, dst = Path(temp) / 'original', Path(temp) / 'seed'
            (src / 'db').mkdir(parents=True)
            dst.mkdir()
            try:
                (dst / 'db').symlink_to(src, target_is_directory=True)
            except OSError as error:
                self.skipTest(str(error))
            with mock.patch('os.chown', create=True) as change:
                with self.assertRaisesRegex(ValueError, 'unexpected file type'):
                    owners['restore'](src, dst)
                change.assert_not_called()

    def test_boot(self):
        payload = tomllib.loads((ROOT / 'board.toml').read_text(encoding='utf8'))['payload']
        self.assertEqual(payload['trust_cache_sha256'], [
            'b6e33bb7fa0c5f71dc59cf0c4f4c2cd2b5f0f9faeb4c6fcc9ad1b11f73b3088e',
            '92c94f555ef608531dec2c262af06e0703db8fd6ee443efa0ae366f94e87aaf7',
            '5c7f6fce5307770995cf386f8b6c41941288d5f2180da167bb6ab8fde0bb9e36',
            '87c4cbd52611376ff0759701e7bd96e1b314366c149332ce0312bb4750058786',
        ])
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
