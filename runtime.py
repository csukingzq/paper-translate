"""Application paths, persistent preferences and on-demand engine installation."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

APP = Path(__file__).resolve().parent
sys.path.insert(0, str(APP / "work"))
from cli import exclusive
from engine_config import model_config, output_format

WINDOWS = os.name == "nt"
PROFILE = "Paper Translate 0.3.1" if (APP/"preview").is_file() else "Paper Translate"
DATA = Path(os.environ.get("PAPER_TRANSLATE_HOME") or (
    Path(os.environ["LOCALAPPDATA"]) / "Paper Translate" if WINDOWS else
    Path.home() / "Library/Application Support" / PROFILE))
CONFIG = DATA / "config.json"
MIRRORS = ("https://pypi.tuna.tsinghua.edu.cn/simple", "https://pypi.org/simple")


def save_config(values):
    DATA.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=DATA, delete=False) as out:
        json.dump(values, out, ensure_ascii=False)
    Path(out.name).replace(CONFIG)


def engine_python(recognition):
    return DATA / (".venv-mineru" if recognition else ".venv") / (
        "Scripts/python.exe" if WINDOWS else "bin/python")


def status(message):
    print(json.dumps({"type":"progress","value":{"stage":message}}), flush=True)


def fingerprint(base, files):
    return hashlib.sha256(str(base).encode() + sys.version.encode() +
                          b"".join((APP / f).read_bytes() for f in files)).hexdigest()


def prepare(recognition):
    files = ["requirements-mineru.txt", "requirements-mineru-render.txt"] if recognition else [
        "requirements.txt", "requirements-engine.txt"]
    marker = engine_python(recognition).parent.parent / "paper-runtime"
    # A moved application can invalidate a virtual environment's base interpreter.
    expected = fingerprint(sys.base_prefix, files)
    python = engine_python(recognition)
    if python.exists() and marker.exists() and marker.read_text() == expected:
        return python
    name = "MinerU" if recognition else "PDF2zh"
    status("正在准备 " + name + " 运行环境")
    subprocess.run([sys.executable, "-m", "venv", str(marker.parent)], check=True, stdout=sys.stderr)
    args = [str(python), "-m", "pip", "install", "--disable-pip-version-check",
            "--no-input", "--timeout", "25", "--retries", "1"]
    for filename in (files[:1] if recognition else files):
        args += ["-r", str(APP / filename)]
    for mirror in MIRRORS:
        if subprocess.run([*args, "-i", mirror], stdout=sys.stderr).returncode == 0:
            break
    else:
        raise RuntimeError(name + " 安装失败，请检查网络和磁盘空间后重试。")
    probe = ("from mineru.parser import parse; from mineru.render import render_pdf" if recognition
             else "import pymupdf; from pdf2zh_next.high_level import do_translate_async_stream")
    subprocess.run([str(python), "-c", probe], check=True, stdout=sys.stderr)
    marker.write_text(expected)
    return python


def run():
    if sys.platform == "darwin":
        # Child interpreters also import stdlib and worker code from the
        # signed app. Keep bytecode caches outside the sealed bundle.
        os.environ["PYTHONPYCACHEPREFIX"] = str(DATA / "runtime" / "pycache")
    request = json.load(sys.stdin)
    operation = request.get("operation", "translate")
    if operation in ("cacheList","cacheClear"):
        import cli
        print(json.dumps(cli.execute(dict(request,dataDir=str(DATA)))))
        return 0
    if operation=="save":
        model_config(request["settings"])
        with exclusive(DATA / "jobs"):
            save_config(request["settings"])
        return 0
    request.update(besideSource=True)
    request.setdefault("outputFormat","mono")
    recognition = request.pop("recognition")
    preferences = request.pop("settings")
    model_config(preferences)
    preferences["outputFormat"] = output_format(request)
    request.update(dataDir=str(DATA), configPath=str(CONFIG), events=True)
    for name in ("API_KEY", "MODEL", "BASE_URL", "LANG_IN", "LANG_OUT"):
        os.environ.pop("DSH_PDF_" + name, None)
    os.environ.update(PYTHONUTF8="1", PYTHONIOENCODING="utf-8", DSH_PDF_RUNTIME_DIR=str(DATA / "runtime"))
    # Hold the application lock until both stages finish. A second window
    # must not change the endpoint/key while an active job is reading them.
    with exclusive(DATA / "jobs"):
        save_config(preferences)
        python = prepare(False)
        if recognition:
            prepare(True)
        if request.get("objectLayout"):
            request["visualRepair"] = True
            try:
                prepare(True)
            except (OSError, RuntimeError, subprocess.SubprocessError):
                status("视觉引擎暂不可用，继续原生翻译")
                request["visualRepair"] = False
                request["visionUnavailable"] = True
        script = APP / "work" / ("mineru_cli.py" if recognition else "cli.py")
        completed = subprocess.run([str(python), "-u", str(script)],
                                   input=json.dumps(request).encode())
        return completed.returncode


if __name__ == "__main__":
    try:
        if not WINDOWS and os.getpgrp()!=os.getpid():
            os.setpgid(0,0)
        sys.exit(run())
    except Exception as error:
        print(json.dumps({"type":"error","error":str(error)}), flush=True)
        sys.exit(1)
