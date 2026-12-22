# ATOM ECHO 中英双语实时字幕

[English](README.md) | [简体中文](README.zh-CN.md)

ATOM Translate 是一个 Windows 桌面字幕程序和 ATOM ECHO 固件项目。它通过蓝牙 SPP 接收 M5Stack ATOM ECHO 发送的 16 kHz 单声道 PCM 音频，在电脑上完成语音识别和翻译，并在控制窗口与置顶字幕窗口中显示结果。

程序支持中文翻译成英文、英文翻译成中文，控制界面和字幕窗口支持中文与英文切换，同时支持本地处理、云端处理和本地加云端混合处理。开发时也可以使用 WAV 回放，不连接硬件即可测试桌面处理流程。

## 项目边界

本仓库中的桌面程序和固件属于项目自定义代码。硬件目标参考 [M5Stack ATOM ECHO 项目](https://github.com/M5Stack/ATOM-ECHO)。项目还使用 FunASR、sherpa-onnx、CTranslate2、OPUS-MT 模型、PySide6、pyserial、ESP-IDF 和 PlatformIO。它们的许可证和使用条件独立于项目自身许可证。

本源码快照不包含模型权重、Python 运行时、便携 ZIP、设备备份或生成的固件产物。`scripts/prepare_models.py` 会下载固定版本的模型文件并校验 SHA-256。

第三方来源和许可证审核记录请查看 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

## 硬件和软件要求

- Windows x64
- 源码运行需要 Python 3.11
- M5Stack ATOM ECHO 或兼容固件目标
- 实时字幕需要蓝牙 SPP，也可以使用 16 kHz、16 位、单声道 PCM WAV 文件回放
- 编译固件需要 PlatformIO 和 ESP-IDF 工具链
- 第一次安装依赖和模型时需要联网

## 源码安装

创建虚拟环境并安装锁定版本的依赖。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
.\.venv\Scripts\python.exe scripts\prepare_models.py
```

双击 `Start-Captions.cmd` 启动控制窗口。源码目录使用 `.venv`，单独制作的便携包可以提供 `runtime` 目录。

第一次使用本地模式前需要运行模型准备脚本。模型文件体积较大，并且具有各自的许可证，所以不会提交到源码仓库。

## 控制功能

- 选择 `zh-en` 或 `en-zh` 翻译方向
- 在中文和英文界面之间切换
- 选择本地、云端或混合处理
- 连接前刷新 Windows 串口列表
- 使用双语选项同时显示原文和译文
- 打开 WAV 文件，在没有蓝牙硬件时测试识别、翻译和字幕流程
- 云端模式使用用户自己的服务凭证，在 API 设置窗口中填写，不要提交到仓库

蓝牙串口由 Windows 分配，每台电脑可能不同。请使用 Windows 当前显示的端口，不要依赖固定端口号。

也可以从命令行指定翻译方向。

```powershell
Start-Captions.cmd --direction zh-en
.\.venv\Scripts\python.exe scripts\replay.py path\to\sample.wav --direction en-zh
```

## 固件

使用 PlatformIO 编译 ATOM ECHO 固件。

```powershell
pio run -d firmware
pio run -d firmware -t upload --upload-port COMxx
```

将 `COMxx` 替换为当前 Windows 安装为开发板分配的端口。烧录固件或进行串口诊断前，请停止桌面字幕会话，避免端口被占用。

固件采集麦克风音频，并通过经典蓝牙 SPP 发送带帧头的 PCM 数据。桌面程序负责校验协议、缓冲音频、执行 VAD 和流式识别，并调度翻译与字幕更新。

## 回放和测试

使用 16 kHz 单声道 WAV 文件回放桌面处理流程。

```powershell
.\.venv\Scripts\python.exe scripts\replay.py path\to\sample.wav --backend local --direction zh-en
```

运行自动化测试。

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

WAV 回放可以验证桌面处理流程，但不会模拟蓝牙传输、麦克风噪声、Windows 设备枚举或 ATOM ECHO 实体按键。

## 模型来源

模型准备脚本记录了 ASR、VAD、语种复核、关键词和 OPUS-MT 翻译资源的固定版本与 SHA-256 校验值。分发准备好的模型目录前，应分别审核上游模型许可证。仓库只分发下载脚本和锁定信息，不分发模型权重。

## 许可证状态

本仓库中的自定义应用程序和固件代码采用根目录 `LICENSE` 中的 MIT License。第三方依赖、模型权重、供应商协议和目录数据继续适用各自的使用条件，详见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

## 公开发布检查

- 选择并加入项目许可证
- 审核第三方声明和模型再分发条款
- 运行测试并在干净目录验证模型准备脚本
- 确认暂存区没有凭据、本机路径、构建产物和设备备份
- 有条件时在目标硬件上编译并测试固件
