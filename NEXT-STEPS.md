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

## Next step (single change)

Add a Data volume to the OS window's APFS container and flash that image:

```bash
# on macOS, against the OS window image that is written to the userdata partition
diskutil apfs addVolume <container> APFS OwnerData -role D
# then write it back
spd_dump … write_part <userdata-partition> <image> reset
```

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
