#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Compile the A2 CPU completion hook with a synthetic clock. Run with CXX=g++."""
import os
from pathlib import Path
import random
import subprocess
import tempfile
import unittest


SOURCE = Path(__file__).resolve().parents[2] / 'drivers/A2GopDisplay/A2GopLifecycle.cpp'
# Match the Darwin arm64 integer ABI for the kernel printf format checks.
STUBS = r'''
#include <stdio.h>
#include <stdlib.h>
#if defined(__MINGW32__) && !defined(__MINGW64_VERSION_MAJOR)
// MinGW.org GCC checks bare printf against MSVCRT even with ANSI stdio enabled.
// Use its C99 entry point so -Werror still validates the kernel's %llu fields.
#define printf __mingw_printf
#endif
using uint64_t = unsigned long long;
using uint32_t = unsigned int;
static volatile uint64_t vsyncEvents[6];
static volatile unsigned vsyncHz = 60;
static volatile uint32_t native_legacy_swap_accepted_count = 0xfffffff0U;
static volatile uint32_t native_legacy_swap_rejected_count = 0xfffffffeU;
static volatile uint32_t native_legacy_retirement_calls = 0xfffffff0U;
static void PE_parse_boot_argn(const char *, unsigned *enabled, unsigned) { *enabled = 0; }
static void *ml_io_map(uint64_t, unsigned) { abort(); }
static void absolutetime_to_nanoseconds(uint64_t ticks, uint64_t *ns) { *ns = ticks * 100; }
'''
DRIVER = r'''
int main() {
    uint64_t now = 0, frame = 0;
    char line[32];
    while (fgets(line, sizeof line, stdin)) {
        uint64_t us = strtoull(line, nullptr, 10);
        ++frame;
        now += us * 10;
        vsyncEvents[1] = vsyncEvents[1] + 3;
        if (!(frame % 10)) vsyncEvents[3] = vsyncEvents[3] + 1;
        native_legacy_swap_accepted_count = native_legacy_swap_accepted_count + 1;
        if (!(frame % 30)) native_legacy_swap_rejected_count = native_legacy_swap_rejected_count + 1;
        native_legacy_retirement_calls = native_legacy_retirement_calls + 1;
        native_legacy_cpu_present_timing(now - 80000, now - 79000, now - 50000,
            now - 50000, now, 9338816, 9338880);
    }
}
'''


