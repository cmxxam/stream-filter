# stream-filter

当前源码版本 **0.2.0**。版本变化见 [CHANGELOG.md](CHANGELOG.md)，macOS 桌面构建与使用见 [桌面应用说明](docs/desktop-app.md)。持续监听工作区的设计与实现边界见 [实时工作区方案](docs/live-workspace-design.md)。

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

**4. 全文与逐句判断同时查看。** ASR 原文独立保存，过滤句仍完整可读；选句和音频播放与逐句面板关联，显示话题、信息密度、任务概率及依据。低置信度时保守放行，过滤强度滑块实时改变保留阈值。

**5. 决策与摄入解耦的流式架构。** ASR 事件流、语义分片、三原语推理、摘要生成
   摄入与决策通过异步队列分开，推理在线程中执行；快缓冲用于界面显示，
   慢缓冲按条数、时间和话题切换触发摘要，避免每句话都请求摘要模型。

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

## 当前功能与开发状态

| 能力 | 当前状态 | 使用说明 |
|---|---|---|
| 音频文件输入 | 已实现 | 支持 soundfile 可读取的格式；桌面文件按 30 秒读取、重采样和识别，使用逐词时间关联原句 |
| 全文与逐句阅读 | 已实现 | ASR 原文独立累积，不截断最近 300 段；选句、音频定位、回听及完整 Markdown 导出 |
| macOS 桌面应用 | 已实现源码与本机构建 | 内置本地模型、原生文件选择与服务启停；仅监听本机，默认关闭摘要，尚未提供公证发行包 |
| 浏览器麦克风 | 已实现通道 | 需要浏览器授予权限及安全上下文，实机录音仍待验收 |
| 语义分片与 Laya 决策 | 已实现 | 三原语概率、过滤依据、低置信度保留、实时强度调节 |
| 摘要 | 已实现 API/Ollama 适配 | 当前默认 API；选择本机 Ollama 后本地生成 |
| 手机配对 | 已实现 | 二维码、一次性邀请、限时设备凭据、电脑撤销 |
| 事件续传 | 已实现 | SSE/WebSocket 补发内存保留事件，历史缺失明确提示 |
| 桌面会议阅读 | 已实现 | 翻看原文时暂停跟随、提示新片段、回到最新，支持行动项筛选；计数针对当前保留视图 |
| 系统声音捕获 | 当前桌面未接入 | macOS 捕获独立开发；选定应用、共享服务接入与实时跟会待完成，B 负责 Windows |
| 手机排版、PWA | 待开发与实机验收 | 配对后的现有页面可访问，完整手机交互归 T004 |
| 摘要逐条来源 | 协议、查询与原句查看已接入，真实模型待验收 | 展开原句并定位到转写上下文，按会话与编号匹配，提示视图外来源及配对失效 |
| 收藏、会话历史、账号 | 待开发 | T005/T010 实现 SQLite 保存、历史、导出和账号隔离 |

实时浏览器界面已存在；持续跟上真实会议的速度、手机后台行为和摘要质量
需要各自验收，协议测试不能代替这些结果。

## 文件回放实测（2026-10-07）

Apple M1 / 8GB，Whisper small 与 Laya fp16 ONNX。输入为 102.021 秒中文组会合成音频。
测试覆盖文件转写、分片与决策，终端入口未启用摘要。
完整逐段输出和原始结束统计见 [历史回放记录](docs/evaluation-20261007.md)。

| 指标 | 历史运行结果 |
|---|---|
| 语义片段 | 26 段 |
| 过滤 / 高价值 | 7 段 / 2 段 |
| 行动项标记 | 1 条，尚非人工标注的召回指标 |
| 输入字符压缩 | 26% |
| 逐段决策耗时 | 2783–14485 ms，存在长尾 |
| ASR 会话耗时 | 870.867 秒，包括处理与等待 |

食堂闲聊被过滤，宠物片段因低置信度保留；带期限的任务文本得到保留，
但没有全部标记为行动项。记录也包含实质内容被过滤、错字与句子碎片。
这组历史数据用于诊断和复测，当前版本尚需以同批输入重新验证实时性能与质量。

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

### 1. 创建开发环境

需要 Python 3.11–3.13，下面使用 Python 3.12。在项目根目录执行。
macOS/Linux：

```bash
python3.12 -m venv env
source env/bin/activate
```

Windows PowerShell：

```powershell
py -3.12 -m venv env
.\env\Scripts\Activate.ps1
```

