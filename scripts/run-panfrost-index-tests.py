#!/usr/bin/env python3
"""Test the staged Mesa draw order without building or executing an image."""
import argparse
import ast
from pathlib import Path
import shutil
import subprocess
import tempfile

PIN = "8e87a503ebd91408c88596d1b9eeb5f4c0b2088d"
PREFIX = "src/gallium/drivers/panfrost/"
NAMES = {"pan_context.h", "pan_helpers.c", "pan_cmdstream.c"}


def staged_sources(root, mesa):
    source = {}
    baseline = {}
    tree = ast.parse((root / "scripts/prepare-mali-metal-source.py").read_text())
    prepare = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "prepare")
    for node in prepare.body:
        if not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
                and isinstance(node.value.func, ast.Name) and node.value.func.id == "edit"
                and isinstance(node.value.args[0], ast.Constant)):
            continue
        path = node.value.args[0].value
        name = Path(path).name
        if not path.startswith("mesa/src/" + PREFIX) or name not in NAMES:
            continue
        if name in source:
            raise RuntimeError("Duplicate source edit: " + name)
        text = subprocess.check_output(
            ["git", "-C", str(mesa), "show", PIN + ":" + PREFIX + name], text=True)
        baseline[name] = text
        for old, new, count in ast.literal_eval(node.value.args[1]):
            if text.count(old) != count:
                raise RuntimeError("Source drift: " + name)
            text = text.replace(old, new)
        if "panfrost_get_index_buffer_bounded" in text:
            raise RuntimeError("Bounded index mapping still acquires a batch: " + name)
        source[name] = text
    if source.keys() != NAMES:
        raise RuntimeError("Incomplete staged source coverage")
    return source, baseline


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mesa", type=Path, help="Local pinned Mesa git source repository")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    compiler = shutil.which("clang")
    if not compiler:
        raise SystemExit("clang is required")
    fixed, baseline = staged_sources(root, args.mesa.resolve())
    with tempfile.TemporaryDirectory(prefix="panfrost-index-") as temporary:
        work = Path(temporary)
        for old, sources in ((True, baseline), (False, fixed)):
            text = sources["pan_cmdstream.c"]
            start = text.index("static void\npanfrost_multi_draw_direct(")
            end = text.index("\nstatic void", start + 12)
            (work / "pan-multidraw.inc").write_text(text[start:end])
            binary = work / ("legacy" if old else "fixed")
            command = [compiler, "-std=c11", "-Wall", "-Wextra", "-Werror",
                       "-fsanitize=address,undefined", "-I", str(work)]
            if old:
                command.append("-DLEGACY")
            subprocess.run([*command, str(root / "scripts/tests/test-panfrost-index-order.c"),
                            "-o", str(binary)], check=True)
            result = subprocess.run([str(binary)], cwd=work, text=True, capture_output=True)
            if old:
                if result.returncode == 0 or "index scan retired the batch after prepare_draw" not in result.stderr:
                    raise RuntimeError("Baseline did not reproduce the stale prepared batch")
                print("PASS: pinned baseline reproduces the retired batch at draw time.")
            else:
                result.check_returncode()
                print(result.stdout.strip())


if __name__ == "__main__":
    main()
