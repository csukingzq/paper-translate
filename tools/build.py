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
local = not WIN and sys.argv[1:] == ["--local"]
name_suffix = " 0.3.0" if local else ""
if len(sys.argv) != 1 and not local:
    raise SystemExit("Usage: python -I tools/build.py [--local]")
dist = ROOT / "dist"
dist.mkdir(exist_ok=True)
with tempfile.TemporaryDirectory() as scratch:
    folder = Path(scratch) / ("Paper Translate" + name_suffix + ("" if WIN else ".app"))
    resources = folder if WIN else folder / "Contents/Resources"
    resources.mkdir(parents=True)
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
                        "/out:"+str(launcher),str(ROOT/"tools/Launcher.cs")],check=True)
    else:
        launcher = folder / "Contents/MacOS/PaperTranslate"
        launcher.parent.mkdir()
        info = dict(CFBundleIdentifier="com.csukingzq.papertranslate",
                    CFBundleExecutable="PaperTranslate", CFBundleName="Paper Translate" + name_suffix,
                    CFBundlePackageType="APPL",CFBundleShortVersionString="0.3.0",
                    CFBundleVersion="14",LSMinimumSystemVersion="14.0",NSHighResolutionCapable=True)
        if local:
            info["CFBundleIdentifier"] += ".preview030"
            (resources / "preview").touch()
        subprocess.run(["swiftc","-target","arm64-apple-macos14.0",str(ROOT/"mac/Paper.swift"),
                        "-o",str(launcher)],check=True)
        icons = Path(scratch)/"Paper.iconset"
        icons.mkdir()
        subprocess.run([str(launcher),"--icon",str(icons)],check=True)
        subprocess.run(["iconutil","-c","icns",str(icons),"-o",str(resources/"Paper.icns")],check=True)
        info.update(CFBundleIconFile="Paper.icns", NSPrincipalClass="NSApplication",
                    CFBundleDocumentTypes=[dict(CFBundleTypeName="PDF", CFBundleTypeRole="Viewer",
                                                LSHandlerRank="Alternate", LSItemContentTypes=["com.adobe.pdf"])],
                    NSServices=[dict(NSMenuItem={"default":"翻译 PDF（0.3.0 测试版）" if local else "翻译 PDF"}, NSMessage="translatePDF",
                                     NSPortName=info["CFBundleName"], NSSendFileTypes=["com.adobe.pdf"],
                                     NSSendTypes=["public.file-url","NSFilenamesPboardType"],
                                     NSRequiredContext={})])
        (folder/"Contents/Info.plist").write_bytes(plistlib.dumps(info))
        # swiftc signs only the Mach-O. Seal the complete bundle, including
        # Info.plist and the bundled runtime, after the last resource change.
        subprocess.run(["codesign", "--force", "--sign", "-", "--timestamp=none",
                        str(folder)], check=True)
        verify = ["codesign", "--verify", "--deep", "--strict", "--verbose=2"]
        subprocess.run([*verify, str(folder)], check=True)
        suffix = "-0.3.0-local" if local else ""
        package = dist / f"Paper-Translate-macOS-{platform.machine()}{suffix}.tar.gz"
        with tarfile.open(package, "w:gz") as archive:
            archive.add(folder, arcname=folder.name)

        # Test what reaches the user. Archive extraction must preserve the
        # signatures, symlinks and permissions, even in paths with spaces.
        unpacked = Path(scratch) / "Download check"
        unpacked.mkdir()
        subprocess.run(["/usr/bin/tar", "-xzf", str(package), "-C", str(unpacked)], check=True)
        folder = unpacked / folder.name
        launcher = folder / "Contents/MacOS/PaperTranslate"
        subprocess.run([*verify, str(folder)], check=True)
    env = dict(os.environ, PAPER_TRANSLATE_HOME=str(Path(scratch) / "test-profile"))
    subprocess.run([str(launcher), "--smoke-test"], check=True, timeout=35, env=env)
    if WIN:
        shutil.make_archive(str(dist/"Paper-Translate-Windows-x64"),"zip",scratch,folder.name)
    else:
        resources = folder / "Contents/Resources"
        subprocess.run([str(resources / "python/bin/python3"), "-I", "-B",
                        str(resources / "runtime.py")], input=b'{"operation":"cacheList"}',
                       check=True, timeout=35, env=env)
        subprocess.run([*verify, str(folder)], check=True)
