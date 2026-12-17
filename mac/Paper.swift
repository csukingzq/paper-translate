import AppKit
import SwiftUI
import UniformTypeIdentifiers

private let accent = Color(red: 0.04, green: 0.51, blue: 0.46)
private typealias LocalState<Value> = SwiftUI.State<Value>
private typealias JSON = [String: Any]
private let resources = Bundle.main.resourceURL!
private let preview = Bundle.main.bundleIdentifier == "com.csukingzq.papertranslate.preview040"
private let customHome = ProcessInfo.processInfo.environment["PAPER_TRANSLATE_HOME"]
private let profile = customHome
    .map { URL(fileURLWithPath: $0) } ?? FileManager.default.homeDirectoryForCurrentUser
    .appendingPathComponent("Library/Application Support")
    .appendingPathComponent(preview ? "Paper Translate 0.4.0" : "Paper Translate")

private struct Preferences {
    var address = "https://api.deepseek.com/v1"
    var model = ""
    var key = ""
    var engine = 2
    var format = "mono"

    init() {
        let url = profile.appendingPathComponent("config.json")
        // A preview may read the installed connection once. Its own
        // engine choice, files, cache and subsequent writes are isolated.
        let firstRun = preview && customHome == nil && !FileManager.default.fileExists(atPath: url.path)
        let source = firstRun ? profile.deletingLastPathComponent()
            .appendingPathComponent("Paper Translate/config.json") : url
        guard let data = try? Data(contentsOf: source),
              let obj = try? JSONSerialization.jsonObject(with: data) as? JSON else { return }
        address = obj["base_url"] as? String ?? address
        model = obj["model"] as? String ?? ""
        key = obj["api_key"] as? String ?? ""
        // Keep the connection when upgrading from the old two-file default.
        guard !firstRun, obj["settingsVersion"] as? Int == 2 else { return }
        engine = obj["objectLayout"] as? Bool == true ? 2 : (obj["recognition"] as? Bool == true ? 1 : 0)
        if let mode = obj["outputFormat"] as? String, ["mono","dual","both"].contains(mode) {
            format = mode
        }
    }

    var fields: JSON {
        ["settingsVersion": 2, "base_url": address.trimmingCharacters(in: .whitespacesAndNewlines),
         "model": model.trimmingCharacters(in: .whitespacesAndNewlines),
         "api_key": key.trimmingCharacters(in: .whitespacesAndNewlines),
         "recognition": engine == 1, "objectLayout": engine == 2, "outputFormat": format]
    }
}

// No credentials in argv or environment. The runtime owns settings and cache locks.
private func launch(_ request: JSON) throws -> (Process,FileHandle) {
    let p = Process(), input = Pipe(), output = Pipe()
    let data = try JSONSerialization.data(withJSONObject: request)
    p.currentDirectoryURL = resources
    p.executableURL = resources.appendingPathComponent("python/bin/python3")
    p.arguments = ["-I","-B",resources.appendingPathComponent("runtime.py").path]
    p.standardInput = input
    p.standardOutput = output
    p.standardError = FileHandle.nullDevice
    try p.run()
    try input.fileHandleForWriting.write(contentsOf: data)
    try input.fileHandleForWriting.close()
    return (p,output.fileHandleForReading)
}

private func operation(_ request: JSON) throws -> JSON {
    let (p, file) = try launch(request)
    let data = file.readDataToEndOfFile()
    p.waitUntilExit()
    let value = (try? JSONSerialization.jsonObject(with: data)) as? JSON ?? [:]
    if p.terminationStatus != 0 {
        throw NSError(domain: "Paper",code: 1,userInfo: [NSLocalizedDescriptionKey: value["error"] as? String ?? "操作失败"])
    }
    return value
}

private final class Model: ObservableObject {
    @Published var prefs = Preferences()
    @Published var settings = false
    @Published var files: [URL] = []
    @Published var pages = ""
    @Published var progress = 0.0
    @Published var status = ""
    @Published var failure = ""
    @Published var running = false
    @Published var results: [URL] = []
    @Published var index = 0
    @Published var note = ""
    private var process: Process?
    private var stopped = false
    private var resume = false
    private var successful = false
    private var rangeCount = 0

    func pick() {
        guard !running else { return }
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [.pdf]
        panel.allowsMultipleSelection = true
        panel.prompt = "选择"
        if panel.runModal() == .OK { select(panel.urls) }
    }

