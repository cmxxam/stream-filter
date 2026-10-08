# stream-filter

流式音视频实时语义过滤与本地摘要系统。面向会议、网课等场景：ASR 流式转写之后、
LLM 摘要之前，插入一层本地决策模型 Laya，对每个语义单元实时回答三个类型化问题——
话题归属（choice）、信息密度（score）、是否行动项（noul）——只把高价值内容送入
摘要层。转写与决策在电脑本地执行；摘要支持 API 与 Ollama，当前默认使用 API。
选择本机 Ollama 后，摘要也在电脑本地执行。

产品方向：电脑在开会、照常办公，手机扫码变成这场会议的实时语义副屏——
哪些话重要、哪些是废话、有什么要办的事，手机上一目了然并可随时干预。
完整路线见 [docs/development-plan.md](docs/development-plan.md)。
程序员分工、可直接转发的任务书与交付要求见 [docs/team-assignment.md](docs/team-assignment.md)。

## 创新点

**1. 本地处理的隐私链路。** 转写（whisper）、语义决策（Laya）跑在本机；
摘要选择本机 Ollama 时也在本机完成。全本地默认配置与小模型质量评测见 M4。

**2. 过滤在摘要之前，减少模型输入。** 摘要输入只有前面筛出的高价值句
与行动项。计划在 M4 测量输入压缩比例并验证
本地 1.5B-3B 级模型的纪要质量与断网运行能力。

**3. 类型化三原语决策。** 当前 ONNX 运行时逐题完成三个问题的推理，
   然后按话题、行动项、信息密度的顺序分类。marker 位置读出选项 logits、温度分桶
   校准后输出概率，决策附带依据。现有测试与固定 ONNX 基准逐题比较；
   尚无独立 MLX 运行时对照测试。

**4. 过滤过程透明、决定权可收回。** 被滤句变灰并标注原因（话题偏离/密度不足/
   低置信度放行），每个判定附带三层概率明细；低置信度一律保守放行，宁可多留
   一句废话不漏一句要点；过滤强度滑块实时改变保留阈值。

**5. 决策与摄入解耦的流式架构。** ASR 事件流、语义分片、三原语推理、摘要生成
   四级以异步队列衔接，推理耗时不阻塞转写摄入；快慢双缓冲让 UI 实时刷新而
   LLM 异步攒批，话题切换自动触发分段摘要。

**6. 双设备副屏形态（开发中）。** 手机零计算，只作为电脑服务的远程界面：电脑
   用系统音频回环捕获会议声音（不占麦克风、不抢焦点），手机扫码即得同频实时
   视图与操作能力，跨 iOS / Android / HarmonyOS，无需原生应用。

## 系统链路

```mermaid
flowchart LR
    A[音频输入<br/>麦克风/文件，系统回环开发中] --> B[Whisper 流式 ASR]
    B -->|累积行新增后缀| C[语义分片器<br/>句边界+连贯性+缓冲重组]
    C -->|完整语义单元| D[Laya 决策层<br/>choice+score+noul]
    D --> E[级联过滤<br/>话题→行动项→密度]
    E -->|filtered+理由| F[转写流标注]
    E -->|保留句| G[快缓冲：界面实时]
    E -->|保留句| H[慢缓冲：攒批]
    H --> I[摘要层<br/>本地小模型/API]
    I --> F
    D --> J[话题追踪]
    J -->|切换触发| H
```

模块细节与运行时扩展方式见 [docs/architecture.md](docs/architecture.md)，
对外接口协议（SSE / WebSocket / REST）见 [docs/api.md](docs/api.md)。

## 评测要求

行动项召回、输入压缩、决策延迟和摘要忠实度按 M4 使用真实标注输入核验。
性能报告须包含命令、原始输出、设备和测量方法。模型测试可通过
`python -m pytest tests/` 复现；模型缺失造成的跳过需单独报告。

## 后续优化路线

按投入产出排序，完整计划（含验收标准）见
[docs/development-plan.md](docs/development-plan.md)：

