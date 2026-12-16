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
from tkinter import filedialog, font, messagebox, ttk

from runtime import APP, CONFIG, DATA, WINDOWS, model_config, save_config
from cache_ops import cache_list, clear_cache
from cli import exclusive
from pages import parse


class Window:
    def style(self, root):
        self.paper = "#f3f1eb"
        self.ink = "#203b47"
        panel = "#fffefa"
        self.normal = font.nametofont("TkDefaultFont")
        self.title_font = self.normal.copy()
        size = int(self.normal.cget("size"))
        self.title_font.configure(size=round(size * 1.8), weight="bold")
        self.heading_font = self.normal.copy()
        self.heading_font.configure(size=round(size * 1.2), weight="bold")
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure(".", font=self.normal, foreground=self.ink, background=self.paper)
        style.configure("Panel.TFrame", background=panel)
        style.configure("TLabel", background=panel)
        style.configure("Hint.TLabel", foreground="#53676c")
        style.configure("Heading.TLabel", font=self.heading_font)
        style.configure("Banner.TFrame", background=self.ink)
        style.configure("Banner.TLabel", background=self.ink, foreground=panel, font=self.title_font)
        style.configure("TEntry", padding=5, fieldbackground="white")
        style.configure("TCombobox", padding=5)
        style.configure("TButton", padding=(9, 5), background="#eeefe9")
        style.configure("Primary.TButton", background="#225e60", foreground="white")
        style.map("Primary.TButton", background=[("disabled", "#dee4df"), ("active", "#18484b")],
                  foreground=[("disabled", "#546361"), ("!disabled", "white")])
        style.configure("Horizontal.TProgressbar", thickness=6, background="#287675",
                        troughcolor="#e1e6df")

    def header(self, parent, title):
        banner = ttk.Frame(parent, padding=(20, 14), style="Banner.TFrame")
        banner.pack(fill="x")
        ttk.Label(banner, text=title, style="Banner.TLabel").pack(side="left")
        return banner

    def pick(self):
        file=filedialog.askopenfilename(filetypes=[("PDF","*.pdf")])
        if file:
            self.values["pdf"].set(file)

    def open_output(self):
        if WINDOWS:
            os.startfile(self.last_output)
        else:
            subprocess.Popen(["open",self.last_output])

    def translate(self):
        if self.process:
            return
        values={key:var.get().strip() for key,var in self.values.items()}
        values["outputFormat"] = self.format_modes[self.format_box.current()]
        engine=self.mode.get()
        values["recognition"]=engine==1
        values["objectLayout"]=engine==2
        if not values["pdf"]:
            self.pick()
            if not self.values["pdf"].get():
                return
            values["pdf"]=self.values["pdf"].get()
        values["outputDir"]=str(Path(values["pdf"]).parent)
        if not all(values[key] for key in ("base_url","model","api_key")):
            self.settings()
            return
        try:
            source=Path(values["pdf"])
            if source.suffix.lower()!=".pdf" or not source.is_file():
                raise ValueError("请选择有效的 PDF 文件。")
            parse(values["pages"])
            if not values["outputDir"]:
                raise ValueError("请选择输出目录。")
            model_config(values)
            request={key:values[key] for key in ("pdf","pages","outputDir","recognition","objectLayout","outputFormat")}
            request["settings"]={key:values[key] for key in
                                 ("base_url","model","api_key","recognition","objectLayout","outputFormat")}
            request["settings"]["settingsVersion"]=2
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
        self.options.configure(state="disabled")
        self.open.configure(state="disabled")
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
                value=event["value"]
                self.last_output=(value.get("output") or value.get("dual"))
                self.open.configure(state="normal")
                self.progress["value"]=100
                info=event["value"].get("diagnostics", {})
                if "translatedRegions" in info:
                    message = f"原位翻译 {info['translatedRegions']} 区"
                    if info.get('readingPassages'):
                        message += f" · 页底补译 {info['readingPassages']} 段"
                    if info.get('readingFailures') or info.get('uncoveredRegions') or info.get('uncoveredLines'):
                        message = '部分内容未完成补译 · ' + message
                    if info.get('scanPages'):
                        message += ' · 含扫描底图，建议核对识别结果'
                    if info.get('vision',{}).get('status')=='unavailable':
                        message += ' · MinerU 暂不可用'
                    if info.get('unchangedPages'):
                        message += f" · {len(info['unchangedPages'])} 页原样保留"
                    self.status.set(message)
                else:
                    self.status.set("翻译完成 · "+self.last_output)
            elif kind=="error":
                self.status.set("翻译失败")
                messagebox.showerror("翻译失败",event["error"])
            elif kind=="exit":
                self.process=None
                self.options.configure(state="normal")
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
        self.header(win, "文档缓存")
        rows = cache_list(DATA)
        body = ttk.Frame(win, padding=16)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)
        if not rows:
            ttk.Label(body, text="暂无文档缓存", anchor="center", padding=(48, 44)).grid(sticky="nsew")
            ttk.Button(body, text="关闭", command=win.destroy).grid(row=1, sticky="e", pady=(12, 0))
            return
        listing = tk.Listbox(body, width=42, height=10, font=self.normal,
                             bg="#fffefa", fg=self.ink, selectbackground="#225e60",
                             selectforeground="white", relief="flat", highlightthickness=1)
        listing.grid(row=0, column=0, sticky="nsew")
        for orient, command, row, col, sticky in [
                ("vertical", listing.yview, 0, 1, "ns"), ("horizontal", listing.xview, 1, 0, "ew")]:
            scroll = ttk.Scrollbar(body, orient=orient, command=command)
            scroll.grid(row=row, column=col, sticky=sticky)
            listing.configure(**{("yscrollcommand" if orient == "vertical" else "xscrollcommand"): scroll.set})
        for row in rows:
            listing.insert("end", f"{row['name']}   {row['bytes']/1048576:.1f} MB")

        def clear():
            selected=listing.curselection()
            if selected and messagebox.askyesno("清理缓存","清理选中文档的识别与翻译缓存？",parent=win):
                try:
                    with exclusive(DATA):
                        clear_cache(DATA,rows[selected[0]]["id"])
                    win.destroy()
                except Exception as error:
                    messagebox.showerror("无法清理",str(error),parent=win)
        clear_button = ttk.Button(body, text="清理选中文档", command=clear, state="disabled")
        clear_button.grid(row=2, column=0, sticky="e", pady=(12, 0))
        listing.bind("<<ListboxSelect>>", lambda e: clear_button.configure(
            state="normal" if listing.curselection() else "disabled"))