    func select(_ urls: [URL], quick: Bool = false) {
        let pdfs = urls.filter { $0.isFileURL && $0.pathExtension.lowercased()=="pdf" }
        guard !pdfs.isEmpty else { failure = "请选择 PDF 文件"; return }
        if running {
            if quick { files += pdfs }
            return
        }
        files = pdfs
        if quick || !results.isEmpty { pages = "" }
        failure = ""
        note = ""
        status = ""
        progress = 0
        index = 0
        results = []
        if quick {
            if settings { resume = true }
            else { begin() }
        }
    }

    func reset() {
        files = []
        results = []
        index = 0
        note = ""
        failure = ""
        status = ""
        pages = ""
    }

    func saved() {
        if resume { resume = false; begin() }
    }

    func dismissSettings() { resume = false; settings = false }

    func begin() {
        guard !running, !files.isEmpty else { return }
        if prefs.key.isEmpty || prefs.model.isEmpty || prefs.address.isEmpty {
            resume = true
            settings = true
            return
        }
        running = true
        stopped = false
        failure = ""
        results = []
        index = 0
        note = ""
        rangeCount = files.count
        next()
    }

    private func next() {
        progress = 0
        successful = false
        status = "正在准备…"
        let range = pages.trimmingCharacters(in: .whitespaces)
        let req: JSON = ["pdf":files[index].path,"pages":range.isEmpty || index >= rangeCount ? "all" : range,
                         "recognition":prefs.engine == 1,"objectLayout":prefs.engine == 2,
                         "outputFormat":prefs.format,"settings":prefs.fields]
        do {
            let (p, pipe) = try launch(req)
            process = p
            DispatchQueue.global(qos: .userInitiated).async {
                var pending = Data()
                while true {
                    let bytes = pipe.availableData
                    if bytes.isEmpty { break }
                    pending.append(bytes)
                    while let end = pending.firstIndex(of: 10) {
                        let line = pending[..<end]
                        if let event = try? JSONSerialization.jsonObject(with: line) as? JSON {
                            DispatchQueue.main.async { self.receive(event) }
                        }
                        pending.removeSubrange(...end)
                    }
                }
                p.waitUntilExit()
                DispatchQueue.main.async { self.finished() }
            }
        } catch {
            failure = error.localizedDescription
            finished()
        }
    }

    private func receive(_ event: JSON) {
        let data = event["value"] as? JSON ?? [:]
        switch event["type"] as? String {
        case "progress":
            status = data["stage"] as? String ?? "正在翻译…"
            if let p = data["percent"] as? Double { progress = min(100,max(p,0)) }
        case "result":
            let paths = ["output","dual"].compactMap { data[$0] as? String }.filter { !$0.isEmpty }
            results += paths.map { URL(fileURLWithPath: $0) }
            successful = !paths.isEmpty
            let d = data["diagnostics"] as? JSON ?? [:]
            let pages = d["reviewPages"] as? [Int] ?? []
            if !(d["scanPages"] as? [Int] ?? []).isEmpty {
                note = "含扫描页面，可用扫描件模式重新识别"
            } else if !pages.isEmpty {
                let list = pages.prefix(5).map { String($0) }.joined(separator: "、")
                let more = pages.count > 5 ? "等" : ""
                let prefix = files.count > 1 ? files[index].lastPathComponent + " · " : ""
                note = prefix + "部分原文保留，请核对第 " + list + more + " 页"
            }
        case "error": failure = event["error"] as? String ?? "翻译失败"
        default: break
        }
    }

    private func finished() {
        process = nil
        if !stopped && successful && index+1 < files.count {
            index += 1
            next()
            return
        }
        running = false
        if !successful && failure.isEmpty { failure = stopped ? "已停止翻译" : "翻译进程意外结束" }
        status = ""
        if !failure.isEmpty { files = Array(files.dropFirst(index)); index = 0 }
    }

    func cancel() {
        guard let p = process, p.isRunning else { return }
        stopped = true
        if getpgid(p.processIdentifier)==p.processIdentifier {
            kill(-p.processIdentifier,SIGTERM)
        } else { p.terminate() }
    }
}

