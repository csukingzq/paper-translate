# Paper Translate

[下载 v0.4.0 正式版](https://github.com/csukingzq/paper-translate/releases/tag/v0.4.0)

## 使用方法

- **Mac（Apple 芯片，macOS 14 及以上）** 下载 `Paper-Translate-macOS-arm64.tar.gz`，解压后把 Paper Translate 拖入「应用程序」，替换旧版。首次打开后，点右下角齿轮确认接口、模型和密钥。应用未经 Apple 公证，如被系统拦截，请在确认来源后通过「系统设置 → 隐私与安全性」允许打开。
- **Windows 10（2004 及以上）或 Windows 11，x64** 下载 `Paper-Translate-Windows-x64.zip`，将整个文件夹解压到固定位置，打开顶层的 `Paper Translate.exe`。不用单独安装 Python 或 .NET 8。首次使用在设置里填写接口地址、模型和 API 密钥。请保留程序旁的 ui、python 和 work 文件夹。

首次使用引擎需要联网安装依赖和下载模型，请预留数 GB 磁盘空间。翻译文本会发送到你配置的接口，可能产生费用。

## 本次更新

- Windows 改用 WinUI 3。点击选择或拖入一份 PDF，按需设置页码和输出格式。翻译过程中可停止，完成后可以直接打开译文。
- Windows 首次打开自动为当前用户注册「翻译 PDF」，不改变 PDF 默认打开方式。在设置中勾选或取消勾选后立即生效，换目录后重新启动一次即可更新入口。
- 新增跨页短行断词修复。根据后续段落的左边界判断短行所在栏，用文中出现过的完整单词验证拼接。在部分跨页句子中联合翻译两侧内容，避免误加句号。保护换行前后的公式分组。
- Mac 可直接拖入 PDF，或在访达中右键选择「服务 → 翻译 PDF」。Windows 可右键选择「翻译 PDF」。右键操作按当前设置翻译全文。
- 默认只在原文件旁保存 `原文件名-译文.pdf`。重名时自动编号，不覆盖已有文件，不创建任务文件夹。可手动选择双语对照或两种输出。
- 英译中默认保护公式，并用本机 MinerU 辅助核对。译文直接排入原段落，取消页底补译。若整段空间不足，优先保留公式位置，在公式之间替换文字。检测到无法安全替换的正文时，会保留原文并提示核对页码。图表内部和参考文献通常保留原样，扫描件请切换至扫描件模式。

从旧正式版升级会沿用接口配置。首次安装默认使用公式保护和单份译文。测试版配置独立保存。部分列表项、公式内英文、代码及图表说明可能保留原文。校验只能发现部分排版问题，阅读关键推导时请对照原稿。

## 设置与输出

如果需要指定页码，请在应用中选择 PDF 后输入 `2-4` 或 `1,3,5`。单语输出保持原页尺寸，双语输出将等高的原文和译文左右并排。详见[排版实现及限制](OBJECT_LAYOUT.md)。

在 Windows 资源管理器中右键单个 PDF，选择「翻译 PDF」。Windows 11 可在「显示更多选项」中找到该命令。设置里还可启用 Windows 11 一级菜单扩展。扩展是独立的未签名 MSIX，需要系统允许安装，可能需要管理员确认。未安装扩展也可使用经典菜单。取消勾选右键翻译后，经典菜单会移除，扩展会隐藏命令。可在系统的「已安装的应用」中卸载 Paper Translate 资源管理器扩展。

接口需兼容 OpenAI。设置、密钥（当前用户配置文件明文）及文档缓存位于 Windows 的 `%LOCALAPPDATA%/Paper Translate`、macOS 的 `~/Library/Application Support/Paper Translate`。可在设置的「文档缓存」中逐项清理。

## 开发

构建分发包时使用 uv 安装的干净 CPython 3.12.13，执行 `python -I tools/build.py`。macOS 需要 Swift 编译器和 iconutil。Windows 在 x64 Native Tools Command Prompt 中构建，需要 .NET 8 SDK、MSVC 和 Windows 11 SDK。运行 `python tools/verify_engines.py` 检查两个引擎环境。

核心翻译代码来自 csukingzq/dsh-pdf-translator 的 1.2.1 及后续本地公式修复（含 Mishchenko 公式分块）。项目采用 AGPL-3.0，附带原许可证和第三方声明。发行包中的 CPython 及随附组件的许可证见 python 目录。
