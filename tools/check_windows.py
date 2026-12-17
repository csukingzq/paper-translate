"""On an isolated Windows CI user, exercise both commands from the release ZIP."""
import ctypes
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import winreg
import zipfile

ROOT = Path(__file__).resolve().parents[1]
VERB = r"Software\Classes\SystemFileAssociations\.pdf\shell\PaperTranslate\command"


def registered():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,VERB) as key:
            return winreg.QueryValueEx(key, "")[0]
    except FileNotFoundError:
        return None


def wait_for(predicate, seconds=45):
    until=time.monotonic()+seconds
    while time.monotonic()<until:
        if predicate():
            return
        time.sleep(.5)
    raise TimeoutError("Windows activation failed")


def run():
    assert os.environ.get("GITHUB_ACTIONS")=="true" and not registered()
    base = Path(tempfile.mkdtemp(prefix="Paper test ")).resolve()
    with zipfile.ZipFile(ROOT/"dist/Paper-Translate-Windows-x64.zip") as z:
        z.extractall(base)
    app=base/"Paper Translate"
    with zipfile.ZipFile(app/"Explorer.msix") as z:
        z.extract("Translate.dll",base)
    exe=app/"Paper Translate.exe"
    os.environ["PAPER_TRANSLATE_HOME"]=str(Path(os.environ["LOCALAPPDATA"])/"Paper Translate")
    os.environ.pop("PAPER_TEST_IMAGE",None)
    runtime=(app/"runtime.py").read_bytes()
    # Test only the transport here. The engine and original runtime are
    # tested separately; never publish this instrumented extraction.
    (app/"runtime.py").write_text("""import json,sys,pathlib
r=json.load(sys.stdin)
p=pathlib.Path(r['pdf'])
p.with_suffix('.json').write_text(json.dumps([r['pdf'],r['objectLayout'],r['outputFormat']]))
print(json.dumps({'type':'result','value':{'output':str(p)}}))
""")
    home=Path(os.environ["PAPER_TRANSLATE_HOME"])
    home.mkdir()
    (home/"config.json").write_text(json.dumps(dict(base_url="http://127.0.0.1",model="test",api_key="fixture")))
    first=subprocess.Popen([str(exe)])
    wait_for(registered)
    print("Windows command:",registered(),flush=True)
    assert registered().endswith('" --translate "%1"') and Path(registered().split('"')[1]).samefile(exe)
    print("First launch registered per-user PDF verb",flush=True)
    subprocess.run(["cl","/nologo","/EHsc","/utf-8",str(ROOT/"windows/MenuProbe.cpp"),
                    "/link","shell32.lib","ole32.lib"],cwd=base,check=True)
    register=subprocess.run(["powershell.exe","-NoProfile","-NonInteractive","-Command",
        "$ErrorActionPreference='Stop'; Add-AppxPackage -Path (Join-Path $pwd 'Explorer.msix') -AllowUnsigned; "
        "(Get-AppxPackage Csukingzq.PaperTranslate.Explorer).PackageFullName"],cwd=app)
    print("Windows MSIX registration exit",register.returncode,flush=True)
    choices=["classic","native"]
    if register.returncode==0: choices.append("registered")
    for name in choices:
        pdf=base/(name+" 中文 (1) & 2.pdf")
        pdf.write_bytes(b"%PDF-1.4\n%%EOF")
        if name=="classic":
            open_file=ctypes.windll.shell32.ShellExecuteW
            open_file.restype=ctypes.c_void_p
            assert open_file(None,"PaperTranslate",str(pdf),None,None,1)>32
        else:
            subprocess.run([str(base/"MenuProbe.exe"),"--registered" if name=="registered" else str(base/"Translate.dll"),str(pdf)],check=True)
        target=pdf.with_suffix(".json")
        wait_for(target.exists)
        assert json.loads(target.read_text())==[str(pdf),True,"mono"]
        print(name,"PDF path, engine and output verified",flush=True)
    (app/"runtime.py").write_bytes(runtime)
    if os.environ.get("PAPER_TEST_SETTINGS_IMAGE"):
        subprocess.run([str(exe),"--smoke-test"],check=True,timeout=45)
        assert registered()
        print("Native checkbox opt-out, relaunch and opt-in verified")
    subprocess.run(["taskkill","/im","PaperTranslate.exe","/T","/F"],capture_output=True)
    first.wait(timeout=15)


if __name__=="__main__":
    run()
