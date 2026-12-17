"""Build the .NET WinUI desktop frontend alongside the relocatable engine."""
import os
from pathlib import Path
import shutil
import struct
import subprocess

ROOT = Path(__file__).resolve().parents[1]
WIN = ROOT / "windows"


def frontend(folder):
    icon = WIN / "Paper.ico"
    image = (WIN / "Mark.png").read_bytes()
    icon.write_bytes(struct.pack("<HHHBBBBHHII",0,1,1,128,128,0,0,1,32,len(image),22)+image)
    subprocess.run(["dotnet","build",str(WIN/"PaperTranslate.csproj"),"-c","Release",
                    "-p:Platform=x64","-r","win-x64","--self-contained","true"], check=True)
    build = next((WIN/"bin/x64/Release").glob("*/win-x64/PaperTranslate.exe")).parent
    shutil.copytree(build,folder/"ui",ignore=shutil.ignore_patterns("*.pdb"))
    for f in (folder/"ui").rglob("*"):
        if f.suffix in (".pri",".xbf") and f.name.lower() in ("mainwindow.xbf","app.xbf","resources.pri","papertranslate.pri"):
            print(f.relative_to(folder))
    shutil.copyfile(icon,folder/"ui/Paper.ico")
    launcher = folder / "Paper Translate.exe"
    csc = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    subprocess.run([str(csc),"/nologo","/target:winexe","/r:System.Windows.Forms.dll",
                    "/win32icon:"+str(icon),"/out:"+str(launcher),str(ROOT/"tools/Launcher.cs")],check=True)
    return launcher


def extension(folder):
    import tempfile
    kits = Path(os.environ["ProgramFiles(x86)"])/"Windows Kits/10/bin"
    makeappx = sorted(kits.glob("*/x64/makeappx.exe"))[-1]
    with tempfile.TemporaryDirectory() as directory:
        base = Path(directory)
        stage = base/"package"
        stage.mkdir()
        for name in ("AppxManifest.xml","Mark.png"):
            shutil.copyfile(WIN/name,stage/name)
        for flags,name in [(["/LD"],"Translate.dll"),(["/DLAUNCHER"],"Open.exe")]:
            subprocess.run(["cl.exe","/nologo","/std:c++17","/EHsc","/O2","/MT","/utf-8",
                            *flags,str(WIN/"Shell.cpp"),"/Fe:"+str(stage/name),"/link",
                            "/implib:"+str(base/"shell.lib"),"advapi32.lib","shlwapi.lib",
                            "ole32.lib","runtimeobject.lib","user32.lib"],cwd=base,check=True)
        subprocess.run([str(makeappx),"pack","/d",str(stage),"/p",str(folder/"Explorer.msix"),"/o"],check=True)
