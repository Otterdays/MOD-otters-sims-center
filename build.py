"""One-command build & deploy pipeline for Otter's Sims Center (Sims 4 Patch 1.130 / Python 3.7).

What it does:
  1. Ensures an isolated Python 3.7.9 embeddable compiler exists in .tools/py37 (downloaded once).
  2. Compiles mod/otters_sims_center/*.py into genuine Python 3.7 .pyc bytecode.
  3. Packages bytecode into dist/OttersSimsCenter.ts4script (verified with Python 3.7 magic 420d0d0a).
  4. Generates & verifies dist/OttersSimsCenter.package (DBPF 2.1 + Interaction XML + STBL v5).
  5. Deploys both files into:
       %USERPROFILE%\\Documents\\Electronic Arts\\The Sims 4\\Mods\\OttersSimsCenter\\
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
TOOLS_DIR = os.path.join(ROOT, ".tools")
PY37_DIR = os.path.join(TOOLS_DIR, "py37")
PY37_EXE = os.path.join(PY37_DIR, "python.exe")
PY37_URL = "https://www.python.org/ftp/python/3.7.9/python-3.7.9-embed-amd64.zip"

MOD_SRC_DIR = os.path.join(ROOT, "mod")
DIST_DIR = os.path.join(ROOT, "dist")
BUILD_STAGE_DIR = os.path.join(ROOT, ".build_pyc")

SIMS4_MODS_DIR = os.path.join(
    os.path.expanduser("~"),
    "Documents",
    "Electronic Arts",
    "The Sims 4",
    "Mods",
    "OttersSimsCenter",
)

PY37_MAGIC = b"\x42\x0d\x0d\x0a"


def ensure_python37() -> str:
    """Download and unpack Python 3.7.9 embeddable into .tools/py37 if not already present."""
    if os.path.isfile(PY37_EXE):
        return PY37_EXE

    os.makedirs(PY37_DIR, exist_ok=True)
    zip_path = os.path.join(TOOLS_DIR, "python-3.7.9-embed-amd64.zip")
    print(f"[1/4] Downloading Python 3.7.9 embeddable compiler from python.org...")
    urllib.request.urlretrieve(PY37_URL, zip_path)

    with zipfile.ZipFile(zip_path, "r") as zf:
        zf.extractall(PY37_DIR)
    os.remove(zip_path)

    if not os.path.isfile(PY37_EXE):
        raise RuntimeError(f"Failed to extract Python 3.7.9 to {PY37_DIR}")

    ver = subprocess.check_output([PY37_EXE, "--version"], text=True).strip()
    print(f"      Ready: {ver} ({PY37_EXE})")
    return PY37_EXE


def compile_ts4script(py37_exe: str) -> str:
    """Compile mod/otters_sims_center/*.py with Python 3.7 and pack into .ts4script."""
    print("[2/4] Compiling Python 3.7 bytecode for OttersSimsCenter.ts4script...")
    if os.path.isdir(BUILD_STAGE_DIR):
        shutil.rmtree(BUILD_STAGE_DIR)
    os.makedirs(BUILD_STAGE_DIR, exist_ok=True)
    os.makedirs(DIST_DIR, exist_ok=True)

    # Compile all .py files using Python 3.7's py_compile into mirrored package structure
    compile_code = r"""
import json
import os, py_compile, sys

src_root = sys.argv[1]
out_root = sys.argv[2]
compiled = []

for dirpath, _, filenames in os.walk(src_root):
    for fn in sorted(filenames):
        if not fn.endswith(".py"):
            continue
        src_file = os.path.join(dirpath, fn)
        rel = os.path.relpath(src_file, src_root)
        cfile = os.path.join(out_root, rel + "c")
        os.makedirs(os.path.dirname(cfile), exist_ok=True)
        py_compile.compile(src_file, cfile=cfile, dfile=rel.replace("\\", "/"), doraise=True, optimize=1)
        compiled.append(rel + "c")

print("COMPILED_COUNT:", len(compiled))
for item in compiled:
    print("  +", item)
"""
    res = subprocess.run(
        [py37_exe, "-c", compile_code, MOD_SRC_DIR, BUILD_STAGE_DIR],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        print(res.stdout)
        print(res.stderr, file=sys.stderr)
        raise RuntimeError("Python 3.7 compilation failed! Fix syntax errors above.")
    print(res.stdout.strip())

    # Pack .pyc files into dist/OttersSimsCenter.ts4script (standard zip)
    out_script = os.path.join(DIST_DIR, "OttersSimsCenter.ts4script")
    pyc_count = 0
    with zipfile.ZipFile(out_script, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for dirpath, _, filenames in os.walk(BUILD_STAGE_DIR):
            for fn in sorted(filenames):
                if not fn.endswith(".pyc"):
                    continue
                full = os.path.join(dirpath, fn)
                arcname = os.path.relpath(full, BUILD_STAGE_DIR).replace("\\", "/")
                with open(full, "rb") as f:
                    header = f.read(4)
                if header != PY37_MAGIC:
                    raise RuntimeError(
                        f"Unexpected bytecode magic in {arcname}: {header.hex()} (expected {PY37_MAGIC.hex()})"
                    )
                zf.write(full, arcname)
                pyc_count += 1

    shutil.rmtree(BUILD_STAGE_DIR, ignore_errors=True)
    print(f"      Verified {pyc_count} Python 3.7 .pyc module(s) in {out_script}")
    return out_script


def build_package() -> str:
    """Build and verify dist/OttersSimsCenter.package."""
    print("[3/4] Building & verifying OttersSimsCenter.package (DBPF 2.1 + STBL v5)...")
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    from package_builder import build_otters_package

    out_pkg = os.path.join(DIST_DIR, "OttersSimsCenter.package")
    info = build_otters_package(out_pkg)
    print(f"      Verified package: {info}")
    return out_pkg


def deploy(script_path: str, pkg_path: str) -> None:
    """Copy compiled .ts4script, .package, and auto-launched overlay_hud.py into Mods folder."""
    print(f"[4/4] Deploying to {SIMS4_MODS_DIR}...")
    os.makedirs(SIMS4_MODS_DIR, exist_ok=True)
    locked = []
    for src in (script_path, pkg_path):
        dst = os.path.join(SIMS4_MODS_DIR, os.path.basename(src))
        try:
            shutil.copy2(src, dst)
        except PermissionError:
            locked.append(os.path.basename(src))

    # Bundle overlay_hud.py + exact pythonw.exe path so Sims 4 auto-launches it silently
    hud_src = os.path.join(ROOT, "hud", "overlay_hud.py")
    shutil.copy2(hud_src, os.path.join(SIMS4_MODS_DIR, "overlay_hud.py"))

    py_dir = os.path.dirname(sys.executable)
    pyw_path = os.path.join(py_dir, "pythonw.exe")
    if not os.path.isfile(pyw_path):
        pyw_path = shutil.which("pythonw") or sys.executable
    runtime_path = os.path.join(SIMS4_MODS_DIR, "hud_runtime.json")
    with open(runtime_path, "w", encoding="utf-8") as f:
        json.dump({"pythonw": pyw_path}, f, indent=2)

    if locked:
        print(f"      Note: {', '.join(locked)} locked by running Sims 4 (unchanged .package is fine; restart Sims 4 if .ts4script was locked).")
    else:
        print("      Deployed OttersSimsCenter.ts4script, OttersSimsCenter.package, & auto-HUD!")
    print(f"      Auto-HUD runtime: {pyw_path}")


def main() -> None:
    py37 = ensure_python37()
    script_path = compile_ts4script(py37)
    pkg_path = build_package()
    if "--no-deploy" not in sys.argv:
        deploy(script_path, pkg_path)
    print("\nAll done! Just launch The Sims 4 — the HUD auto-opens & auto-closes with the game.")


if __name__ == "__main__":
    main()