private struct PaperMark: View {
    var body: some View {
        ZStack {
            RoundedRectangle(cornerRadius: 6).fill(Color(red:0.61,green:0.85,blue:0.79))
                .frame(width:43,height:54).rotationEffect(.degrees(-17)).offset(x:-8,y:-2)
            VStack(alignment:.leading,spacing:4) {
                Text("PDF").font(.system(size:10,weight:.heavy,design:.rounded)).foregroundStyle(accent)
                Capsule().frame(width:25,height:2.5)
                Capsule().frame(width:25,height:2.5)
                Capsule().frame(width:17,height:2.5)
            }
            .foregroundStyle(Color(red:0.73,green:0.79,blue:0.81))
            .frame(width:45,height:56)
            .background(.white,in:RoundedRectangle(cornerRadius:6))
            .overlay(RoundedRectangle(cornerRadius:6).stroke(.black.opacity(0.075)))
            .shadow(color:.black.opacity(0.1),radius:4,y:3)
            .rotationEffect(.degrees(8)).offset(x:5,y:1)
            Image(systemName:"arrow.down").font(.system(size:14,weight:.bold))
                .foregroundStyle(.white).frame(width:27,height:27)
                .background(accent,in:Circle()).offset(x:23,y:21)
        }.frame(width:80,height:76)
    }
}

private struct ActionStyle: ButtonStyle {
    func makeBody(configuration:Configuration) -> some View {
        configuration.label.font(.system(size:14,weight:.semibold))
            .padding(.horizontal,24).frame(height:36)
            .foregroundStyle(.white)
            .background(accent.opacity(configuration.isPressed ? 0.75 : 1),in:RoundedRectangle(cornerRadius:10))
    }
}

private struct MainView: View {
    @ObservedObject var m: Model
    @LocalState private var hovering = false
    @LocalState private var custom = false
    @LocalState private var range = ""
    @Environment(\.colorScheme) private var scheme
    private var complete: Bool { !m.running && !m.results.isEmpty && m.failure.isEmpty }

