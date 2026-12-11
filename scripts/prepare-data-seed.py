#!/usr/bin/env python3
"""Prepare the writable APFS Data seed for the BBK A2 payload (macOS only).

The Data volume of the offline OS image does not exist: the OS window carries
only the read-only system volume, so the kernel needs a writable APFS Data
volume supplied as the payload's ramdisk (``Payloads/scratch-data.img`` plus the
``RAMDisk``/``ephemeral-storage`` entries in the ADT).

UniXNU's ``scripts/prepare-owner-data-fixture.py`` builds that 32 MiB seed from
the initial ``/private/var`` tree of the original OS volume, and that script
needs the OS volume mounted at ``.cache/firmware/target-volumes/os-mount``.  This
helper does the macOS side of that contract:

1. ``./unixnu ipsw fetch OS`` extracts ``044-76040-038.dmg`` from the pinned
   IPSW into ``out/ipsw/<build>/`` (checked against ``[ipsw.sha256]``; the
   member is about 4.8 GiB, so the extraction dominates the CI step time).
2. ``hdiutil attach`` mounts it read-only at
   ``.cache/firmware/target-volumes/os-mount``.
3. ``scripts/prepare-owner-data-fixture.py`` writes
   ``build/owner-data-fixture/owner-data-32.cdr`` (raw APFS, dense delivery) and
   ``seed.json``.
4. ``scripts/prepare-preboot-tree.py`` copies the IPSW's Firmware/all_flash
   files into the seed's ``/private/var/ngpu/preboot/<boot-manifest-hash>``
   tree (the source the kernel's cryptex union shows over /private/preboot)
   and pins the Data volume UUID to the value in the defconfig.
5. ``hdiutil detach`` unmounts the OS volume again.

Pass the printed seed path to ``./unixnu build payload --data-ramdisk FILE``.
The board file needs ``[payload] size_mib`` big enough for the kernel, the ADT
and the seed (the helper warns when it is not).

Usage: prepare-data-seed.py [--tree DIR] [--output FILE] [--force] [--keep-mounted]
"""

import argparse
import hashlib
import json
import os
import re
import plistlib
import shutil
import struct
import subprocess
import sys
import tempfile
import tomllib
import uuid
from pathlib import Path

SEED_BYTES = 38 * 1024 * 1024
LAUNCHD_SHA256 = "8cec9a3c44a443b08e977ccc5d577850316ad428c575dc01f09b018dbd5b6a25"
PAYLOAD_OVERHEAD = 8 * 1024 * 1024
# The patched watchdogd runs from the owner Data overlay, not the sealed OS.
# In the target 21H461 AMFI, category 5 requires validation-category == 1 and
# a launchd parent (or the specified trusted mbfloagent), without a System-
# volume requirement. Category 0 leaves the default category-6 check active
# and rejects this Data-backed system service (122.log, c[8]p[1]m[1]e[6]).
WATCHDOG_LAUNCH_CONSTRAINT_CATEGORY = 5

# UniXNU's own offline Data fixture creates this skeleton so the original
# usermanagerd can create the system/default/persona records; without
# db/dslocal and PersonaVolumes keybagd never finishes MKB_INIT, no foreground
# user 501 appears, and every user-domain service launch fails.
DATA_SKELETON = (
    'db', 'db/dslocal', 'db/dslocal/nodes', 'db/dslocal/nodes/Default',
    'db/dslocal/nodes/Default/users', 'db/dslocal/nodes/Default/groups',
    'db/dslocal/nodes/Default/config',
    'containers', 'containers/Data', 'containers/Data/System',
    'containers/Data/Application', 'containers/Shared',
    'containers/Shared/SystemGroup',
    'PersonaVolumes', 'preboot', 'root', 'tmp', 'Library',
    'keybags', 'keybags/backup',
    'mobile/Library/Preferences', 'mobile/Library/Caches', 'mobile/Library/Logs',
    'mobile/Containers', 'mobile/Documents', 'mobile/Media', 'mobile/tmp',
)


def run(command, cwd, check=True, **kwargs):
    print("+ " + " ".join(str(part) for part in command))
    return subprocess.run(command, cwd=cwd, check=check, **kwargs)


