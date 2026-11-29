"""Native desktop front end for Paper Translate."""
import json
import os
import queue
import signal
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from runtime import APP, CONFIG, DATA, WINDOWS, model_config, save_config
from cache_ops import cache_list, clear_cache
from cli import exclusive
from pages import parse


class Window:
    def __init__(self, root):
        self.root = root
        self.process = None
        self.events = queue.Queue()
        self.last_output = None
        root.title("Paper Translate · PDF 翻译")
        root.minsize(650, 445)
        root.columnconfigure(0, weight=1)
        self.form = ttk.Frame(root, padding=20)
        self.form.grid(sticky="nsew")
        self.form.columnconfigure(1, weight=1)
        config = json.loads(CONFIG.read_text("utf-8")) if CONFIG.exists() else {}
        self.values = {}
        def entry(row, label, key, default="", secret=False):
            ttk.Label(self.form, text=label).grid(row=row,column=0,sticky="w",padx=(0,12),pady=6)
            var = self.values[key] = tk.StringVar(value=config.get(key, default))
            ttk.Entry(self.form, textvariable=var, show="•" if secret else "").grid(row=row,column=1,sticky="ew")
        entry(0,"PDF 文件","pdf")
        ttk.Button(self.form,text="选择文件…",command=self.pick).grid(row=0,column=2,padx=5)
        entry(1,"页码","pages","all")
        ttk.Label(self.form,text="如 2-4 或 1,3,5").grid(row=1,column=2)
        entry(2,"输出目录","outputDir",str(Path.home()/"Documents/Paper Translate"))
        ttk.Button(self.form,text="浏览…",command=self.folder).grid(row=2,column=2)
        self.engine = ttk.Combobox(self.form,state="readonly",values=["PDF2zh（推荐）","MinerU Standard → PDF2zh（扫描件）"])
        self.engine.current(int(bool(config.get("recognition"))))
        ttk.Label(self.form,text="翻译引擎").grid(row=3,column=0,sticky="w")
        self.engine.grid(row=3,column=1,sticky="ew",pady=8)
        entry(4,"接口地址","base_url","https://api.deepseek.com/v1")
        entry(5,"模型名称","model")
        entry(6,"API 密钥","api_key",secret=True)
        self.progress = ttk.Progressbar(self.form,maximum=100)
        self.progress.grid(row=7,column=0,columnspan=3,sticky="ew",pady=(16,5))
        self.status = tk.StringVar(value="请选择 PDF")
        ttk.Label(self.form,textvariable=self.status,wraplength=580).grid(row=8,column=0,columnspan=3,sticky="w")
        bar=ttk.Frame(self.form)
        bar.grid(row=9,column=0,columnspan=3,sticky="w",pady=12)
        self.start=ttk.Button(bar,text="开始翻译",command=self.translate)
        self.stop=ttk.Button(bar,text="取消",command=self.cancel,state="disabled")
        self.open=ttk.Button(bar,text="打开成果",command=self.open_output,state="disabled")
        for btn in (self.start,self.stop,self.open,ttk.Button(bar,text="文档缓存",command=self.caches)):
            btn.pack(side="left",padx=(0,8))
        root.protocol("WM_DELETE_WINDOW",self.close)
        root.after(150,self.poll)

    def pick(self):
        file=filedialog.askopenfilename(filetypes=[("PDF","*.pdf")])
        if file:
            self.values["pdf"].set(file)

    def folder(self):
        folder=filedialog.askdirectory()
        if folder:
            self.values["outputDir"].set(folder)

    def open_output(self):
        if WINDOWS:
            os.startfile(self.last_output)
        else:
            subprocess.Popen(["open",self.last_output])

    def translate(self):
        if self.process:
            return
        values={key:var.get().strip() for key,var in self.values.items()}
        values["recognition"]=self.engine.current()==1
        try:
            source=Path(values["pdf"])
            if source.suffix.lower()!=".pdf" or not source.is_file():
                raise ValueError("请选择有效的 PDF 文件。")
            parse(values["pages"])
            if not values["outputDir"]:
                raise ValueError("请选择输出目录。")
            model_config(values)
            save_config(values)
            request={key:values[key] for key in ("pdf","pages","outputDir","recognition")}
            exe=Path(sys.executable).with_name("python.exe") if WINDOWS else Path(sys.executable)
            self.process=subprocess.Popen([str(exe),"-u",str(APP/"runtime.py")],stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,stderr=subprocess.PIPE,encoding="utf-8",errors="replace",
                env=dict(os.environ,PYTHONUTF8="1",PYTHONIOENCODING="utf-8"),
                creationflags=subprocess.CREATE_NO_WINDOW if WINDOWS else 0,start_new_session=not WINDOWS)
            self.process.stdin.write(json.dumps(request))
            self.process.stdin.close()
        except Exception as error:
            messagebox.showerror("无法开始",str(error))
            return
        self.start.configure(state="disabled")
        self.stop.configure(state="normal")
        self.progress["value"]=0
        self.status.set("正在准备翻译…")
        threading.Thread(target=self.read,args=(self.process,),daemon=True).start()

    def read(self,process):
        # Drain dependency/engine logs without writing secrets to disk.
        def drain():
            for line in process.stderr:
                pass
        threading.Thread(target=drain,daemon=True).start()
        for line in process.stdout:
            try:
                self.events.put(json.loads(line))
            except ValueError:
                continue
        self.events.put({"type":"exit","code":process.wait()})

    def poll(self):
        while not self.events.empty():
            event=self.events.get()
            kind=event["type"]
            if kind=="progress":
                value=event["value"]
                self.status.set(value.get("stage") or "正在翻译…")
                if "percent" in value:
                    self.progress["value"]=value["percent"]
            elif kind=="result":
                self.last_output=event["value"]["output_dir"]
                self.open.configure(state="normal")
                self.progress["value"]=100
                self.status.set("翻译完成 · "+self.last_output)
            elif kind=="error":
                self.status.set("翻译失败")
                messagebox.showerror("翻译失败",event["error"])
            elif kind=="exit":
                self.process=None
                self.start.configure(state="normal")
                self.stop.configure(state="disabled")
                if event["code"] and self.status.get()!="翻译失败":
                    self.status.set("任务已停止")
        self.root.after(150,self.poll)

    def cancel(self):
        if self.process and self.process.poll() is None:
            if WINDOWS:
                subprocess.run(["taskkill","/PID",str(self.process.pid),"/T","/F"],
                               creationflags=subprocess.CREATE_NO_WINDOW,capture_output=True)
            else:
                try:
                    os.killpg(self.process.pid,signal.SIGTERM)
                except ProcessLookupError:
                    pass

    def close(self):
        if self.process and not messagebox.askyesno("退出","停止当前任务并退出？"):
            return
        self.cancel()
        self.root.destroy()

    def caches(self):
        win=tk.Toplevel(self.root)
        win.title("文档缓存")
        rows=cache_list(DATA)
        listing=tk.Listbox(win,width=65,height=12)
        listing.pack(padx=12,pady=12)
        for row in rows:
            listing.insert("end",f"{row['name']}   {row['bytes']/1048576:.1f} MB")
        def clear():
            selected=listing.curselection()
            if selected and messagebox.askyesno("清理缓存","清理选中文档的识别与翻译缓存？",parent=win):
                try:
                    with exclusive(DATA):
                        clear_cache(DATA,rows[selected[0]]["id"])
                    win.destroy()
                except Exception as error:
                    messagebox.showerror("无法清理",str(error),parent=win)
        ttk.Button(win,text="清理选中文档",command=clear).pack(pady=(0,12))


if __name__=="__main__":
    root=tk.Tk()
    Window(root)
    if "--smoke-test" in sys.argv:
        root.after(250,root.destroy)
    root.mainloop()
