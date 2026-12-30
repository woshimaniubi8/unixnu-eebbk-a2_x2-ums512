#!/usr/bin/env python3
"""Source-level regression checks for the native SDHCI storage contract."""

from pathlib import Path
import os
import re
import subprocess
import tempfile


SOURCE = Path(__file__).with_name("NativeSdhciBlock.cpp")


def function_body(source: str, signature: str) -> str:
    start = source.index(signature)
    opening = source.index("{", start)
    depth = 0
    for at in range(opening, len(source)):
        if source[at] == "{":
            depth += 1
        elif source[at] == "}":
            depth -= 1
            if depth == 0:
                return source[opening + 1 : at]
    raise AssertionError(f"unterminated function: {signature}")


def check_sync_behavior(source: str) -> None:
    """Execute the driver's real sync methods against a recording transport."""
    methods = (
        "IOReturn doSynchronizeCache() override",
        "IOReturn doSynchronize(UInt64, UInt64, IOOptionBits) override",
        "IOReturn getWriteCacheState(bool *value) override",
        "IOReturn setWriteCacheState(bool value) override",
    )
    definitions = "\n".join(
        signature.replace(" override", "")
        + " {"
        + function_body(source, signature)
        + "}"
        for signature in methods
    )
    flush = function_body(source, "bool NativeSdhciBlock::storeFlush()")
    # Only the transport is replaced.  Lock assertions catch a flush issued
    # outside the instance gate, and a failed command must reach both APIs.
    harness = r"""
#include <cassert>
#include <cstdint>
using UInt64 = uint64_t;
using IOOptionBits = uint32_t;
using IOReturn = int;
constexpr int kIOReturnSuccess = 0, kIOReturnNotReady = 1;
constexpr int kIOReturnIOError = 2, kIOReturnBadArgument = 3, kIOReturnUnsupported = 4;
constexpr uint32_t kExtCsdFlushCache = 32;
struct IOLock { bool held = false; };
void IOLockLock(IOLock *gate) { assert(gate && !gate->held); gate->held = true; }
void IOLockUnlock(IOLock *gate) { assert(gate && gate->held); gate->held = false; }
struct NativeSdhciBlock {
    IOLock lock;
    IOLock *gate = &lock;
    bool online = false, extCsdRead = false;
    uint8_t extCsdCacheCtrl = 0;
    bool commandResult = true;
    unsigned commands = 0;
    bool commandNoData(uint32_t command, uint64_t argument) {
        assert(gate->held);
        assert(command == 6 && argument == 0x03200100ULL);
        ++commands;
        return commandResult;
    }
    bool storeFlush();
""" + definitions + "\n};\nbool NativeSdhciBlock::storeFlush() {" + flush + r"""
}
int main() {
    NativeSdhciBlock device;
    bool enabled = true;
    assert(device.getWriteCacheState(nullptr) == kIOReturnBadArgument);
    assert(device.getWriteCacheState(&enabled) == kIOReturnNotReady);
    assert(device.doSynchronizeCache() == kIOReturnNotReady);
    assert(device.doSynchronize(0, 1, 0) == kIOReturnNotReady);
    assert(!device.storeFlush());
    device.online = true;
    assert(device.doSynchronizeCache() == kIOReturnIOError);
    assert(device.doSynchronize(0, 1, 0) == kIOReturnIOError);
    device.extCsdRead = true;
    assert(device.getWriteCacheState(&enabled) == kIOReturnSuccess && !enabled);
    assert(device.setWriteCacheState(false) == kIOReturnSuccess);
    assert(device.setWriteCacheState(true) == kIOReturnUnsupported);
    assert(device.doSynchronizeCache() == kIOReturnSuccess);
    assert(device.doSynchronize(0, 1, 0) == kIOReturnSuccess);
    assert(device.commands == 0 && !device.lock.held);
    device.extCsdCacheCtrl = 1;
    assert(device.getWriteCacheState(&enabled) == kIOReturnSuccess && enabled);
    assert(device.setWriteCacheState(true) == kIOReturnSuccess);
    assert(device.setWriteCacheState(false) == kIOReturnUnsupported);
    assert(device.storeFlush() && device.commands == 1 && !device.lock.held);
    assert(device.doSynchronizeCache() == kIOReturnSuccess && device.commands == 2);
    assert(device.doSynchronize(1, 1, 0) == kIOReturnSuccess && device.commands == 3);
    device.commandResult = false;
    assert(device.doSynchronizeCache() == kIOReturnIOError && device.commands == 4);
    assert(device.doSynchronize(0, 1, 0) == kIOReturnIOError && device.commands == 5);
    assert(!device.lock.held);
    device.gate = nullptr;
    assert(!device.storeFlush());
}
"""
    with tempfile.TemporaryDirectory(prefix="sdhci-sync-") as directory:
        root = Path(directory)
        translation_unit = root / "sync.cpp"
        executable = root / ("sync.exe" if os.name == "nt" else "sync")
        translation_unit.write_text(harness, encoding="utf-8")
        subprocess.run(
            [os.environ.get("CXX", "c++"), "-std=c++11", "-Wall", "-Wextra",
             "-Werror", str(translation_unit), "-o", str(executable)],
            check=True,
        )
        subprocess.run([str(executable)], check=True)