def sha256_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(8 * 1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def extract_os_dmg(tree):
    """Extract the pinned OS dmg from the IPSW (streams progress) and return its path."""
    subprocess.run(["./unixnu", "ipsw", "fetch", "OS"], cwd=tree, check=True)
    candidates = sorted((tree / "out/ipsw").glob("*/044-76040-038.dmg"))
    if not candidates:
        raise SystemExit("unixnu ipsw fetch OS did not produce 044-76040-038.dmg")
    path = candidates[-1]
    if not path.is_file() or path.stat().st_size == 0:
        raise SystemExit(f"the OS image was not extracted: {path}")
    return path


def open_ipsw(tree, device):
    """Open the pinned IPSW through the range reader and return (Ipsw, board)."""
    sys.path.insert(0, str(tree / "scripts"))
    from unixnu.ipsw import Ipsw

    profile = tomllib.loads((tree / "profiles/os/ipados-17.7.11-21H461/profile.toml").read_text())
    board = tomllib.loads((device / "board.toml").read_text())
    board["ipsw"] = profile["ipsw"]

    class Context:
        def __init__(self):
            self.board = board
            self.out_root = tree / "out"

        def option_text(self, *names):
            return None

    return Ipsw(Context()), board


def extract_all_flash(tree, device):
    """Extract Firmware/all_flash from the pinned IPSW through the range reader."""
    ipsw, _board = open_ipsw(tree, device)
    destination = Path(tempfile.mkdtemp(prefix="bbk-preboot-firmware-"))
    count = 0
    for name in ipsw.zip.namelist():
        if not name.startswith("Firmware/all_flash/") or name.endswith("/"):
            continue
        relative = Path(name).relative_to("Firmware/all_flash")
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(ipsw.zip.read(name))
        count += 1
    if not count:
        raise SystemExit("the IPSW has no Firmware/all_flash entries")
    print(f"all_flash: {count} file(s) in {destination}")
    return destination


def _der(data, at):
    """Read one DER TLV; returns (tag, value, next_offset)."""
    if at + 2 > len(data):
        raise ValueError("truncated DER")
    tag, size = data[at], data[at + 1]
    at += 2
    if size & 0x80:
        count = size & 0x7F
        if not 0 < count <= 4 or at + count > len(data):
            raise ValueError("bad DER length")
        size = int.from_bytes(data[at:at + count], "big")
        at += count
    if at + size > len(data):
        raise ValueError("DER exceeds input")
    return tag, data[at:at + size], at + size


def im4p_payload(original, what):
    """The payload field of an IM4P (the trust module itself)."""
    tag, sequence, end = _der(original, 0)
    fields, cursor = [], 0
    while cursor < len(sequence):
        kind, value, cursor = _der(sequence, cursor)
        fields.append((kind, value))
    if tag != 0x30 or end != len(original) or [kind for kind, _ in fields] != [0x16, 0x16, 0x16, 0x04] \
            or fields[0][1] != b"IM4P":
        raise SystemExit("not an IM4P trust cache: " + what)
    return fields[3][1]


def _cdhash(path):
    details = run(["codesign", "-d", "--verbose=4", str(path)],
                  path.parent, capture_output=True, text=True)
    text = (details.stdout or "") + (details.stderr or "")
    match = re.search(r"^CDHash=([0-9a-fA-F]{40})$", text, re.M)
    if not match:
        raise SystemExit(f"cannot read the signed CDHash of {path}")
    return bytes.fromhex(match.group(1))


def _validate_trust_bundle(data):
    """Apply DarwinBoot's ValidTrustCaches structural and ordering checks."""
    if len(data) < 8:
        raise ValueError("truncated trust bundle")
    count = struct.unpack_from("<I", data)[0]
    if not 0 < count <= 128 or count > (len(data) - 4) // 4:
        raise ValueError("invalid trust module count")
    offsets = struct.unpack_from(f"<{count}I", data, 4)
    for index, start in enumerate(offsets):
        end = offsets[index + 1] if index + 1 < count else len(data)
        if (start < 4 + count * 4 or start & 3 or end > len(data)
                or end - start < 24):
            raise ValueError(f"invalid trust module {index} bounds")
        version, entries = (struct.unpack_from("<I", data, at)[0]
                            for at in (start, start + 20))
        if version != 2 or end - start != 24 + entries * 24:
            raise ValueError(f"invalid trust module {index} header or length")
        previous = None
        for at in range(start + 24, end, 24):
            cdhash = data[at:at + 20]
            if not 1 <= data[at + 20] <= 4:
                raise ValueError(f"invalid hash type in trust module {index}")
            if previous is not None and previous >= cdhash:
                raise ValueError(f"unordered or duplicate hash in trust module {index}")
            previous = cdhash


def _pack_trust_modules(modules):
    # The existing make-owner-trust-bundle.py uses this same counted index:
    # every added module also adds four bytes to the offset table itself.
    if not 0 < len(modules) <= 128:
        raise ValueError("invalid trust module count")
    offsets, cursor = [], 4 * (1 + len(modules))
    for module in modules:
        offsets.append(cursor)
        cursor += len(module)
    bundle = struct.pack(f"<{1 + len(modules)}I", len(modules), *offsets)
    bundle += b"".join(modules)
    _validate_trust_bundle(bundle)
    return bundle


def _watchdog_trust_module(cdhash):
    if len(cdhash) != 20:
        raise ValueError("watchdogd CDHash must be 20 bytes")
    identifier = uuid.uuid5(uuid.NAMESPACE_URL,
                           "org.blu-sharky.watchdogd:" + cdhash.hex()).bytes
    return (struct.pack("<I16sI", 2, identifier, 1) + cdhash
            + bytes([2, 0, WATCHDOG_LAUNCH_CONSTRAINT_CATEGORY, 0]))


def _lsd_interposer_trust_module(cdhash):
    """Admit the lsd interposer so dyld may insert it into the platform lsd."""
    if len(cdhash) != 20:
        raise ValueError("lsd interposer CDHash must be 20 bytes")
    identifier = uuid.uuid5(uuid.NAMESPACE_URL,
                           "org.unixnu.bbk.lsd-interposer:" + cdhash.hex()).bytes
    return (struct.pack("<I16sI", 2, identifier, 1) + cdhash
            + bytes([2, 0, WATCHDOG_LAUNCH_CONSTRAINT_CATEGORY, 0]))


def _metal_probe_trust_module(cdhash):
    """Admit the owner Mali probe so MACF lets the cached launchd job exec it."""
    if len(cdhash) != 20:
        raise ValueError("Mali probe CDHash must be 20 bytes")
    identifier = uuid.uuid5(uuid.NAMESPACE_URL,
                           "org.unixnu.bbk.mali-metal:" + cdhash.hex()).bytes
    return (struct.pack("<I16sI", 2, identifier, 1) + cdhash
            + bytes([2, 0, WATCHDOG_LAUNCH_CONSTRAINT_CATEGORY, 0]))


def build_trust_bundle(tree, device, output, signed_watchdogd=None):
    """Build the static + System trust bundle plus the owner watchdogd entry."""
    ipsw, board = open_ipsw(tree, device)
    static = im4p_payload(ipsw.read("StaticTrustCache"), "StaticTrustCache")
    system = im4p_payload(ipsw.read("Cryptex1,SystemTrustCache"), "Cryptex1,SystemTrustCache")
    for name, module in (("static", static), ("system", system)):
        version = struct.unpack_from("<I", module, 0)[0]
        count = struct.unpack_from("<I", module, 20)[0]
        if version != 2 or len(module) != 24 + count * 24:
            raise SystemExit(f"not a complete version-2 trust module: {name}")
    modules = [static, system]
    if signed_watchdogd is not None:
        cdhash = _cdhash(signed_watchdogd)
        modules.insert(0, _watchdog_trust_module(cdhash))
    probe = Path(device) / "build/mali-user-probe/mali-user-probe" if device else None
    if probe is not None and probe.is_file():
        modules.insert(0, _metal_probe_trust_module(_cdhash(probe)))
    interposer = Path(device) / "build/bbk-skip-mcm.dylib" if device else None
    if interposer is not None and interposer.is_file():
        modules.insert(0, _lsd_interposer_trust_module(_cdhash(interposer)))
    launcher = Path(device) / "build/bbk-rbd-launcher" if device else None
    if launcher is not None and launcher.is_file():
        modules.insert(0, _lsd_interposer_trust_module(_cdhash(launcher)))
    bundle = _pack_trust_modules(modules)
    digest = hashlib.sha256(bundle).hexdigest()
    allowed = board.get("payload", {}).get("trust_cache_sha256", [])
    if allowed and digest not in allowed:
        if os.environ.get("BBK_ALLOW_TRUST_DIGEST") == "1":
            print(f"WARNING: unpinned trust bundle {digest} accepted for this experiment")
        else:
            raise SystemExit(f"trust bundle sha256 {digest} is not one of {allowed}")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(bundle)
    print(f"trust bundle: {output} ({len(bundle)} bytes, sha256 {digest})")
    return output


def prepare_watchdogd(mountpoint, workdir):
    """Patch the verified watchdogd gate and re-sign with its original entitlements."""
    source = mountpoint / "usr/libexec/watchdogd"
    if not source.is_file():
        raise SystemExit(f"the OS volume has no usr/libexec/watchdogd: {source}")
    workdir.mkdir(parents=True, exist_ok=True)
    patched = workdir / "watchdogd.patched"
    run([sys.executable, str(Path(__file__).with_name("patch-watchdogd.py")),
         str(source), str(patched)], workdir)

    original = run(["codesign", "-d", "--entitlements", ":-", str(source)],
                   workdir, capture_output=True, text=True)
    blob = (original.stdout or "") + (original.stderr or "")
    start, end = blob.find("<?xml"), blob.find("</plist>")
    if start < 0 or end < 0:
        raise SystemExit("could not read the original watchdogd entitlements")
    entitlements = workdir / "watchdogd.entitlements"
    entitlements.write_text(blob[start:end + len("</plist>")] + "\n")
    run(["codesign", "-f", "-s", "-", "--entitlements", str(entitlements), str(patched)],
        workdir)

    signed = run(["codesign", "-d", "--entitlements", ":-", str(patched)],
                 workdir, capture_output=True, text=True)
    signed_blob = (signed.stdout or "") + (signed.stderr or "")
    if "com.apple.private.iowatchdog.user-access" not in signed_blob:
        raise SystemExit("patched watchdogd lost com.apple.private.iowatchdog.user-access")
    print(f"watchdogd: patched and re-signed with original entitlements ({patched})")
    return patched


def probe_mount_fstab_schema(mount_root):
    """Print the device-tree fstab schema mount expects (diagnostic only)."""
    binary = mount_root / "sbin/mount"
    print("== mount fstab schema probe ==")
    print("binary:", binary, "exists:", binary.exists())
    if not binary.exists():
        return
    strings = shutil.which("strings") or "/usr/bin/strings"
    try:
        out = subprocess.run([strings, "-a", str(binary)], capture_output=True, text=True, timeout=180).stdout
    except Exception as error:
        print("strings failed:", error)
        return
    lines = out.splitlines()
    for pattern in ("filesystems/fstab", "DT_get_fstab", "IODeviceTree", "fstab"):
        hits = [line for line in lines if pattern in line]
        print("-- %s: %d hit(s)" % (pattern, len(hits)))
        for line in hits[:10]:
            print("   ", line[:200])
    print("-- ramdisk strings (case-insensitive) --")
    for line in lines:
        if "ramdisk" in line.lower():
            print("   ", line[:200])
    print("-- mount strings dump (MNT| prefix, capped) --")
    for line in lines[:30000]:
        print("MNT|" + line[:220])
    print("-- fstab neighbours --")
    for index, line in enumerate(lines):
        if "fstab" in line.lower():
            for neighbour in lines[max(0, index - 3):index + 4]:
                print("   ", neighbour[:200])
            print("   ---")


def seed_launchservices_defaults(tree, seed):
    """Pre-create the LaunchServices first-boot files inside the seed.

    lsd builds these while seeding and its MobileInstallation syncup never
    finishes on this port, so every LaunchServices client waits for the
    database forever.  An empty but valid pair lets
    -[LSDatabaseBuilder createAndSeedLocalDatabase:] take its already-seeded
    path instead of entering the syncup that hangs.
    """
    mount = seed.parent / "seed-lsd-mount"
    run(["hdiutil", "detach", str(mount), "-force"], tree, check=False)
    if mount.exists():
        shutil.rmtree(mount, ignore_errors=True)
    mount.mkdir(parents=True, exist_ok=True)
    run(["hdiutil", "attach", "-nobrowse", "-readwrite", "-noverify",
         "-mountpoint", str(mount), str(seed)], tree)
    try:
        # The original usermanagerd needs the Data skeleton before it can
        # create the system/default/persona records (UniXNU's own offline
        # fixture does the same); an almost empty Data volume leaves keybagd
        # in MKB_INIT and every user-domain service launch fails.
        for rel in DATA_SKELETON:
            (mount / "private/var" / rel).mkdir(parents=True, exist_ok=True)
        # keybagd opens /private/var/keybags/systembag.kb before it can finish
        # MKB_INIT; UniXNU's own fixture seeds an empty development keybag
        # state so the daemon creates the keybag itself.
        keybag = mount / "private/var/keybags/systembag.kb"
        if not keybag.exists():
            keybag.write_bytes(plistlib.dumps({}, fmt=plistlib.FMT_BINARY))
        target = mount / "private/var/db/lsd"
        target.mkdir(parents=True, exist_ok=True)
        for name in ("com.apple.lsdidentifiers.plist", "com.apple.lsdschemes.plist"):
            (target / name).write_bytes(plistlib.dumps({}, fmt=plistlib.FMT_BINARY))
        # The FairPlay / activation / Bluetooth daemons cannot work on this board
        # (no FairPlay keys, no radio while bbk-wcn=0), so launchd restarts them
        # every couple of seconds.  That spawn storm keeps the single-queue eMMC
        # busy and makes every interaction take tens of seconds, so disable them
        # through launchd's own override file.
        overrides = mount / "db/com.apple.xpc.launchd"
        overrides.mkdir(parents=True, exist_ok=True)
        disabled = overrides / "disabled.plist"
        # Always (re)write it: the stock seed already carries a disabled.plist,
        # so an "if not exists" guard silently kept the stock content and the
        # daemons above kept respawning.
        disabled.write_bytes(plistlib.dumps({
            "com.apple.fairplayd.A2": True,
            "com.apple.fairplayd": True,
            "com.apple.triald": True,
            "com.apple.bluetoothd": True,
        }, fmt=plistlib.FMT_XML))
        print(f"seed launchd overrides: {disabled.relative_to(mount)}", flush=True)
        # The boot flow puts a 256 MiB tmpfs on top of the Data union a few
        # seconds in, so everything usermanagerd writes (its session keybag)
        # only reaches RAM and the next boot cannot load the session.  This job
        # re-mounts the real APFS volume above the tmpfs once it shows up; the
        # guard keeps it from stacking mounts on every interval.
        late_daemons = mount / "ngpu/daemons"
        late_daemons.mkdir(parents=True, exist_ok=True)
        late_plist = late_daemons / "com.bbk.late-mount.plist"
        if not late_plist.exists():
            late_plist.write_bytes(plistlib.dumps({
                "Label": "com.bbk.late-mount",
                "ProgramArguments": [
                    "/bin/sh", "-c",
                    "if /sbin/mount | /usr/bin/grep -q 'tmpfs on /private/var'; "
                    "then /sbin/mount -t apfs -o union /dev/disk5s2 /private/var; fi",
                ],
                "RunAtLoad": True,
                "StartInterval": 20,
                "StandardOutPath": "/dev/console",
                "StandardErrorPath": "/dev/console",
            }, fmt=plistlib.FMT_XML))
            print(f"seed late-mount job: {late_plist.relative_to(mount)}", flush=True)
        # The seed may be mounted with its root at /private/var or at /; write
        # both layouts so the overlay is found either way.
        for extra in ("private/var/ngpu/daemons", "private/var/db/com.apple.xpc.launchd"):
            dup = mount / extra
            dup.mkdir(parents=True, exist_ok=True)
            src = late_plist if extra.endswith("daemons") else disabled
            if src.exists():
                (dup / src.name).write_bytes(src.read_bytes())
        # launchd only accepts LaunchDaemon plists owned by root:wheel; the seed is
        # built as the CI user, so a 501-owned job is silently ignored.
        for owned in (late_plist, disabled):
            if owned.exists():
                for cmd in (["sudo", "chown", "0:0", str(owned)], ["sudo", "chmod", "644", str(owned)]):
                    subprocess.run(cmd, check=False, capture_output=True)
        for child in sorted(target.iterdir()):
            print(f"seed lsd default: {child.relative_to(mount)}", flush=True)
        interposer = Path(__file__).resolve().parents[1] / "build/bbk-skip-mcm.dylib"
        if interposer.is_file():
            libdir = mount / "usr/lib"
            libdir.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(interposer, libdir / "bbk-skip-mcm.dylib")
            print(f"seed lsd MCM interposer: {libdir / 'bbk-skip-mcm.dylib'}", flush=True)
        else:
            print(f"warning: lsd MCM interposer not built: {interposer}", file=sys.stderr)
        # Optional: a LaunchServices database taken from an activated iPad.
        # lsd then starts with a finished store instead of building one from an
        # almost empty Data volume, which is the step that never completes here.
        ls_cache = Path(__file__).resolve().parents[1] / "build/ls-cache"
        if ls_cache.is_dir():
            targets = (mount / "db/lsd",
                       mount / "mobile/Library/Caches/com.apple.LaunchServices")
            copied = 0
            for target in targets:
                target.mkdir(parents=True, exist_ok=True)
                for item in sorted(ls_cache.iterdir()):
                    if not item.is_file():
                        continue
                    shutil.copyfile(item, target / item.name)
                    copied += 1
                    print(f"seed LaunchServices cache: {target / item.name}", flush=True)
            print(f"seed LaunchServices cache files: {copied}", flush=True)
        else:
            print(f"note: no LaunchServices cache staged at {ls_cache}", flush=True)
        launcher = Path(__file__).resolve().parents[1] / "build/bbk-rbd-launcher"
        if launcher.is_file():
            ngpu = mount / "private/var/ngpu"
            ngpu.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(launcher, ngpu / "rbd-launcher")
            (ngpu / "rbd-launcher").chmod(0o755)
            print(f"seed runningboardd launcher: {ngpu / 'rbd-launcher'}", flush=True)
        else:
            print(f"warning: runningboardd launcher not built: {launcher}", file=sys.stderr)
    finally:
        run(["hdiutil", "detach", str(mount)], tree, check=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--tree", type=Path, default=Path.cwd(),
                        help="UniXNU checkout (default: the current directory)")
    parser.add_argument("--output", type=Path,
                        default=Path("build/owner-data-fixture/owner-data-32.cdr"),
                        help="seed path relative to --tree")
    parser.add_argument("--force", action="store_true", help="replace an existing seed")
    parser.add_argument("--keep-mounted", action="store_true",
                        help="leave the OS volume mounted for inspection")
    parser.add_argument("--preboot-hash", default=None,
                        help="boot-manifest-hash for the Preboot tree (default: board.toml [payload.adt])")
    args = parser.parse_args()

    tree = args.tree.resolve()
    output = (tree / args.output).resolve() if not args.output.is_absolute() else args.output
    mountpoint = tree / ".cache/firmware/target-volumes/os-mount"
    device = Path(__file__).resolve().parents[1]
    board_config = tomllib.loads((device / "board.toml").read_text())
    preboot_hash = args.preboot_hash or board_config.get("payload", {}).get("adt", {}).get(
        "preboot_manifest_hash")
    if not preboot_hash:
        raise SystemExit("no Preboot boot-manifest-hash: pass --preboot-hash or set "
                         "[payload.adt] preboot_manifest_hash in board.toml")

    if output.is_file() and (output.parent / "preboot.json").is_file() and not args.force:
        print(f"seed already present: {output} ({output.stat().st_size} bytes, "
              f"sha256 {sha256_file(output)})")
        return 0
    if args.force:
        fixture = output.parent
        for name in ("owner-data-32.cdr", "seed.json", "preboot.json"):
            (fixture / name).unlink(missing_ok=True)

    dmg = extract_os_dmg(tree)
    print(f"os image: {dmg} ({dmg.stat().st_size >> 20} MiB)")
    # A restored CI cache can leave a stale mount or a non-empty mountpoint
    # behind; hdiutil then refuses with "Failed mount preflight".
    run(["hdiutil", "detach", str(mountpoint), "-force"], tree, check=False)
    if mountpoint.exists():
        shutil.rmtree(mountpoint, ignore_errors=True)
    mountpoint.mkdir(parents=True, exist_ok=True)
    attached = False
    try:
        run(["hdiutil", "attach", "-nobrowse", "-readonly", "-noverify",
             "-mountpoint", str(mountpoint), str(dmg)], tree)
        attached = True
        probe_mount_fstab_schema(mountpoint)
        launchd = mountpoint / "sbin/launchd"
        if not launchd.is_file():
            raise SystemExit(f"the OS volume has no sbin/launchd: {mountpoint}")
        digest = sha256_file(launchd)
        if digest != LAUNCHD_SHA256:
            raise SystemExit(f"unexpected sbin/launchd (sha256 {digest}); the seed "
                             "fixture requires the unchanged original OS volume")
        watchdogd = prepare_watchdogd(mountpoint, output.parent)
        thermal_profile = output.parent / "J120AP-Info.plist"
        run([sys.executable, str(Path(__file__).with_name("prepare-thermal-profile.py")),
             str(mountpoint / "System/Library/ThermalMonitor/J120AP-Info.plist"),
             str(thermal_profile)], tree)
        fixture_script = tree / "scripts/prepare-owner-data-fixture.py"
        fixture_text = fixture_script.read_text()
        fixture_text = fixture_text.replace("'32m'", "'38m'").replace("32 * 1024**2", "38 * 1024**2")
        fixture_script.write_text(fixture_text)
        run([sys.executable, "scripts/prepare-owner-data-fixture.py"], tree)
        firmware = extract_all_flash(tree, device)
        try:
            run([sys.executable, str(Path(__file__).with_name("prepare-preboot-tree.py")),
                 "--seed", str(output), "--firmware-dir", str(firmware),
                 "--boot-manifest-hash", preboot_hash,
                 "--watchdogd", str(watchdogd),
                 "--thermal-profile", str(thermal_profile),
                 "--daemons-dir", str(mountpoint / "System/Library/LaunchDaemons")], tree)
        finally:
            shutil.rmtree(firmware, ignore_errors=True)
        build_trust_bundle(tree, device, output.parent / "trustcache.bundle", watchdogd)
        seed_launchservices_defaults(tree, output)
    finally:
        if attached and not args.keep_mounted:
            run(["hdiutil", "detach", str(mountpoint)], tree, check=False)

    if not output.is_file() or output.stat().st_size < SEED_BYTES // 2:
        raise SystemExit(f"the seed is missing or implausibly small: {output}")
    seed = json.loads((output.parent / "seed.json").read_text())
    print(json.dumps(seed, indent=2))
    print(f"seed: {output} ({output.stat().st_size} bytes, sha256 {sha256_file(output)})")

    board = tree / "device/board.toml"
    if board.is_file():
        import re
        text = board.read_text()
        match = re.search(r"^\[payload\][^\[]*?^size_mib\s*=\s*(\d+)", text, re.M | re.S)
        if match:
            needed = (SEED_BYTES + 52 * 1024 * 1024 + PAYLOAD_OVERHEAD) >> 20
            if int(match.group(1)) < needed:
                print(f"warning: board.toml [payload] size_mib = {match.group(1)} but the "
                      f"kernel plus seed need about {needed} MiB; raise it before "
                      f"building the payload", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())



