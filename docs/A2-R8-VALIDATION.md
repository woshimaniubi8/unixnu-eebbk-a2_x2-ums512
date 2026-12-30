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

## R8 device findings and R9 correction

R8 boot image ac40d868c81a0cd43eb6fdae79c551a71c45b8078bc35e3c22dd97a03a6714b4 passed full partition readback. It still has UI faults and CPUs 1–3 remain offline. UART CPU1 sequence B2JRbj proves PSCI entered EL2 and reached the point immediately before writing SCTLR_EL1. CPU2/3 sequences interleave but show the same EL2 entry and last pre-MMU stages. Publishing the complete bootstrap page alone did not resolve startup.

R9 reuses the existing BootShim EL2-to-EL1h return and U-Boot/Linux architectural EL2 setup before entering XNU reset code. It retains the PSCI arguments and firmware CNTVOFF, permits the EL1 native GICv3 interface, and explicitly stops unsupported exception levels. A successful return emits n1/o1/p1. Enabled assembly compilation/disassembly passed; the first reset block ends at 0x1ac, with original exception vectors and reset_vector offsets retained. Device validation is pending.

The 32 R8 timer samples all had CTL=1 and positive TVAL after EOI; the next interrupt had CTL=5 and a negative TVAL. In 29 of 31 gaps the comparison value changed again outside the IRQ handler. This rules out repeated delivery of the unchanged timer condition for those samples; the source of short reprogrammed deadlines remains under investigation.

Two backboardd faults now have instruction bytes matching the shipped Viva image at unique offsets 0x328410 and 0x379958. The first dereferences a null parent context through x21; the second stores through x19=0. The dyld tail window did not include Viva, so its runtime UUID has not been observed. Source-level ownership still requires verification.