    var body: some View {
        VStack(spacing:18) {
            ZStack {
                RoundedRectangle(cornerRadius:18)
                    .fill(hovering ? accent.opacity(0.1) : Color.primary.opacity(scheme == .dark ? 0.045 : 0.022))
                RoundedRectangle(cornerRadius:18)
                    .strokeBorder(hovering ? accent : Color.primary.opacity(0.14),
                                  style:StrokeStyle(lineWidth:1.25,dash:m.files.isEmpty ? [5,5] : []))
                if complete {
                    VStack(spacing:11) {
                        Image(systemName:"checkmark.circle.fill").font(.system(size:41)).foregroundStyle(accent)
                        Text("翻译完成").font(.system(size:18,weight:.semibold))
                        Text(m.results.count == 1 ? m.results[0].lastPathComponent : "已保存 \(m.results.count) 份 PDF")
                            .lineLimit(1).truncationMode(.middle).foregroundStyle(.secondary)
                        if !m.note.isEmpty { Text(m.note).font(.callout).foregroundStyle(.secondary) }
                        HStack(spacing:18) {
                            Button(m.results.count == 1 ? "打开译文" : "在访达中显示") {
                                if m.results.count == 1 { NSWorkspace.shared.open(m.results[0]) }
                                else { NSWorkspace.shared.activateFileViewerSelecting(m.results) }
                            }.buttonStyle(ActionStyle()).keyboardShortcut(.defaultAction)
                            Button("继续翻译") { m.reset() }.buttonStyle(.plain).foregroundStyle(accent)
                        }.padding(.top,5)
                    }.padding(.horizontal,24)
                } else if m.files.isEmpty {
                    Button { m.pick() } label: {
                        VStack(spacing:8) {
                            PaperMark().padding(.bottom,2)
                            Text("拖入 PDF 文件").font(.system(size:18,weight:.semibold))
                            Text("选择文件").font(.system(size:14,weight:.semibold))
                                .frame(width:120,height:35).foregroundStyle(.white)
                                .background(accent,in:RoundedRectangle(cornerRadius:10)).padding(.top,10)
                        }.frame(maxWidth:.infinity,maxHeight:.infinity).contentShape(Rectangle())
                    }.buttonStyle(.plain).keyboardShortcut("o",modifiers:.command)
                } else {
                    VStack(spacing:12) {
                        Image(nsImage:NSWorkspace.shared.icon(forFile:m.files[m.index].path))
                            .resizable().frame(width:56,height:56)
                        Text(m.files[m.index].lastPathComponent)
                            .font(.system(size:16,weight:.medium)).lineLimit(1).truncationMode(.middle)
                        if m.running {
                            HStack {
                                Text((m.files.count>1 ? "\(m.index+1)/\(m.files.count) · " : "")+m.status)
                                    .lineLimit(1)
                                Spacer()
                                Text("\(Int(m.progress))%").monospacedDigit()
                            }.foregroundStyle(.secondary)
                            ProgressView(value:m.progress,total:100)
                            Button("停止翻译") { m.cancel() }.buttonStyle(.plain).foregroundStyle(.secondary)
                        } else {
                            if !m.failure.isEmpty {
                                Text(m.failure).foregroundStyle(.red).lineLimit(2).help(m.failure).textSelection(.enabled)
                            } else {
                                Button(m.files.count>1 ? "共 \(m.files.count) 份 · 重新选择" : "重新选择") { m.pick() }
                                    .buttonStyle(.plain).foregroundStyle(.secondary)
                            }
                            Button("开始翻译") { m.begin() }.buttonStyle(ActionStyle()).keyboardShortcut(.defaultAction)
                        }
                    }.padding(.horizontal,34)
                    if !m.running {
                        VStack { HStack { Spacer(); Button { m.reset() } label:{
                            Image(systemName:"xmark.circle.fill").font(.title3).foregroundStyle(.secondary)
                        }.buttonStyle(.plain).help("移除文件") };Spacer() }.padding(14)
                    }
                }
            }
            .dropDestination(for:URL.self) { urls,_ in
                guard !m.running,urls.contains(where:{$0.pathExtension.lowercased()=="pdf"}) else { return false }
                m.select(urls)
                return true
            } isTargeted: { hovering = $0 && !m.running }
            HStack(spacing:12) {
                Text("页码").foregroundStyle(.secondary)
                Menu {
                    Button("全部") { m.pages = "" }
                    Button("自定义…") { range = m.pages;custom = true }
                } label:{
                    Text(m.pages.isEmpty ? "全部" : m.pages).lineLimit(1)
                }.frame(width:90)
                .popover(isPresented:$custom) {
                    VStack(alignment:.leading,spacing:12) {
                        Text("指定页码").font(.headline)
                        TextField("例如 1-3, 5, 8",text:$range).textFieldStyle(.roundedBorder)
                        HStack {
                            Button("取消") { custom=false }.keyboardShortcut(.cancelAction)
                            Spacer()
                            Button("确定") { m.pages=range;custom=false }.keyboardShortcut(.defaultAction)
                        }
                    }.padding(18).frame(width:240)
                }
                Spacer()
                Text("输出").foregroundStyle(.secondary)
                Picker("输出",selection:$m.prefs.format) {
                    Text("中文译文").tag("mono")
                    Text("双语对照").tag("dual")
                    Text("两种").tag("both")
                }.labelsHidden().pickerStyle(.segmented).frame(width:221)
            }.disabled(m.running || complete)
            Divider()
            HStack(spacing:6) {
                Image(systemName:"folder")
                Text("保存到原文件所在位置")
                Spacer()
                if !m.results.isEmpty && !m.running && (!complete || m.results.count == 1) {
                    Button("在访达中显示") { NSWorkspace.shared.activateFileViewerSelecting(m.results) }
                        .buttonStyle(.plain).foregroundStyle(accent)
                }
                Button { m.settings = true } label: {
                    Image(systemName:"gearshape").font(.system(size:17)).frame(width:30,height:30)
                }.buttonStyle(.plain).foregroundStyle(.secondary).help("设置").accessibilityLabel("设置")
                 .keyboardShortcut(",",modifiers:.command).disabled(m.running)
            }.font(.system(size:12)).foregroundStyle(.secondary)
        }
        .padding(.horizontal,28).padding(.top,10).padding(.bottom,14)
        .frame(minWidth:510,idealWidth:540,minHeight:370,idealHeight:390)
        .background(Color(nsColor:.controlBackgroundColor))
        .tint(accent)
        .sheet(isPresented:$m.settings) { PreferencesView(m:m,values:m.prefs) }
    }
}

