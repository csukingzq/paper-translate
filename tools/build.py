"""Package a clean relocatable python-build-standalone runtime on its native OS."""
import importlib.metadata
import os
from pathlib import Path
import plistlib
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
WIN = os.name == "nt"
if not WIN and sys.platform != "darwin":
    raise SystemExit("Build on Windows or macOS")
if sys.version_info[:2] != (3, 12) or sys.prefix != sys.base_prefix:
    raise SystemExit("Use uv-managed CPython 3.12 outside a venv")
if {d.metadata["Name"].lower() for d in importlib.metadata.distributions()} - {"pip", "setuptools", "wheel"}:
    raise SystemExit("Use a clean runtime (no third-party packages)")
beta6 = "--beta6" in sys.argv
beta5 = "--beta5" in sys.argv
beta4 = "--beta4" in sys.argv
beta3 = "--beta3" in sys.argv
beta = beta6 or beta5 or beta4 or beta3 or "--beta" in sys.argv
name_suffix = " Beta 6" if beta6 else " Beta 5" if beta5 else " Beta 4" if beta4 else " Beta 3" if beta3 else " Beta 2" if beta else ""
archive_suffix = "-beta.6" if beta6 else "-beta.5" if beta5 else "-beta.4" if beta4 else "-beta.3" if beta3 else "-beta.2" if beta else ""
dist = ROOT / "dist"
dist.mkdir(exist_ok=True)
with tempfile.TemporaryDirectory() as scratch:
    folder = Path(scratch) / ("Paper Translate" + name_suffix + ("" if WIN else ".app"))
    resources = folder if WIN else folder / "Contents/Resources"
    resources.mkdir(parents=True)
    if beta:
        (resources / "beta").touch()
    if beta6:
        (resources / 'beta6').touch()
    if beta5:
        (resources / "beta5").touch()
    if beta4:
        (resources / "beta4").touch()
    if beta3:
        (resources / "beta3").touch()
    for name in ["desktop.py", "runtime.py", "README.md", "LICENSE", "LICENSE-MIT",
                 "THIRD_PARTY_NOTICES.md", *[p.name for p in ROOT.glob("requirements*.txt")]]:
        shutil.copy2(ROOT / name, resources / name)
    shutil.copytree(ROOT / "work", resources / "work", ignore=shutil.ignore_patterns("test_*","__pycache__"))
    shutil.copytree(sys.base_prefix, resources / "python", symlinks=not WIN,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    if WIN:
        csc = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        launcher = folder / "Paper Translate.exe"
        subprocess.run([str(csc),"/nologo","/target:winexe","/r:System.Windows.Forms.dll",
                        *(["/define:BETA6"] if beta6 else ["/define:BETA5"] if beta5 else ["/define:BETA4"] if beta4 else ["/define:BETA3"] if beta3 else ["/define:BETA2"] if beta else []), "/out:"+str(launcher),str(ROOT/"tools/Launcher.cs")],check=True)
    else:
        launcher = folder / "Contents/MacOS/PaperTranslate"
        launcher.parent.mkdir()
        launcher.write_text('#!/bin/sh\nunset PYTHONHOME PYTHONPATH\ncd "$(dirname "$0")/../Resources" || exit 1\nexec ./python/bin/python3 -s -B desktop.py "$@"\n')
        launcher.chmod(0o755)
        (folder/"Contents/Info.plist").write_bytes(plistlib.dumps(dict(
            CFBundleIdentifier="com.csukingzq.papertranslate" + (".beta6" if beta6 else ".beta5" if beta5 else ".beta4" if beta4 else ".beta3" if beta3 else ".beta2" if beta else ""),CFBundleExecutable="PaperTranslate",
            CFBundleName="Paper Translate"+name_suffix,CFBundlePackageType="APPL",CFBundleShortVersionString="0.2.0" if beta else "0.1.3",
            CFBundleVersion="10" if beta6 else "9" if beta5 else "8" if beta4 else "7" if beta3 else "6" if beta else "4",LSMinimumSystemVersion="14.0",NSHighResolutionCapable=True)))
    subprocess.run([str(launcher),"--smoke-test"],check=True,timeout=35,
                   env=dict(os.environ,PAPER_TRANSLATE_HOME=str(Path(scratch)/"test-profile")))
    if WIN:
        shutil.make_archive(str(dist/("Paper-Translate-Windows-x64"+archive_suffix)),"zip",scratch,folder.name)
    else:
        with tarfile.open(dist/f"Paper-Translate-macOS-{platform.machine()}{archive_suffix}.tar.gz","w:gz") as archive:
            archive.add(folder,arcname=folder.name)
