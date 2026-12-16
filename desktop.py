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

from runtime import APP, BETA, BETA3, BETA4, BETA5, BETA6, INITIAL_CONFIG, DATA, WINDOWS, model_config
from cache_ops import cache_list, clear_cache
from cli import exclusive
from pages import parse


class Window:
    def __init__(self, root):
        self.root = root
        self.process = None
        self.events = queue.Queue()
        self.last_output = None
        name = "Paper Translate Beta 6" if BETA6 else "Paper Translate Beta 5" if BETA5 else "Paper Translate Beta 4" if BETA4 else "Paper Translate Beta 3" if BETA3 else "Paper Translate 0.2.0 Beta 2" if BETA else "Paper Translate"
        root.title(name + " · PDF 翻译")
        self.style(root)
        root.geometry("900x590")
        root.minsize(360, 320)
        top = self.header(root, name)
        cache = ttk.Button(top, text="文档缓存", width=0, command=self.caches)
        title = top.winfo_children()[0]
        title.pack_forget()
        top.columnconfigure(0, weight=1)
        title.grid(row=0, column=0, sticky="w")

        def position_cache(event):
            compact = event.width < title.winfo_reqwidth() + cache.winfo_reqwidth() + 52
            cache.grid(row=int(compact), column=int(not compact), sticky="w" if compact else "e")

        top.bind("<Configure>", position_cache)
        # The whole workspace can scroll on small displays and at large text sizes.
        scroll = ttk.Scrollbar(root, orient="vertical")
        scroll.pack(side="right", fill="y")
        canvas = tk.Canvas(root, bg=self.paper, highlightthickness=0, takefocus=0,
                           yscrollcommand=scroll.set)
        canvas.pack(fill="both", expand=True)
        scroll.configure(command=canvas.yview)
        body = ttk.Frame(canvas, padding=(20, 18))
        page = canvas.create_window(0, 0, window=body, anchor="nw")
        body.columnconfigure(0, weight=1)
        sections = ttk.Frame(body)
        sections.grid(sticky="ew")
        config = json.loads(INITIAL_CONFIG.read_text("utf-8")) if INITIAL_CONFIG.exists() else {}
        self.values = {}

        def section(title):
            panel = ttk.Frame(sections, style="Panel.TFrame", padding=16)
            panel.columnconfigure(0, weight=1)
            ttk.Label(panel, text=title, style="Heading.TLabel").grid(
                row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))
            return panel

        def field(panel, row, label, key, default="", action=None, secret=False):
            ttk.Label(panel, text=label).grid(row=row, column=0, columnspan=2,
                                              sticky="w", pady=(8, 3))
            var = self.values[key] = tk.StringVar(value=config.get(key, default))
            widget = ttk.Entry(panel, width=1, font=self.normal, textvariable=var, show="•" if secret else "")
            widget.grid(row=row+1, column=0, columnspan=1 if action else 2, sticky="ew")
            if action:
                caption, command = action
                ttk.Button(panel, text=caption, width=0, command=command).grid(
                    row=row+1, column=1, padx=(6, 0))

        source = section("源文件与输出")
        field(source, 1, "PDF 文件", "pdf", action=("选择文件…", self.pick))
        field(source, 3, "页码", "pages", "all")
        ttk.Label(source, text="全部填 all，或输入 2-4、1,3,5", style="Hint.TLabel").grid(
            row=5, column=0, columnspan=2, sticky="w", pady=(3, 0))
        field(source, 6, "输出目录", "outputDir", str(Path.home() / "Documents/Paper Translate"),
              action=("浏览…", self.folder))
        self.format_modes = ("both", "mono", "dual")
        ttk.Label(source, text="输出格式").grid(row=8, column=0, columnspan=2,
                                               sticky="w", pady=(8, 3))
        self.format_box = ttk.Combobox(source, state="readonly", width=1, font=self.normal,
                                       values=("两种都生成", "单语译文（mono）", "双语对照（dual）"))
        saved = config.get("outputFormat", "both")
        self.format_box.current(self.format_modes.index(saved) if saved in self.format_modes else 0)
        self.format_box.grid(row=9, column=0, columnspan=2, sticky="ew")
        api = section("引擎与接口")
        ttk.Label(api, text="翻译引擎").grid(row=1, sticky="w", pady=(8, 3))
        self.engine = ttk.Combobox(api, state="readonly", width=1, font=self.normal,
                                   values=["PDF2zh", "MinerU Standard → PDF2zh（扫描件）",
                                           "中文精读 · 公式保护与页底补译（Beta 6）" if BETA6 else "全文结构 + MinerU 公式保护（Beta 5）" if BETA5 else "公式保护 + MinerU 局部核验（Beta 4）" if BETA4 else "公式保护 + MinerU 视觉纠错（Beta 3）" if BETA3 else "公式保护（英译中 · Beta 2）"])
        self.engine.current(2 if ((BETA3 or BETA4 or BETA5 or BETA6) and not DATA.joinpath("config.json").exists()) or config.get("objectLayout", BETA) else int(bool(config.get("recognition"))))
        self.engine.grid(row=2, column=0, columnspan=2, sticky="ew")
        field(api, 3, "接口地址", "base_url", "https://api.deepseek.com/v1")
        field(api, 5, "模型名称", "model")
        field(api, 7, "API 密钥", "api_key", secret=True)

        task = ttk.Frame(body, padding=16, style="Panel.TFrame")
        task.grid(row=1, sticky="ew", pady=(14, 0))
        task.columnconfigure(0, weight=1)
        self.status = tk.StringVar(value="请选择 PDF")
        status = ttk.Label(task, textvariable=self.status, anchor="w", justify="left")
        status.grid(sticky="ew")
        status.bind("<Configure>", lambda e: status.configure(wraplength=max(1, e.width)))
        self.progress = ttk.Progressbar(task, maximum=100)
        self.progress.grid(row=1, sticky="ew", pady=(8, 12))
        bar = ttk.Frame(task, style="Panel.TFrame")
        bar.grid(row=2, sticky="ew")
        self.start = ttk.Button(bar, text="开始翻译", style="Primary.TButton", command=self.translate)
        self.stop = ttk.Button(bar, text="取消", command=self.cancel, state="disabled")
        self.open = ttk.Button(bar, text="打开成果", command=self.open_output, state="disabled")
        buttons = (self.start, self.stop, self.open)
        for button in buttons:
            button.configure(width=0)

        def position_buttons(event):
            row = column = occupied = 0
            for button in buttons:
                width = button.winfo_reqwidth() + 6
                if occupied and occupied + width > event.width:
                    row += 1
                    column = occupied = 0
                button.grid(row=row, column=column, sticky="w", padx=(0, 6), pady=(2, 0))
                occupied += width
                column += 1

        bar.bind("<Configure>", position_buttons)

        def layout(event):
            canvas.itemconfigure(page, width=event.width)
            wide = event.width >= 2 * max(source.winfo_reqwidth(), api.winfo_reqwidth(),
                                          self.normal.measure("0") * 38) + 56
            sections.columnconfigure(0, weight=1, uniform="form")
            sections.columnconfigure(1, weight=int(wide), uniform="form" if wide else "")
            source.grid(row=0, column=0, sticky="nsew", padx=(0, 7 if wide else 0))
            api.grid(row=int(not wide), column=int(wide), sticky="nsew",
                     padx=(7 if wide else 0, 0), pady=(0 if wide else 12, 0))

        def reveal(event):
            widget = event.widget
            if not str(widget).startswith(str(body) + "."):
                return
            y = widget.winfo_rooty() - body.winfo_rooty()
            top_edge = canvas.canvasy(0)
            bottom = y + widget.winfo_height()
            if y < top_edge or bottom > top_edge + canvas.winfo_height():
                target = y if y < top_edge else bottom - canvas.winfo_height()
                canvas.yview_moveto(target / max(1, body.winfo_height()))

        canvas.bind("<Configure>", layout)
        body.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox(page)))
        root.bind("<FocusIn>", reveal, add="+")
        root.bind("<MouseWheel>", lambda e: canvas.yview_scroll(-1 if e.delta > 0 else 1, "units"))
        root.bind("<Button-4>", lambda e: canvas.yview_scroll(-1, "units"))
        root.bind("<Button-5>", lambda e: canvas.yview_scroll(1, "units"))
        root.protocol("WM_DELETE_WINDOW",self.close)
        root.after(150,self.poll)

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
        values["outputFormat"] = self.format_modes[self.format_box.current()]
        values["recognition"]=self.engine.current()==1
        values["objectLayout"]=self.engine.current()==2
        try:
            source=Path(values["pdf"])
            if source.suffix.lower()!=".pdf" or not source.is_file():
                raise ValueError("请选择有效的 PDF 文件。")
            parse(values["pages"])
            if not values["outputDir"]:
                raise ValueError("请选择输出目录。")
            model_config(values)
            request={key:values[key] for key in ("pdf","pages","outputDir","recognition","objectLayout","outputFormat")}
            request["settings"]=values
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
                    self.status.set(message + " · 详见排版检查.json")
                else:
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


if __name__=="__main__":
    root=tk.Tk()
    Window(root)
    if "--smoke-test" in sys.argv:
        root.after(250,root.destroy)
    root.mainloop()