private struct PreferencesView: View {
    @ObservedObject var m: Model
    @LocalState var values: Preferences
    @LocalState private var error = ""
    @LocalState private var caches = false
    var body: some View {
        VStack(alignment:.leading,spacing:16) {
            Text("设置").font(.title2.bold())
            Grid(alignment:.leading,horizontalSpacing:18,verticalSpacing:14) {
                GridRow {
                    Text("翻译引擎")
                    Picker("",selection:$values.engine) {
                        Text("公式保护与原位翻译").tag(2)
                        Text("PDF2zh").tag(0)
                        Text("扫描件 · MinerU Standard → PDF2zh").tag(1)
                    }.labelsHidden()
                }
                GridRow { Text("接口地址"); TextField("https://…",text:$values.address) }
                GridRow { Text("模型名称"); TextField("模型名称",text:$values.model) }
                GridRow { Text("API 密钥"); SecureField("输入密钥",text:$values.key) }
            }.textFieldStyle(.roundedBorder)
            Text("译文请求会发送到所选接口。密钥保存在本机配置文件中。")
                .font(.callout).foregroundStyle(.secondary)
            if !error.isEmpty { Text(error).foregroundStyle(.red) }
            Divider()
            HStack {
                Button("文档缓存…") { caches = true }
                Spacer()
                Button("取消") { m.dismissSettings() }.keyboardShortcut(.cancelAction)
                Button("保存") {
                    do {
                        _ = try operation(["operation":"save","settings":values.fields])
                        m.prefs=values
                        m.settings=false
                        m.saved()
                    } catch { self.error=error.localizedDescription }
                }.keyboardShortcut(.defaultAction)
            }
        }.padding(24).frame(width:468).sheet(isPresented:$caches) { CachesView() }
    }
}

private struct CachesView: View {
    @Environment(\.dismiss) var dismiss
    @LocalState private var items: [JSON] = []
    @LocalState private var chosen = ""
    @LocalState private var message = ""
    func refresh() {
        do { items = try operation(["operation":"cacheList"])["entries"] as? [JSON] ?? [] }
        catch { message=error.localizedDescription }
    }
    var body: some View {
        VStack(alignment:.leading) {
            Text("文档缓存").font(.headline)
            List(items.indices,id:\.self) { index in
                HStack {
                    Text(items[index]["name"] as? String ?? "").lineLimit(1).truncationMode(.middle)
                    Spacer()
                    Text(ByteCountFormatter.string(fromByteCount:items[index]["bytes"] as? Int64 ?? 0,countStyle:.file))
                    Button("清理") { chosen=items[index]["id"] as? String ?? "" }
                }
            }.overlay { if items.isEmpty { Text("暂无缓存").foregroundStyle(.secondary) } }
            HStack { Text(message); Spacer();Button("完成"){dismiss()}.keyboardShortcut(.defaultAction) }
        }.padding(18).frame(width:430,height:300).onAppear { refresh() }
            .alert("清理这篇论文的翻译和识别缓存？",isPresented:Binding(get:{!chosen.isEmpty},set:{_ in})) {
                Button("取消",role:.cancel){chosen=""}
                Button("清理",role:.destructive) {
                    do { _ = try operation(["operation":"cacheClear","identity":chosen]);refresh() }
                    catch { message=error.localizedDescription }
                    chosen=""
                }
            }
    }
}