Windows 的 cmd 可以使用 `env\Scripts\activate.bat` 激活。
环境创建与激活方式见 [Python venv 文档](https://docs.python.org/3/library/venv.html)。
后续命令均在激活后的环境中执行。

```bash
python -m pip install -e ".[dev]"
python scripts/download_models.py
```

决策模型下载至 `models/fp16/`，包含 ONNX 图、tokenizer 和温度配置，
使用 `--variant int8` 可下载另一导出；切换时需同步配置中的变体和全部模型路径。
首次 ASR 初始化还会下载 Whisper 模型，因此准备模型时需要网络。
音频读取使用 soundfile；其常见平台 wheel 包含 libsndfile，
从源码安装或平台不匹配时需安装系统 libsndfile，见
[soundfile 安装说明](https://python-soundfile.readthedocs.io/en/latest/#installation)。

### 2. 配置摘要

服务启动前须配置摘要提供方；API 缺少凭据时直接报错：

```bash
export OPENAI_BASE_URL=https://你的兼容网关/v1
export OPENAI_API_KEY=sk-...
```

Windows PowerShell 使用：

```powershell
$env:OPENAI_BASE_URL = "https://你的兼容网关/v1"
$env:OPENAI_API_KEY = "你的API密钥"
```

API 模型与超时配置位于 `config/default.yaml` 的 `llm.api`。
使用本机摘要时，按 [Ollama 官方说明](https://docs.ollama.com/quickstart) 安装并启动服务，
准备当前配置的模型：

```bash
ollama pull qwen2.5:7b
```

将 `config/default.yaml` 中 `llm.provider` 改为 `ollama`，并核对
`llm.ollama.host` 和 `llm.ollama.model`；当前默认模型为 qwen2.5:7b。
计划中的 1.5B–3B 模型仍需 M4 质量评测，未被设为默认配置。

### 3. 启动与输入音频

跑起来：

```bash
# 终端文件转写与过滤，输出每段判定和统计
python -m stream_filter.cli fixtures/meeting.aiff

# Web 界面：浏览器打开 http://127.0.0.1:8300
python scripts/serve.py
```

浏览器打开 `http://127.0.0.1:8300`。配置话题和过滤强度后，选择本地文件输入，
或在浏览器授予麦克风权限。服务器读取的文件路径属于运行服务的电脑，
手机配对设备不能调用本机文件读取接口。

终端入口不启用摘要；Web 服务按摘要配置生成纪要。
加 `--realtime` 可按音频时长回放，默认按文件读取速度送入：

```bash
python -m stream_filter.cli fixtures/meeting.aiff --realtime
```

测试音频不随仓库提交。可以提供自己的 WAV/AIFF 等音频，或在 macOS 使用
`fixtures/meeting_transcript.txt` 生成示例：

```bash
grep -v '^#' fixtures/meeting_transcript.txt | sed '/^$/d' | say -v Tingting -o fixtures/meeting.aiff
```

### 4. 手机配对

电脑页面的“手机配对”区域可以选择本机局域网地址并生成二维码，手机连接同一
局域网后扫码，获得有期限的设备会话。电脑可以撤销全部设备；未配对设备无法读取
转写或操作服务。配对凭据当前保存在内存，服务重启后重新配对。手机排版、PWA、
收藏与历史保存仍按开发计划继续实现；当前默认局域网 HTTP 没有传输加密。

邀请默认 5 分钟有效，一次使用后失效；设备会话默认 12 小时。
浏览器短暂断线可续传最近 500 条内存事件；超过范围或服务重启后显示历史缺失。
电脑和手机需在可互通的局域网中，访客网络隔离或系统防火墙可能阻止连接。
本机麦克风可在 localhost 使用；手机的普通局域网 HTTP 地址不满足部分浏览器功能的
安全上下文要求，PWA 和亮屏保持需按 T004 的 HTTPS 与实机条件验收。

## 配置与接口

| 文件 | 用途 |
|---|---|
| config/default.yaml | ASR、分片、模型、缓冲、摘要、话题、服务地址与配对有效期 |
| config/thresholds.yaml | 话题偏离、行动项与密度阈值、低置信度规则、滑块范围 |
| config/platform/ | 可选 macos/windows/linux 配置覆盖，与默认配置按键合并 |

`decision.model_path` 等相对路径按仓库根解析；服务默认监听 `0.0.0.0:8300`。
电脑以环回地址访问管理入口，局域网设备必须配对。
GET `/events` 与 `/ws/events` 消费事件，`/ws/audio` 接收 PCM，REST 提供状态、强度和话题操作。
字段、认证、错误和续传语义见 [接口协议](docs/api.md)。

## 测试与复现

```bash
python -m playwright install chromium --only-shell
python -m ruff check src tests scripts
python -m ruff format --check src tests scripts
python -m pytest tests/ -m "not models"
python -m pytest tests/
```

模型级测试需要已下载的 `models/fp16/`；缺少模型时部分测试会跳过。
真实局域网配对测试需要已连接的 IPv4 局域网接口及允许本机监听端口。
来源查看测试使用 Chromium 和实际 HTTP 服务，覆盖原句展开、文本转义及配对撤销。
当前固定 ONNX 基准只读，不会在测试期间生成预期答案。
测试覆盖分片、阈值、话题、文件幅值、模型回归、错误传播、事件续传及真实 HTTP/SSE/WebSocket。
完整测试通过仍需结合实际会议、手机和摘要评测判断产品能力。

## 已知限制

- 当前事件和配对在进程内存，重启后需重新配对，旧事件无法全部恢复。
- 当前 ONNX 逐题推理，历史回放有长尾；模型输出概率也不保证识别所有行动项。
- ASR 错字与碎片会影响过滤结果，低置信度保留会同时保留部分闲聊。
- 文件转写异常路径已有资源清理；真实播放中断和摘要服务断网的时序仍待专项验收。
- 系统捕获、真实摘要来源忠实度、收藏、SQLite、账号和完整 PWA 按任务书继续开发。
- API 摘要会发送筛选后的文本到配置的服务；选择本机 Ollama 时摘要在本机执行。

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
| src/stream_filter/pipeline.py、cli.py | 链路编排、事件总线和终端入口 |
| src/stream_filter/server | 服务与页面 |
| config、scripts | 配置、模型下载、启动与桌面构建 |
| desktop/macos | 原生桌面窗口、文件选择与服务管理 |
| tests、fixtures、docs | 测试、音频文案与项目文档 |

## 模型与许可

- Laya 决策模型：Convai Innovations 以 Apache-2.0 开源，本项目使用社区 ONNX 导出
  （默认 mizchi/laya-multilingual-onnx，fp16，固定 ONNX 基准回归测试）
- WhisperLiveKit：Apache-2.0
- 本项目代码：Apache-2.0