def explorer_menu(enable=None):
    """Manage just this application's per-user PDF verb."""
    import winreg
    key = r"Software\Classes\SystemFileAssociations\.pdf\shell\PaperTranslate"
    command = f'"{APP / "Paper Translate.exe"}" --translate "%1"'
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,key+r"\command") as sub:
            current = winreg.QueryValueEx(sub,"")[0] == command
    except FileNotFoundError:
        current = False
    if enable is True:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER,key) as sub:
            winreg.SetValueEx(sub,"",0,winreg.REG_SZ,"翻译 PDF")
            winreg.SetValueEx(sub,"MultiSelectModel",0,winreg.REG_SZ,"Single")
            with winreg.CreateKey(sub,"command") as action:
                winreg.SetValueEx(action,"",0,winreg.REG_SZ,command)
    elif enable is False and current:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER,key+r"\command")
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER,key)
    return current


class CompactWindow(Window):
    """Keep provider details and cache management out of the translation flow."""
    def __init__(self,root):
        self.root=root
        self.process=None
        self.events=queue.Queue()
        self.last_output=None
        self.style(root)
        style=ttk.Style(root)
        style.configure(".",background="white",foreground="#202a2b")
        style.configure("TLabel",background="white")
        style.configure("TButton",background="#f1f5f4",borderwidth=0,padding=(14,8))
        style.configure("Primary.TButton",background="#0b8175",foreground="white")
        style.configure("File.TLabel",background="#f5f8f7",foreground="#087568",font=self.heading_font)
        style.configure("Horizontal.TProgressbar",thickness=4,background="#0b8175",troughcolor="#eef1f1")
        root.title("Paper Translate")
        root.configure(bg="white")
        main=ttk.Frame(root,padding=24)
        main.pack(fill="both",expand=True)
        main.columnconfigure(0,weight=1)
        cfg=json.loads(CONFIG.read_text("utf-8")) if CONFIG.exists() else {}
        file=os.environ.pop("PAPER_TRANSLATE_FILE","")
        self.values={k:tk.StringVar(value=cfg.get(k,"")) for k in ("base_url","api_key","model")}
        if not self.values["base_url"].get():
            self.values["base_url"].set("https://api.deepseek.com/v1")
        self.values.update(pdf=tk.StringVar(value=file),pages=tk.StringVar(value="全部"))
        self.mode=tk.IntVar(value=(2 if cfg.get("settingsVersion")!=2 or cfg.get("objectLayout")
                                   else int(bool(cfg.get("recognition")))))
        self.format_modes=("mono","dual","both")
        self.name=tk.StringVar(value="选择 PDF 文件")
        picker=ttk.Label(main,style="File.TLabel",anchor="center",textvariable=self.name,
                         padding=(14,45),width=42,cursor="hand2")
        picker.grid(sticky="ew",pady=(0,14))
        picker.bind("<Button-1>",lambda e: self.pick() if not self.process else None)
        picker.bind("<Return>",lambda e:self.pick() if not self.process else None)
        picker.configure(takefocus=True)
        def changed(*_):
            path=self.values["pdf"].get()
            name=Path(path).name
            self.name.set((name if len(name)<38 else name[:19]+"…"+name[-16:]) or "选择 PDF 文件")
            self.last_output=None
            self.open.configure(state="disabled")
            self.progress["value"]=0
            self.status.set("保存到原文件所在位置")
        row=ttk.Frame(main)
        row.grid(sticky="ew")
        ttk.Label(row,text="页码").pack(side="left")
        ttk.Entry(row,width=11,textvariable=self.values["pages"]).pack(side="left",padx=(8,24))
        self.format_box=ttk.Combobox(row,state="readonly",width=12,values=("中文译文","双语对照","两种"))
        saved=cfg.get("outputFormat") if cfg.get("settingsVersion")==2 else "mono"
        self.format_box.current(self.format_modes.index(saved) if saved in self.format_modes else 0)
        self.format_box.pack(side="right")
        ttk.Label(row,text="输出").pack(side="right",padx=8)
        self.progress=ttk.Progressbar(main,maximum=100)
        self.progress.grid(sticky="ew",pady=(20,10))
        self.status=tk.StringVar()
        ttk.Label(main,textvariable=self.status,style="Hint.TLabel",wraplength=418).grid(sticky="ew")
        bar=ttk.Frame(main)
        bar.grid(sticky="ew",pady=(16,0))
        self.start=ttk.Button(bar,text="开始翻译",command=self.translate,style="Primary.TButton")
        self.start.pack(side="right")
        self.stop=ttk.Button(bar,text="停止",width=0,command=self.cancel,state="disabled")
        self.stop.pack(side="right",padx=10)
        self.open=ttk.Button(bar,text="打开译文",width=0,command=self.open_output,state="disabled")
        self.options=ttk.Button(bar,text="设置",width=0,command=self.settings)
        self.options.pack(side="left",padx=(0,8))
        self.open.pack(side="left")
        self.values["pdf"].trace_add("write",changed)
        changed()
        root.protocol("WM_DELETE_WINDOW",self.close)
        root.after(150,self.poll)
        if file and "--smoke-test" not in sys.argv:
            root.after(200,self.translate)

    def settings(self):
        win=tk.Toplevel(self.root)
        win.title("设置")
        win.transient(self.root)
        win.grab_set()
        panel=ttk.Frame(win,padding=20)
        panel.pack(expand=True,fill="both")
        engine=ttk.Combobox(panel,state="readonly",values=("PDF2zh","扫描件 · MinerU","公式保护与页底补译"),width=34)
        engine.current(self.mode.get())
        ttk.Label(panel,text="翻译引擎").grid(row=0,column=0,padx=8,sticky="w")
        engine.grid(row=0,column=1,pady=8,sticky="ew")
        entries={}
        for i,(key,title) in enumerate([("base_url","接口地址"),("model","模型名称"),("api_key","API 密钥")],1):
            ttk.Label(panel,text=title).grid(row=i,column=0,padx=8,sticky="w")
            entries[key]=tk.StringVar(value=self.values[key].get())
            ttk.Entry(panel,textvariable=entries[key],show="•" if key=="api_key" else "").grid(row=i,column=1,pady=8,sticky="ew")
        menu=tk.BooleanVar(value=explorer_menu() if WINDOWS else False)
        if WINDOWS:
            ttk.Checkbutton(panel,text="在 PDF 右键菜单中显示「翻译 PDF」",variable=menu).grid(row=4,columnspan=2,pady=10)
        def save():
            prefs={k:v.get().strip() for k,v in entries.items()}
            prefs.update(settingsVersion=2,recognition=engine.current()==1,objectLayout=engine.current()==2,
                         outputFormat=self.format_modes[self.format_box.current()])
            try:
                model_config(prefs)
                with exclusive(DATA/"jobs"):
                    save_config(prefs)
                if WINDOWS:
                    explorer_menu(menu.get())
            except Exception as exc:
                messagebox.showerror("无法保存",str(exc),parent=win)
                return
            for k in entries:
                self.values[k].set(prefs[k])
            self.mode.set(engine.current())
            win.destroy()
        ttk.Button(panel,text="文档缓存",width=0,command=lambda:(win.destroy(),self.caches())).grid(row=5,column=0,pady=8)
        ttk.Button(panel,text="保存",style="Primary.TButton",command=save).grid(row=5,column=1,sticky="e")


if __name__=="__main__":
    root=tk.Tk()
    window=CompactWindow(root)
    if "--smoke-test" in sys.argv:
        root.after(250,root.destroy)
    root.mainloop()
