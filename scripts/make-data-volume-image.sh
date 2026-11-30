#!/bin/bash
# Build a raw APFS "OwnerData" container image that can be written to a real
# partition so iOS sees a proper IOMedia disk node for the Data volume.
# usermanagerd panics with "FAILED TO FIND DISKNODE" when the Data volume is
# only a RamBlock device, which publishes no IOMedia.
#
# The volume UUID must equal CONFIG_XNU_OWNER_DATA_VOLUME_UUID, otherwise the
# kernel refuses the Data mount ("offline scratch Data mount failed: 2").
#
# Usage (macOS):  make-data-volume-image.sh <size> <output.img> [volume-uuid]
set -euxo pipefail

SIZE="${1:-8g}"
OUT="${2:?output image path required}"
VOLUUID="${3:-11111111-2222-3333-4444-555555555555}"
VOLNAME="OwnerData"
WORK="$(mktemp -d)"
RAW="$WORK/owner-data.raw.dmg"
SPARSE="$WORK/owner-data.sparseimage"

cleanup() {
  hdiutil detach "$WORK/mnt" >/dev/null 2>&1 || true
  rm -rf "$WORK"
}
trap cleanup EXIT

# 1. Empty container file, attached without mounting, formatted with our UUID.
hdiutil create -size "$SIZE" -fs none -type SPARSE -layout NONE "$SPARSE"
DEV="$(hdiutil attach -nomount -nobrowse "$SPARSE" | awk '{print $1}' | head -n 1)"
test -n "$DEV"
newfs_apfs -U "$VOLUUID" -v "$VOLNAME" "$DEV"
hdiutil detach "$DEV" >/dev/null

# 2. Mount read-write and lay down the Data skeleton usermanagerd expects.
mkdir -p "$WORK/mnt"
hdiutil attach -nobrowse -readwrite -mountpoint "$WORK/mnt" "$SPARSE"
MNT="$WORK/mnt"
for rel in \
  db db/dslocal db/dslocal/nodes db/dslocal/nodes/Default \
  db/dslocal/nodes/Default/users db/dslocal/nodes/Default/groups \
  db/dslocal/nodes/Default/config \
  containers containers/Data containers/Data/System containers/Data/Application \
  containers/Shared containers/Shared/SystemGroup \
  PersonaVolumes preboot root tmp Library \
  keybags keybags/backup \
  mobile mobile/Library mobile/Library/Preferences mobile/Library/Caches \
  mobile/Library/Logs mobile/Containers mobile/Documents mobile/Media mobile/tmp \
  db/lsd; do
  mkdir -p "$MNT/$rel"
done
if [ ! -f "$MNT/keybags/systembag.kb" ]; then
  printf 'bplist00\xd1\x01\x02\x5f\x10\x0fNSKeyedArchiver\xd0\x08\x0b\x13\x00\x00\x00\x00\x00\x00\x01\x01\x00\x00\x00\x00\x00\x00\x00\x03\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x16' \
    > "$MNT/keybags/systembag.kb"
fi
printf 'bplist00\xd0\x08\x00\x00\x00\x00\x00\x00\x01\x01\x00\x00\x00\x00\x00\x00\x00\x01\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x09' \
  > "$MNT/db/lsd/com.apple.lsdidentifiers.plist"
printf 'bplist00\xd0\x08\x00\x00\x00\x00\x00\x00\x01\x01\x00\x00\x00\x00\x00\x00\x00\x01\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x09' \
  > "$MNT/db/lsd/com.apple.lsdschemes.plist"

sync
diskutil info "$MNT" | sed -n 's/.*Volume UUID: *//p' | tee "$WORK/volume-uuid.txt" || true
hdiutil detach "$MNT"

hdiutil convert "$SPARSE" -format UDRW -o "$RAW"
mv "$RAW" "$OUT"
echo "wrote $OUT with volume UUID $VOLUUID"
