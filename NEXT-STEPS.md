# EEBBK A2/X2 — UniXNU UI bring-up: where it stands and what to do next

Status: the whole boot chain, the first-boot initialization and the real APFS Data
volume are working. The single remaining blocker is that `usermanagerd` wants the
Data volume inside the **boot device's APFS container**, and ours lives in its own
container on the `super` partition.

Read `docs/UI-BRINGUP-REPORT.md` for the full evidence trail (14 sections).

## Proven working

| Stage | Evidence |
|---|---|
| BootROM → FDL → U-Boot → cboot → BootShim → EDK2 → UniXNU → XNU | serial log |
| AVB re-sign + local `boot.bin` packing | `build/diag/pack_boot2.py`, 36,700,160 B |
| Mali / Metal addon | `sheng-gpu-addon=1`, GPU addon loads |
| launchd + most services (incl. runningboardd) | task table, `POSIXSpawnType=Interactive` |
| First-boot init: `SKIP INIT` gone, `DONE MKB_INIT` | ADT without `ephemeral-storage`, seed keybag |
| **Real APFS Data volume mounted at `/private/var`** | `bbk data: … device=/dev/disk1s1` |

## The one remaining blocker

```
UMD_INIT: STARTING EARLYBOOT SETUP
UMD_INIT: FAILED TO FIND DISKNODE
panic: userspace panic: FAILED TO FIND DISKNODE
```

`usermanagerd` walks from the boot device (`disk5`) and looks for the Data volume
**in that same APFS container** (real iOS: `disk5s1` System + `disk5s2` Data).
Our Data volume is `disk1s1`, a separate container on `super`.

## Next step (single change, needs macOS)

Add a Data volume to the OS window's APFS container, rebuild the manifest and
flash the image.  Exact sequence:

```bash
# 1. Work on a writable copy of the OS window dmg (044-76040-038.dmg).
hdiutil convert 044-76040-038.dmg -format UDRW -o os-writable.dmg
DEV=$(hdiutil attach -nomount os-writable.dmg | awk '{print $1}' | head -1)

# 2. Add the Data volume inside the SAME container as the System volume.
#    (diskutil prints the container reference; use it verbatim.)
diskutil apfs addVolume "$DEV" APFS OwnerData -role D
hdiutil detach "$DEV"

# 3. Rebuild userdata-root.img with the modified dmg.  The builder reads the two
#    dmgs from .cache/firmware/target-volumes (names are fixed in the script),
#    records their sha256 in the manifest, and marks windows read-only; make the
#    OS window writable (flags 0) or the Data volume cannot be written at runtime.
cp os-writable.dmg .cache/firmware/target-volumes/044-76040-038.dmg
python3 scripts/build-userdata-root-image.py --output userdata-root.img

# 4. Flash: the image is 9,382,658,048 bytes and goes at userdata offset 0.
spd_dump … write_part userdata userdata-root.img reset
```

Note: `CONFIG_XNU_OWNER_DATA_VOLUME_UUID` must equal the new Data volume's UUID
(the `diskutil apfs addVolume` output prints it).

The kernel side needs no further work: `bbk-a2-owner-data-real-volume.patch`
already prefers a real APFS volume (by `CONFIG_XNU_OWNER_DATA_VOLUME_UUID`) and
falls back to the RamBlock seed when the mount fails.

After that, watch for:

```
UMD_INIT: Creating New Primary Session with uid 501
UMD_INIT: Created Personal Persona Successfully
```

then SpringBoard's synchronous wait on `com.apple.lsd.mapdb` should clear.

## Useful knobs

- `configs/bbk-a2_defconfig`: `CONFIG_XNU_OWNER_DATA_VOLUME_UUID` must equal the
  Data image's volume UUID (the `data image` CI job prints it).
- `scripts/make-data-volume-image.sh`: builds the 8 GB APFS container.
- `scripts/prepare-data-seed.py`: Data skeleton, keybag state, LS presets.
- CI: `steps = "kernel payload"` (kernel+payload), `"data image"` (APFS container).
- Flash: `spd_dump … write_part boot <boot.bin> reset`, ESP32 power+vol_down 13.5 s.
