# Paper Translate
适用于 Windows x64 和 Apple Silicon Mac（macOS 14 或更新版本）的本地 PDF 翻译应用。

从本私有仓库的 Releases 下载对应系统的压缩包。Windows 请先完整解压，双击 Paper Translate.exe。Mac 请解压，把 Paper Translate.app 拖入「应用程序」后打开。当前构建未购买代码签名或 Apple 公证，系统可能要求在「隐私与安全性」确认打开。

选择 PDF，填入兼容 OpenAI 的接口地址、模型名称与 API 密钥，选择输出位置后开始翻译。页码支持 `all`、`2-4` 或 `1,3,5`。在「输出格式」可选单语译文（mono）、双语对照（dual）或两种都生成，默认生成两种。MinerU Standard 先在本机识别扫描件，另附识别版 PDF。首用需联网安装对应的运行环境并下载缺失模型，请预留数 GB 磁盘空间。识别使用本地计算，翻译文本发送到你配置的接口并按服务商规则计费。

设置、密钥（当前用户配置文件明文）及文档缓存位于 Windows 的 `%LOCALAPPDATA%/Paper Translate`、macOS 的 `~/Library/Application Support/Paper Translate`。可在「文档缓存」中逐项清理，成果保存在所选输出目录。

## 开发
使用带 Tk 的 Python 3.12 执行 `python desktop.py`。构建分发包时使用 uv 安装的干净 CPython 3.12.13，执行 `python -I tools/build.py`。Windows 构建使用 .NET Framework 的 csc。原生流水线在 Windows 和 macOS 上构建、启动并检查依赖，版本标签生成 GitHub Release。

核心翻译代码来自 csukingzq/dsh-pdf-translator 的 1.2.1 及后续本地公式修复（含 Mishchenko 公式分块）。项目采用 AGPL-3.0，附带原许可证和第三方声明。发行包中的 CPython 及随附组件的许可证见 python 目录。