private final class Delegate: NSObject, NSApplicationDelegate, NSWindowDelegate {
    let model = Model()
    var window: NSWindow!
    func applicationWillFinishLaunching(_ notification: Notification) {
        NSApp.servicesProvider = self
        let bar = NSMenu()
        let app = NSMenu()
        bar.addItem(withTitle:"",action:nil,keyEquivalent:"").submenu=app
        app.addItem(withTitle:"设置…", action:#selector(settings),keyEquivalent:",")
        app.addItem(.separator())
        app.addItem(withTitle:"隐藏",action:#selector(NSApplication.hide(_:)),keyEquivalent:"h")
        app.addItem(withTitle:"退出 Paper Translate",action:#selector(NSApplication.terminate(_:)),keyEquivalent:"q")
        let file = NSMenu(title:"文件")
        bar.addItem(withTitle:"文件",action:nil,keyEquivalent:"").submenu=file
        file.addItem(withTitle:"打开 PDF…",action:#selector(pick),keyEquivalent:"o")
        file.addItem(withTitle:"关闭窗口",action:#selector(NSWindow.performClose(_:)),keyEquivalent:"w")
        let edit = NSMenu(title:"编辑")
        bar.addItem(withTitle:"编辑",action:nil,keyEquivalent:"").submenu=edit
        for (title,action,key) in [("撤销","undo:","z"),("剪切","cut:","x"),("复制","copy:","c"),("粘贴","paste:","v"),("全选","selectAll:","a")] {
            edit.addItem(withTitle:title,action:NSSelectorFromString(action),keyEquivalent:key)
        }
        NSApp.mainMenu=bar
        window=NSWindow(contentRect:NSRect(x:0,y:0,width:540,height:390),
                        styleMask:[.titled,.closable,.miniaturizable,.resizable],backing:.buffered,defer:false)
        window.isReleasedWhenClosed=false
        window.delegate=self
        window.title = preview ? "Paper Translate 0.4.0" : "Paper Translate"
        window.titleVisibility = .hidden
        window.titlebarAppearsTransparent=true
        window.backgroundColor = .controlBackgroundColor
        window.contentView=NSHostingView(rootView:MainView(m:model))
        window.setContentSize(NSSize(width:540,height:390))
        window.center()
    }
    @objc func pick() { if !model.settings { model.pick() } }
    @objc func settings() { if !model.running { model.settings=true } }
    func show() {
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps:true)
    }
    func applicationDidFinishLaunching(_ notification: Notification) {
        if CommandLine.arguments.contains("--smoke-test") {
            window.orderFront(nil)
            DispatchQueue.main.asyncAfter(deadline:.now()+0.5) {
                if let path = ProcessInfo.processInfo.environment["PAPER_PREVIEW"],
                   let view = self.window.contentView?.superview,
                   let bitmap = view.bitmapImageRepForCachingDisplay(in:view.bounds) {
                    view.cacheDisplay(in:view.bounds,to:bitmap)
                    try? bitmap.representation(using:.png,properties:[:])?.write(to:URL(fileURLWithPath:path))
                }
                NSApp.terminate(nil)
            }
            return
        }
        NSUpdateDynamicServices()
        show()
    }
    func application(_ application:NSApplication,open urls:[URL]) {
        show()
        model.select(urls,quick:true)
    }
    @objc func translatePDF(_ pasteboard:NSPasteboard,userData:String?,error:AutoreleasingUnsafeMutablePointer<NSString?>) {
        let urls = pasteboard.readObjects(forClasses:[NSURL.self],options:[.urlReadingFileURLsOnly:true]) as? [URL] ?? []
        let valid = urls.filter { $0.pathExtension.lowercased()=="pdf" }
        guard !valid.isEmpty else { error.pointee="请选择 PDF 文件";return }
        show()
        model.select(valid,quick:true)
    }
    func windowShouldClose(_ sender:NSWindow) -> Bool { shouldExit() }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender:NSApplication)->Bool { true }
    func applicationShouldTerminate(_ sender:NSApplication)->NSApplication.TerminateReply {
        shouldExit() ? .terminateNow : .terminateCancel
    }
    private var closing=false
    func shouldExit()->Bool {
        if closing || !model.running { return true }
        let alert=NSAlert()
        alert.messageText="正在翻译，要停止并退出吗？"
        alert.addButton(withTitle:"继续翻译")
        alert.addButton(withTitle:"停止并退出")
        guard alert.runModal() == .alertSecondButtonReturn else { return false }
        closing=true
        model.cancel()
        return true
    }
}

private let app = NSApplication.shared
@MainActor
private func exportIcon(_ directory:URL) throws {
    let artwork = ZStack {
        RoundedRectangle(cornerRadius:20,style:.continuous)
            .fill(LinearGradient(colors:[Color(red:0.15,green:0.74,blue:0.64),accent],
                                 startPoint:.topLeading,endPoint:.bottomTrailing))
            .frame(width:82,height:82).shadow(color:.black.opacity(0.18),radius:1.4,y:1)
        PaperMark().scaleEffect(0.87)
    }.frame(width:100,height:100)
    let renderer = ImageRenderer(content:artwork)
    for size in [16,32,128,256,512] {
        for factor in [1,2] {
            renderer.scale = CGFloat(size*factor)/100
            guard let image = renderer.cgImage else { throw CocoaError(.fileWriteUnknown) }
            let name = "icon_\(size)x\(size)" + (factor==1 ? "" : "@2x") + ".png"
            try NSBitmapImageRep(cgImage:image).representation(using:.png,properties:[:])!
                .write(to:directory.appendingPathComponent(name))
        }
    }
}
if CommandLine.arguments.count==3 && CommandLine.arguments[1]=="--icon" {
    try MainActor.assumeIsolated { try exportIcon(URL(fileURLWithPath:CommandLine.arguments[2])) }
    exit(0)
}
private let delegate = Delegate()
app.setActivationPolicy(.regular)
app.delegate = delegate
app.run()
