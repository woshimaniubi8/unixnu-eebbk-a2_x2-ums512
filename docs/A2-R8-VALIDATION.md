# A2/X2 R8 candidate

R7 kernel 084408cbea0b484f233a3602d95bdbebe8bb50d67b3330d97d1502e3a7925f4f was flashed and its full boot partition readback matched. It did not resolve the desktop faults.

## Evidence and changes

- CPUs 1–3 returned PSCI success but never reached initCPU; their published step stayed at 4. The MMU-off path reads cpu_ttep and sysreg_restore before const_boot_args in the same 16 KiB page. The former cache clean started at const_boot_args, leaving the preceding values outside its range. R8 publishes the complete bootstrap page. This fixes a measured range defect; device startup still requires validation.
- Bounded physical UART reset markers distinguish PSCI entry, MPIDR lookup, handler dispatch and MMU enable. They use the board SEC UART register layout and preserve the original vector offsets. The build propagates the existing BBK memory gate to start.s; C flags alone did not enable these markers.
- R7 observed exact GPU user-client denials for five wallpaper services. The allowlist includes only those measured names. Existing privilege checks and exact matching remain active.
- The signed native Metal probe requires three arguments. R8 caches that exact job and packages its matching executable and metallib. CI builds without an addon still remove the job. Original service policies and cache pins remain checked.
- Backboardd abort evidence records PC/LR bytes, mappings and actual dyld image load addresses/UUIDs for its first four faults. It does not alter exception delivery.
- One 32-sample CPU0 timer window records the virtual timer before/after rtclock_intr and after EOI. IRQs only write memory; platform polling prints the completed window. Timer and GIC programming are unchanged.

## Validation scope

The publication, timer and platform changes passed isolated compilation with the real R7 arm64 build commands. Enabled reset assembly compilation/disassembly found six UART writes, exception vectors at 0x200/0x280/0x300/0x380 and reset_vector at 0x400. The abort patch applied and compiled against generated R7 XNU. New diagnostics add no fallback or simulated GPU results.

Full R8 build, boot readback and runtime/UI validation are pending. Compilation or a standalone Metal test alone does not qualify the system renderer or Settings.
