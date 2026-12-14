#!/usr/bin/env python3
"""Restore the IPSW var tree's numeric owners after the UniXNU fixture copy."""
import os
from pathlib import Path
import stat
import sys

# 044-76040-038.dmg, 21H461. Reject mounts hiding the stored IDs, and
# catch changes to the critical service directories before accepting a seed.
SERVICE_DIRS = {
    'db': (0, 0, 0o755), 'db/lsd': (501, 501, 0o755),
    'buddy': (501, 501, 0o700), 'datamigrator': (501, 501, 0o755),
    'installd': (33, 33, 0o755), 'run': (0, 1, 0o775), 'tmp': (0, 0, 0o1777),
}


def metadata(path):
    info = path.lstat()
    return info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)


def check_service_dirs(root):
    for name, expected in SERVICE_DIRS.items():
        path = root / name
        if not stat.S_ISDIR(path.lstat().st_mode) or metadata(path) != expected:
            raise ValueError(f'wrong service directory {path}: {metadata(path)}, expected {expected}')


def restore(source, target):
    """Visit parent before children. Never walk through a symlink or skip an error."""
    for path in (source, target):
        if not stat.S_ISDIR(path.lstat().st_mode):
            raise ValueError(f'expected directory: {path}')
    count = 0
    for src in source.iterdir():
        if src.name == 'staged_system_apps':
            continue
        dst = target / src.name
        kind = stat.S_IFMT(src.lstat().st_mode)
        if kind not in (stat.S_IFDIR, stat.S_IFREG, stat.S_IFLNK) or kind != stat.S_IFMT(dst.lstat().st_mode):
            raise ValueError(f'unexpected file type: {dst}')
        if kind == stat.S_IFLNK and os.readlink(src) != os.readlink(dst):
            raise ValueError(f'unexpected symlink: {dst}')
        uid, gid, mode = metadata(src)
        os.chown(dst, uid, gid, follow_symlinks=False)
        if metadata(dst) != (uid, gid, mode):
            raise ValueError(f'IPSW owner or mode mismatch: {dst}')
        count += 1
        if kind == stat.S_IFDIR:
            count += restore(src, dst)
    return count


def main(os_mount, data_mount):
    for mount in (os_mount, data_mount):
        if not mount.is_mount() or mount.is_symlink():
            raise ValueError(f'expected a mounted volume: {mount}')
    if os_mount.samefile(data_mount) or not os.statvfs(os_mount).f_flag & os.ST_RDONLY:
        raise ValueError('expected separate read-only OS and writable Data mounts')
    source = os_mount / 'private/var'
    check_service_dirs(source)
    count = restore(source, data_mount)
    check_service_dirs(data_mount)
    print(f'OwnerData: verified {count} original var entries including LaunchServices and Setup')


if __name__ == '__main__':
    main(*map(Path, sys.argv[1:]))