1. **系统声音捕获**——macOS ScreenCaptureKit / Windows WASAPI loopback /
   Linux PipeWire monitor，会议软件播放什么就转写什么，实现"开会照常办公"。
2. **手机副屏**——配对二维码 + 令牌鉴权、移动端 PWA、实时视图与操作、
   句子收藏，SSE/REST 协议直接复用。
3. **本地小模型摘要默认化**——过滤后短输入 + 结构化提示词，本地
   1.5B-3B 模型与 API 使用同批输入盲评，验证断网功能。
4. **决策延迟优化**——测量各阶段延迟并验证性能瓶颈。研究路径：
   MLX 原生运行时（Apple Silicon 统一内存驻留）、同 state 三题共享 encoder
   计算的前缀缓存、动态维度 INT8 导出。`DecisionSession` 接口与 parity
   基准（tests/test_parity.py）已就位，新运行时即插即验。
5. **中文场景微调**——500-1000 条中文会议标注（话题/密度/行动项三维），
   LoRA 微调 + 温度重拟合，直接改善行动项检出与密度分布。
6. **账号与会话历史**——SQLite 存账号/配对/会话/纪要，历史回看与
   Markdown 导出。

## 快速开始

需要 Python 3.11-3.13；音频读取依赖 libsndfile。安装系统与项目依赖后，
在已激活的 Python 环境中运行以下命令。

```bash
python -m pip install -e ".[dev]"
python scripts/download_models.py
```

服务启动前须配置摘要提供方；API 缺少凭据时直接报错：

```bash
export OPENAI_BASE_URL=https://你的兼容网关/v1
export OPENAI_API_KEY=sk-...
# 或者本机 Ollama：config/default.yaml 里 llm.provider 改为 ollama
```

跑起来：

```bash
# 终端 demo：对音频文件跑完整链路，逐段输出判定
python -m stream_filter.cli fixtures/meeting.aiff

# Web 界面：浏览器打开 http://127.0.0.1:8300
python scripts/serve.py
```

首次运行会自动下载 whisper small 模型（约 461MB）。测试音频可以用 fixtures 里的
文案重新生成：

```bash
grep -v '^#' fixtures/meeting_transcript.txt | sed '/^$/d' | say -v Tingting -o fixtures/meeting.aiff
```

电脑页面的“手机配对”区域可以选择本机局域网地址并生成二维码，手机连接同一
局域网后扫码，获得有期限的设备会话。电脑可以撤销全部设备；未配对设备无法读取
转写或操作服务。配对凭据当前保存在内存，服务重启后重新配对。手机排版、PWA、
收藏与历史保存仍按开发计划继续实现；当前默认局域网 HTTP 没有传输加密。

本机处理入口在加载推理模块前设置 `ORT_DISABLE_TELEMETRY=1`，依照
[ONNX Runtime 1.30 隐私文档](https://raw.githubusercontent.com/microsoft/onnxruntime/v1.30.0/docs/Privacy.md)
关闭该版本的 POSIX 遥测初始化。

## 目录结构

| 目录 | 内容 |
|---|---|
| src/stream_filter/asr | WhisperLiveKit、文件源与 PCM 事件 |
| src/stream_filter/segmenter | 句边界与缓冲重组 |
| src/stream_filter/decision | 三原语与级联决策 |
| src/stream_filter/runtime | 推理接口与 ONNX 实现 |
| src/stream_filter/filter | 阈值策略与双缓冲 |
| src/stream_filter/llm | 摘要与提供方适配 |
| src/stream_filter/state | 会话与话题状态 |
| src/stream_filter/server | 服务与页面 |
| config、scripts | 配置、模型下载与启动 |
| tests、fixtures、docs | 测试、音频文案与项目文档 |

## 模型与许可

- Laya 决策模型：Convai Innovations 以 Apache-2.0 开源，本项目使用社区 ONNX 导出
  （默认 mizchi/laya-multilingual-onnx，fp16，固定 ONNX 基准回归测试）
- WhisperLiveKit：Apache-2.0
- 本项目代码：Apache-2.0
