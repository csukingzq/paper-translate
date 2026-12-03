"""Native desktop review. Run from the repository root with Pillow installed."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tkinter as tk
from tkinter import font
from unittest.mock import MagicMock, patch

from PIL import ImageGrab
import desktop

out = Path("ui-review")
out.mkdir(exist_ok=True)


def shot(window, name):
    window.update()
    window.lift()
    window.after(350)
    window.update()
    x, y = window.winfo_rootx(), window.winfo_rooty()
    subprocess.run(["import","-window",str(window.winfo_id()),str(out / (name + ".png"))],check=True)
    from PIL import Image
    image = Image.open(out / (name + ".png")).convert("RGB")
    assert len(image.resize((40, 40)).getcolors(1600)) > 4, "Screenshot has no visible controls"
    image.save(out / (name + ".png"))


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


with tempfile.TemporaryDirectory() as tmp:
    folder = Path(tmp)
    original = folder / "before.py"
    original.write_bytes(Path("before_ui.py").read_bytes())
    spec = importlib.util.spec_from_file_location("before", original)
    before = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(before)
    root = tk.Tk()
    app = before.Window(root)
    shot(root, "01-before")
    root.destroy()

    root = tk.Tk()
    app = desktop.Window(root)
    shot(root, "02-after")
    assert app.stop.instate(["disabled"])
    with patch.object(desktop.messagebox, "showerror") as error:
        app.start.invoke()
        assert "PDF" in error.call_args.args[1]
    pdf = folder / "sample.pdf"
    pdf.write_bytes(b"%PDF-1.4\n%%EOF")
    with patch.object(desktop.filedialog, "askopenfilename", return_value=str(pdf)):
        app.pick()
    with patch.object(desktop.filedialog, "askdirectory", return_value=tmp):
        app.folder()
    app.values["pages"].set("invalid")
    with patch.object(desktop.messagebox, "showerror") as error:
        app.start.invoke()
        error.assert_called_once()
    app.values["pages"].set("1,3,5")
    app.values["model"].set("review-model")
    app.values["api_key"].set("review-only")
    assert any(w.winfo_class() == "TEntry" and w.cget("show") == "•" for w in descendants(root))
    with patch.object(desktop, "subprocess", wraps=subprocess) as proc_module, patch.object(desktop.threading, "Thread"):
        launch = proc_module.Popen
        launch.return_value = MagicMock()
        app.engine.current(1)
        app.start.invoke()
        launch.assert_called_once()
        assert app.stop.instate(["!disabled"])
        app.events.put({"type":"progress","value":{"stage":"正在翻译第 3 页","percent":45}})
        app.poll()
        assert float(app.progress["value"]) == 45
        shot(root, "03-running")
        app.events.put({"type":"result","value":{"output_dir":tmp}})
        app.events.put({"type":"exit","code":0})
        app.poll()
        assert app.open.instate(["!disabled"]) and app.start.instate(["!disabled"])
        shot(root, "04-complete")
        app.start.invoke()
        app.process.poll.return_value = None
        app.process.pid = 12345
        with patch.object(desktop.os, "killpg") as terminate:
            app.stop.invoke()
            terminate.assert_called_once()
        app.events.put({"type":"exit","code":1})
        app.poll()
        assert app.status.get() == "任务已停止"
    app.caches()
    cache = next(w for w in root.winfo_children() if isinstance(w, tk.Toplevel))
    assert any(w.winfo_class() == "TLabel" and w.cget("text") == "暂无文档缓存" for w in descendants(cache))
    shot(cache, "05-cache-empty")
    cache.destroy()
    root.geometry("480x550")
    shot(root, "06-narrow")
    app.start.focus_force()
    root.update()
    assert root.winfo_rooty() <= app.start.winfo_rooty() < root.winfo_rooty() + root.winfo_height()
    root.destroy()
    root = tk.Tk()
    font.nametofont("TkDefaultFont").configure(size=16)
    app = desktop.Window(root)
    root.geometry("420x550")
    shot(root, "07-large-text")
    app.start.focus_force()
    root.update()
    shot(root, "08-large-text-actions")
    assert app.open.winfo_rootx() + app.open.winfo_width() <= root.winfo_rootx() + root.winfo_width()
    root.destroy()
print("Native Tk review passed")
