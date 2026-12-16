# Paper Translate

[下载 v0.3.2 正式版](https://github.com/csukingzq/paper-translate/releases/tag/v0.3.2)

## 使用方法

- **Mac（Apple 芯片，macOS 14 及以上）** 下载 `Paper-Translate-macOS-arm64.tar.gz`，解压后把 Paper Translate 拖入「应用程序」，替换旧版。首次打开后，点右下角齿轮确认接口、模型和密钥。应用未经 Apple 公证，如被系统拦截，请在确认来源后通过「系统设置 → 隐私与安全性」允许打开。
- **Windows x64** 下载 `Paper-Translate-Windows-x64.zip`，完整解压后打开 Paper Translate.exe。在设置中填写接口信息，可同时启用 PDF 右键菜单。

首次使用引擎需要联网安装依赖和下载模型，请预留数 GB 磁盘空间。翻译文本会发送到你配置的接口，可能产生费用。

## 本次更新

- 修复某些下标连字导致的整段英文回退。遇到保留原位的公式时，后续正文按真实笔画避让。
- 根据栏位和相邻页面识别断词，联合翻译被拆开的句子，核对每栏的公式编号与顺序。
- 当版面识别漏掉连续正文时，根据同栏上文的字体、字号、行距和边界找回段落，在原位翻译。
- Mac 可直接拖入 PDF，或在访达中右键选择「服务 → 翻译 PDF」。Windows 可右键选择「翻译 PDF」。右键操作按当前设置翻译全文。
- 默认只在原文件旁保存 `原文件名-译文.pdf`。重名时自动编号，不覆盖已有文件，不创建任务文件夹。可手动选择双语对照或两种输出。
- 英译中默认保护公式，并用本机 MinerU 辅助核对。译文直接排入原段落，取消页底补译。若整段空间不足，优先保留公式位置，在公式之间替换文字。检测到无法安全替换的正文时，会保留原文并提示核对页码。图表内部和参考文献通常保留原样，扫描件请切换至扫描件模式。

从旧正式版升级会沿用接口配置。首次安装默认使用公式保护和单份译文。测试版配置独立保存。部分列表项、公式内英文、代码及图表说明可能保留原文。校验只能发现部分排版问题，阅读关键推导时请对照原稿。

## 设置与输出

如果需要指定页码，请在应用中选择 PDF 后输入 `2-4` 或 `1,3,5`。单语输出保持原页尺寸，双语输出将等高的原文和译文左右并排。详见[排版实现及限制](OBJECT_LAYOUT.md)。

Windows 11 如果没有看到右键菜单项，请展开「显示更多选项」。取消勾选后保存即可移除入口。移动程序文件夹后请重新启用。

接口需兼容 OpenAI。设置、密钥（当前用户配置文件明文）及文档缓存位于 Windows 的 `%LOCALAPPDATA%/Paper Translate`、macOS 的 `~/Library/Application Support/Paper Translate`。可在设置的「文档缓存」中逐项清理。

## 开发

使用带 Tk 的 Python 3.12 执行 `python desktop.py` 可调试 Windows 前端。构建分发包时使用 uv 安装的干净 CPython 3.12.13，执行 `python -I tools/build.py`。macOS 需要 Swift 编译器和 iconutil，Windows 使用 .NET Framework 的 csc。运行 `python tools/verify_engines.py` 检查两个引擎环境。

核心翻译代码来自 csukingzq/dsh-pdf-translator 的 1.2.1 及后续本地公式修复（含 Mishchenko 公式分块）。项目采用 AGPL-3.0，附带原许可证和第三方声明。发行包中的 CPython 及随附组件的许可证见 python 目录。
