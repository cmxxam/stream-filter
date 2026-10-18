# 组件与下载

## 软件安装与系统要求

| 软件 | 系统与处理器 | 当前交付 |
|---|---|---|
| 声页桌面软件 | macOS 14.2及以上，Apple芯片 | 提供本地安装包；当前实测系统为macOS 26.6.2 |
| Windows桌面软件 | 目标为Windows 10/11，64位x64 | 当前没有可交付的安装包，不将组件支持等同软件已完成 |
| Intel Mac桌面软件 | 需要独立构建 | 当前没有安装包 |
| Linux桌面软件 | 需要独立采集和打包 | 当前没有安装包 |
| 手机副屏 | 与电脑配对后通过浏览器访问 | 当前没有独立手机安装包；不在手机上部署下列本地模型 |

macOS 14.2是当前软件的最低要求，不代表所有系统小版本都已实测。指定软件的声音采集依赖系统能力；麦克风需系统授权。在线服务的兼容范围也不能代替桌面声音采集的兼容范围。

## 已接入的本地识别与分析

这些是模型或运行组件，由软件的“服务设置”管理。模型文件无需双击安装，不需要填写在线服务密钥。

| 组件与下载 | 用途 | 系统范围 | 当前状态 |
|---|---|---|---|
| [Qwen3-ASR 0.6B Apple加速模型](https://huggingface.co/mlx-community/Qwen3-ASR-0.6B-8bit/tree/main) | 当前默认本地语音转写，本场背景与术语参与识别 | Apple芯片，MLX要求macOS 14及以上；本软件要求14.2及以上 | 已接入并实测 |
| [Qwen3-ASR 0.6B ONNX模型](https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25.tar.bz2) | 其他处理器的本地语音转写 | Windows x64、Intel Mac、Linux需对应sherpa-onnx运行组件 | 组件已接入；不代表这些桌面软件包已交付 |
| [Qwen3-ASR 1.7B Apple加速模型](https://huggingface.co/mlx-community/Qwen3-ASR-1.7B-8bit/tree/main) | 对疑似错误录音提供独立候选，约2.5GB | Apple芯片，macOS 14.2及以上 | 可选录音对照，已实测；耗时可能较长 |
| [Qwen3-ASR 1.7B ONNX模型](https://huggingface.co/thieunv-asilla/sherpa-onnx-qwen3-asr-1.7B-int8/tree/main) | 其他处理器的独立录音对照 | Windows x64、Intel Mac、Linux需对应运行组件 | 下载入口已提供，尚未实机运行验证 |
| [SenseVoice模型](https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2) | 可切换的本地语音识别，约229MB | 使用跨平台ONNX运行组件；本软件系统要求不变 | 已接入；此接入不支持术语提示 |
| [Whisper small模型](https://huggingface.co/Systran/faster-whisper-small/tree/main) · [运行组件](https://github.com/SYSTRAN/faster-whisper) | 可切换的本地转写 | Windows x64、macOS、Linux，使用对应运行组件 | 已接入；显卡加速另有驱动要求，CPU可运行 |
| [Whisper small原始权重](https://openaipublic.azureedge.net/main/whisper/models/9ecf779972d90ba49c06d968637d720dd632c55bbf19d441fb42bf17a411e794/small.pt) · [发布方说明](https://github.com/openai/whisper) | Whisper识别组件使用的配套权重 | 通过对应PyTorch运行组件；本软件要求macOS 14.2及以上 | 可选模型，默认安装包不包含 |
| [MLX Whisper模型](https://huggingface.co/mlx-community/whisper-small-mlx/tree/main) | Apple芯片上的Whisper识别组件 | Apple芯片，使用MLX | 可选权重，默认安装包包含运行组件 |
| [Laya多语言FP16模型](https://huggingface.co/mizchi/laya-multilingual-onnx/tree/main) | 逐句相关性、信息价值和任务判断 | ONNX Runtime支持的平台；无需Apple专用运行方式 | 当前默认本地判断模型 |
| [Laya多语言INT8模型](https://huggingface.co/Sharjeelbaig/laya-multilingual-onnx-int8/tree/main) | 可选判断模型 | ONNX Runtime支持的平台 | 可下载；切换与质量需要独立检查 |

## 在线服务与其他组件

在线服务没有本地模型安装包。使用时需要相应服务账户和凭据，可能产生费用；没有开启时不调用。下面明确区分已接入与拟接入。

| 服务或组件 | 地址 | 用途 | 系统及状态 |
|---|---|---|---|
| DeepSeek 4.1-Flash | [官方服务](https://platform.deepseek.com/) · [接口说明](https://api-docs.deepseek.com/) | 已接入文字核查、总结、译文和结构图整理；不接收本地录音进行语音识别 | 通过网络使用，模型名称由软件预设；当前仅使用指定Flash模型 |
| Fun-ASR-Realtime | [开通入口](https://bailian.console.aliyun.com/) · [官方说明](https://help.aliyun.com/zh/model-studio/fun-asr-realtime-websocket-api) | 实时声音流识别，会议背景与术语可在录制中更新 | 适配与独立配置入口已实现；需对应地区密钥和工作空间，真实服务识别验收待完成 |
| Groq Whisper及兼容语音服务 | [Groq控制台](https://console.groq.com/keys) · [语音接口](https://console.groq.com/docs/speech-to-text) | 按设定语段发送WAV并返回文字与时间；兼容服务需填写地址、模型及其专用凭据 | 分段适配与配置入口已实现，含网络等待；真实服务识别验收待完成 |
| 流式Zipformer中英模型 | [模型下载](https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-streaming-zipformer-bilingual-zh-en-2023-02-20.tar.bz2) · [官方说明](https://k2-fsa.github.io/sherpa/onnx/pretrained_models/online-transducer/zipformer-transducer-models.html) | 拟接入本地即时出字和热词识别 | 对应Windows/macOS/Linux运行组件；当前尚未接入，质量和延迟未实测 |
| Jev | [TypeSafe正式接口](https://docs.typesafe.ai/api) | 一次请求进行相关性、内容价值和明确任务判断，使用独立凭据 | 正式HTTP适配与配置入口已实现；尚未使用有效凭据测量实际中文质量与延迟，无本地权重安装包 |
| Ollama | [macOS下载](https://ollama.com/download/mac) · [Windows下载](https://ollama.com/download/windows) · [Linux下载](https://ollama.com/download/linux) | 本地总结适配组件 | 官方要求macOS 14及以上，Apple芯片或Intel；Windows 10 22H2及以上；Linux提供amd64/arm64包。当前桌面设置使用DeepSeek，尚无Ollama桌面选择入口；安装Ollama不代表自动启用 |
| Qwen2.5 7B | [Ollama模型页面](https://ollama.com/library/qwen2.5:7b) | 本地总结适配的默认模型，约4.7GB | 依赖Ollama对应系统版本；未包含在声页安装包，当前桌面软件不会自动下载或启用 |

## 配套运行组件

| 组件 | 官方地址 | 使用方式与系统要求 |
|---|---|---|
| sherpa-onnx | [发行下载](https://github.com/k2-fsa/sherpa-onnx/releases/tag/v1.13.8) | 对应Windows x64、macOS arm64/x64、Linux等发行文件；软件使用时随程序提供，无需用户选择开发库 |
| ONNX Runtime | [官方安装说明](https://onnxruntime.ai/docs/install/) | 用于Laya和ONNX识别模型；平台最低版本随发行文件而异，上游说明不能代替本软件实测 |
| MLX | [官方系统要求](https://ml-explore.github.io/mlx/build/html/install.html) | 当前Apple加速方式要求Apple芯片和macOS 14及以上；随软件管理，无Windows版Apple加速组件 |
| yt-dlp | [官方发行下载](https://github.com/yt-dlp/yt-dlp/releases) | 获取平台已有字幕；当前软件内置，不需要安装命令行工具 |

软件不会要求普通用户安装开发环境或填写模型文件位置。对尚未交付的软件平台，这份清单只说明组件来源和接入状态。

Ollama具体要求见[macOS系统说明](https://docs.ollama.com/macos)、[Windows系统说明](https://docs.ollama.com/windows)和[Linux安装说明](https://docs.ollama.com/linux)。可选显卡加速需要满足对应驱动要求；模型文件本身不规定操作系统版本，实际兼容范围由配套运行组件和声页安装包共同决定。