class TestCadence(unittest.TestCase):
    def test_sample_padded_copy(self):
        text = SOURCE.read_text(encoding='utf-8')
        start = text.index('void a2_observe_bgra_copy(')
        end = text.index('static uint64_t elapsedMicroseconds(', start)
        stubs = STUBS.split('static volatile uint64_t vsyncEvents')[0] + r'''
static uint64_t stamp = 0;
static uint64_t mach_absolute_time() { return stamp; }
static void absolutetime_to_nanoseconds(uint64_t ticks, uint64_t *ns) { *ns = ticks; }
'''
        driver = r'''
int main() {
    uint32_t src[50][64] = {}, dst[50][50] = {};
    src[16][16] = dst[16][16] = 0xffffffff;
    src[48][16] = dst[48][16] = 0xff000000;
    src[48][48] = dst[48][48] = 0xff002345;
    for (unsigned i = 1; i <= 17; ++i) {
        if (i == 16) dst[48][48] = 0;
        stamp += i == 17 ? 250000000 : 16000000;
        a2_observe_bgra_copy(src, sizeof(src[0]), dst, sizeof(dst[0]), 50, 50, 0x42475241, 0);
    }
}
'''
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'sample.cpp'
            exe = Path(tmp) / ('sample.exe' if os.name == 'nt' else 'sample')
            source.write_text(stubs + text[start:end] + driver, encoding='utf-8')
            subprocess.run([os.environ.get('CXX', 'c++'), '-std=c++14', '-O2', '-Wall',
                            '-Wextra', '-Werror', '-D__USE_MINGW_ANSI_STDIO=1', str(source),
                            '-o', str(exe)], check=True)
            lines = subprocess.check_output([str(exe)], text=True).splitlines()
        self.assertEqual(lines, [
            f'A2 bgra n={n} format=42475241 planes=0 samples=4 mismatch={diff} white=1 black=2 alpha0=1'
            for n, diff in [(1, 0), (16, 1), (17, 1)]])

    def test_window(self):
        text = SOURCE.read_text(encoding='utf-8')
        start = text.index('static uint64_t elapsedMicroseconds(')
        end = text.index('__attribute__((noinline)) void native_legacy_transfer_observed', start)
        rng = random.Random(146)
        # Frame 1 is the anchor. Include a >32-bit pause, threshold boundaries,
        # and a trailing partial window that must not emit an extra summary.
        inputs = [10000] + [50000] * 119
        inputs += list(range(120000, 0, -1000))[:100] + [249999, 250000, 2**33] + [50000] * 17
        inputs += [250000] * 120 + [16667] + [400000] * 119
        inputs += [rng.randint(10000, 340000) for _ in range(25 * 120 + 43)]
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'cadence.cpp'
            exe = Path(tmp) / ('cadence.exe' if os.name == 'nt' else 'cadence')
            source.write_text(STUBS + text[start:end] + DRIVER, encoding='utf-8')
            subprocess.run([os.environ.get('CXX', 'c++'), '-std=c++14', '-O2', '-Wall',
                            '-Wextra', '-Werror', '-D__USE_MINGW_ANSI_STDIO=1', str(source),
                            '-o', str(exe)], check=True)
            output = subprocess.run([str(exe)], input='\n'.join(map(str, inputs)) + '\n',
                                    text=True, capture_output=True, check=True).stdout.splitlines()
        summary = [line for line in output if line.startswith('M151W ')]
        details = [line for line in output if line.startswith('M151X ')]
        samples = [line for line in output if line.startswith('M151 display: cpu ')]
        self.assertEqual(len(summary), len(inputs) // 120)
        self.assertEqual(len(details), len(summary))
        self.assertEqual(len(samples), len(summary) + 12)
        self.assertEqual(len(output), len(summary) + len(details) + len(samples))
        for line in output:
            self.assertLessEqual(len(line.encode('ascii')) + 2, 255)
        self.assertTrue(samples[0].endswith('interval_us=0'))
        self.assertTrue(samples[11].endswith('interval_us=50000'))
        # Check the longest possible records, even if no test input reaches
        # every upper bound at once. Reserve two bytes for CRLF on the wire.
        limits = dict(n=120, gap_ge_250ms=120, active_n=120,
                      active_p50_us=249999, active_p95_us=249999, active_p99_us=249999,
                      hz=2**32 - 1, accepted=2**32 - 1, rejected=2**32 - 1, retired=2**32 - 1)
        for line in (summary[0], details[0]):
            fields = line.split()
            keys = [entry.split('=')[0] for entry in fields[1:]]
            longest = fields[0] + ''.join(f' {k}={limits.get(k, 2**64 - 1)}' for k in keys)
            self.assertLessEqual(len(longest.encode('ascii')) + 2, 255, msg=longest)
        for index, (line, detail) in enumerate(zip(summary, details), 1):
            at = index * 120
            previous = max(1, at - 120)
            values = sorted(inputs[previous:at])
            short = [v for v in values if v < 250000]
            expected = dict(frame=at, n=len(values), wall_us=sum(values), busy_us=8000 * len(values),
                            max_us=max(values), gap_ge_250ms=len(values) - len(short),
                            gap_us=sum(values) - sum(short), active_n=len(short), hz=60,
                            ticks=len(values) * 3, late=12, accepted=len(values), rejected=4,
                            retired=len(values))
            for label, data in [('', values), ('active_', short)]:
                for pct in [50, 95, 99]:
                    rank = -(-len(data) * pct // 100)
                    expected[f'{label}p{pct}_us'] = data[rank - 1] if data else 0
            actual = {k: int(v) for k, v in (entry.split('=') for entry in line.split()[1:])}
            extra = {k: int(v) for k, v in (entry.split('=') for entry in detail.split()[1:])}
            self.assertEqual(actual.keys() & extra.keys(), {'frame'})
            self.assertEqual(actual['frame'], extra['frame'])
            actual.update(extra)
            self.assertEqual(actual, expected, msg=f'at frame {at}')


if __name__ == '__main__':
    unittest.main()