def main() -> None:
    source = SOURCE.read_text(encoding="utf-8")
    assert re.search(r"kExtCsdFlushCache\s*=\s*32\s*;", source)
    assert re.search(r"kExtCsdCacheCtrl\s*=\s*33\s*;", source)
    assert re.search(r"kR1SwitchError\s*=\s*1U\s*<<\s*7\s*;", source)

    # The controller and eMMC are handed over with a working timing/width.  Do
    # not issue a partially-qualified CMD6 that can leave them out of sync.
    assert "bbk-emmc-bus" not in source
    assert "switchBusWidthLocked" not in source
    assert "widthTried" not in source

    no_data = function_body(source, "bool NativeSdhciBlock::commandNoData(")
    assert "0x001B0000U" in no_data  # R1b response and DAT0 busy phase
    assert "kR1SwitchError" in no_data
    busy_at = no_data.index("waitCommandIdle(4000)")
    final_status_at = no_data.index("const uint32_t finalStatus = read32(kNormalIntStatus)")
    error_at = no_data.index("const uint16_t error = read16(kErrorIntStatus)")
    clear_at = no_data.index("write32(kNormalIntStatus, 0xFFFFFFFFU)", error_at)
    assert busy_at < final_status_at < error_at < clear_at
    assert "ok = idle && !(finalStatus & kIntError)" in no_data
    assert "static_cast<unsigned>(error)" in no_data

    flush = function_body(source, "bool NativeSdhciBlock::storeFlush()")
    lock_at = flush.index("IOLockLock(gate)")
    command_at = flush.index("commandNoData(6,")
    unlock_at = flush.index("IOLockUnlock(gate)")
    assert "if (!online || !gate || !extCsdRead)" in flush
    assert "(extCsdCacheCtrl & 1U) == 0" in flush
    assert lock_at < command_at < unlock_at
    assert "kExtCsdFlushCache" in flush
    assert "247" not in flush

    sync_cache = function_body(source, "IOReturn doSynchronizeCache() override")
    sync_range = function_body(source, "IOReturn doSynchronize(UInt64, UInt64, IOOptionBits) override")
    for body in (sync_cache, sync_range):
        assert "storeFlush()" in body
        assert "kIOReturnIOError" in body
        assert "online ? kIOReturnSuccess" not in body

    ext_csd = function_body(source, "bool NativeSdhciBlock::readExtCsd()")
    assert "extCsdCacheCtrl = data[kExtCsdCacheCtrl]" in ext_csd
    assert "extCsdRead = sectors != 0 && sectors != 0xFFFFFFFFU" in ext_csd
    assert "return extCsdRead;" in ext_csd
    assert "return native_sdhci_ext_csd_ok != 0;" not in ext_csd

    get_cache = function_body(source, "IOReturn getWriteCacheState(bool *value) override")
    set_cache = function_body(source, "IOReturn setWriteCacheState(bool value) override")
    assert "if (!value) return kIOReturnBadArgument" in get_cache
    assert "*value = (extCsdCacheCtrl & 1U) != 0" in get_cache
    assert "value == ((extCsdCacheCtrl & 1U) != 0)" in set_cache

    data = function_body(source, "bool NativeSdhciBlock::dataCommand(")
    lock_at = data.index("IOLockLock(lock)")
    count_at = data.index("setBlockCountLocked(blocks)")
    unlock_at = data.index("IOLockUnlock(lock)")
    assert lock_at < count_at < unlock_at

    reads = function_body(source, "bool NativeSdhciBlock::readBlocks(")
    assert "controllerLock()" not in reads
    assert "dataCommand(18, lba, blocks)" in reads
    check_sync_behavior(source)
    print("PASS: cache flush, sync completion, per-instance EXT_CSD state, and locked CMD23/CMD18")


if __name__ == "__main__":
    main()
