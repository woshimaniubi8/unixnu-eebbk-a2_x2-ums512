#!/usr/bin/env python3
"""Verify that the compiled ArmCpu image contains its GIC and timer instructions."""
import argparse
from pathlib import Path
import re
import subprocess


def disassemble(path, symbol, objdump):
    import shutil
    tool = shutil.which(objdump) or shutil.which('llvm-objdump')
    if not tool:
        for cand in ('/opt/homebrew/opt/llvm/bin/llvm-objdump', '/usr/local/opt/llvm/bin/llvm-objdump'):
            if Path(cand).exists():
                tool = cand; break
    cmd = [tool, '--disassemble-symbols=' + symbol, str(path)] if tool else ['xcrun', 'llvm-objdump', '--disassemble-symbols=' + symbol, str(path)]
    text = subprocess.check_output(cmd, text=True)
    if "<" + symbol + ">:" not in text:
        raise ValueError("Missing compiled symbol: " + symbol)
    return text.lower()


def check(path, objdump):
    signal = disassemble(path, "__ZN6ArmCpu9signalCPUEP5IOCPU", objdump)
    # Darwin treats a semicolon as an assembler comment. A source-level check
    # cannot prove that the SGI write after the first barrier survived assembly.
    if not re.search(r"dsb\s+ishst[^\n]*\n[^\n]*msr\s+icc_sgi1r_el1,\s*x\d+[^\n]*\n[^\n]*isb", signal):
        raise ValueError("ArmCpu signalCPU lacks the ordered DSB / SGI / ISB sequence")
    wake = disassemble(path, "__ZN6ArmCpu17wakeRedistributorEb", objdump)
    if len(re.findall(r"mrs\s+x\d+,\s*cntvct_el0", wake)) < 2:
        raise ValueError("ArmCpu redistributor timeout lacks its counter reads")
    print("PASS: compiled ArmCpu retains SGI barriers/write and timeout counter reads")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("--objdump", default="llvm-objdump")
    args = parser.parse_args()
    check(args.image, args.objdump)
