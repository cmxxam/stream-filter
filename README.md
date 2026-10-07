# stream-filter

流式音视频实时语义过滤与本地摘要系统。面向会议、网课等场景：ASR 流式转写之后、
LLM 摘要之前，插入一层本地决策模型 Laya，对每个语义单元实时回答三个类型化问题——
话题归属（choice）、信息密度（score）、是否行动项（noul）——只把高价值内容送入
摘要层。音频、转写、决策、摘要全部在用户设备上完成，不上传任何数据。

产品方向：电脑在开会、照常办公，手机扫码变成这场会议的实时语义副屏——
哪些话重要、哪些是废话、有什么要办的事，手机上一目了然并可随时干预。
完整路线见 [docs/development-plan.md](docs/development-plan.md)。

## 创新点

**1. 全本地、零上传的隐私链路。** 转写（whisper）、语义决策（Laya）、摘要
（本地小模型）三级全部跑在本机，音频与转写文本不出设备。云端会议纪要产品
在架构上做不到这一点。

**2. 过滤在摘要之前的架构，小模型因此可用。** 摘要输入只有前面筛出的高价值句
与行动项（实测输入压缩 26%-50%），输入量小到本地 1.5B-3B 级模型即可产出合格
纪要——无 API、无月费、断网可用，隐私卖点完整闭环。

**3. 类型化三原语决策，单次前向出结果。** 每个语义单元一次批量推理同时回答
   话题归属、信息密度、行动项三个问题，marker 位置读出选项 logits、温度分桶
   校准后输出概率——决策可解释、可门控，与生成式模型逐字输出的方式相比
   延迟和成本都低一个量级。推理会话完整复刻 laya-mlx 参考实现并通过
   逐题 parity 验证。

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

## 实测数据（Apple M1 / 8GB，CPU 推理）

fixtures/meeting.aiff（102 秒中文组会合成音频，26 个语义单元）全链路实测：

| 指标 | 数值 |
|---|---|
| 单段三原语判定延迟 | 稳态约 3-6s（fp16，动态序列，约 1s/题） |
| 闲聊句过滤 | 食堂闲聊/宠物闲谈密度 0.0-0.3，正确过滤 |
| 实质内容保留 | 关键结论密度 5 以上，行动项内容全部保留 |
| 输入压缩 | 默认强度约 26%，滑块调高后可达 50%+ |

已知边界：noul 行动项原语在中文会议语境下欠报（真实行动项 P 约 0.4 上下，
靠保守放行兜底保留），需要中文标注微调后重标定阈值；ASR 对 TTS 合成口音有
少量错字。这些都在下面的优化路线里。

## 后续优化路线

按投入产出排序，完整计划（含验收标准）见
[docs/development-plan.md](docs/development-plan.md)：

1. **系统声音捕获**——macOS ScreenCaptureKit / Windows WASAPI loopback /
   Linux PipeWire monitor，会议软件播放什么就转写什么，实现"开会照常办公"。
2. **手机副屏**——配对二维码 + 令牌鉴权、移动端 PWA、实时视图与操作、
   句子收藏，SSE/REST 协议直接复用。
3. **本地小模型摘要默认化**——过滤后短输入 + 结构化提示词，本地
   1.5B-3B 模型盲评对齐 API 效果，断网全功能。
4. **决策延迟优化**——当前瓶颈是内存带宽（每题流过 617MB 权重）。路径：
   MLX 原生运行时（Apple Silicon 统一内存驻留）、同 state 三题共享 encoder
   计算的前缀缓存、动态维度 INT8 导出。`DecisionSession` 接口与 parity
   基准（tests/test_parity.py）已就位，新运行时即插即验。
5. **中文场景微调**——500-1000 条中文会议标注（话题/密度/行动项三维），
   LoRA 微调 + 温度重拟合，直接改善行动项检出与密度分布。
6. **账号与会话历史**——SQLite 存账号/配对/会话/纪要，历史回看与
   Markdown 导出。

## 快速开始

需要 Python 3.11-3.13；音频读取依赖系统 libsndfile（macOS 可通过 Homebrew 安装
libsndfile，Ubuntu 安装 libsndfile1）。

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/python scripts/download_models.py            # 决策模型（默认 fp16，约 617MB）
```

摘要层二选一（不配也能跑，主链路不受影响）：

```bash
export OPENAI_BASE_URL=https://你的兼容网关/v1
export OPENAI_API_KEY=sk-...
# 或者本机 Ollama：config/default.yaml 里 llm.provider 改为 ollama
```

跑起来：

```bash
# 终端 demo：对音频文件跑完整链路，逐段输出判定
.venv/bin/python -m stream_filter.cli fixtures/meeting.aiff

# Web 界面：浏览器打开 http://127.0.0.1:8300
.venv/bin/python scripts/serve.py
```

首次运行会自动下载 whisper small 模型（约 461MB）。测试音频可以用 fixtures 里的
文案重新生成：

```bash
grep -v '^#' fixtures/meeting_transcript.txt | sed '/^$/d' | say -v Tingting -o fixtures/meeting.aiff
```

## 目录结构

```
stream-filter/
├── src/stream_filter/
│   ├── asr/            # WhisperLiveKit 接入、音频文件源、PCM 事件
│   ├── segmenter/      # 句边界、连贯性评分、增量缓冲重组
│   ├── decision/       # Laya 引擎门面、三原语 prompt、温度校准、级联路由
│   ├── runtime/        # DecisionSession 接口 + ONNX 实现（新运行时在此扩展）
│   ├── filter/         # 阈值策略（滑块映射）、快慢双缓冲
│   ├── llm/            # 摘要调度、API/Ollama 适配
│   ├── state/          # 会话状态、话题追踪
│   ├── pipeline.py     # 全链路编排与事件总线
│   ├── server/         # FastAPI 服务 + Web 界面
│   └── cli.py          # 终端 demo
├── config/             # default.yaml / thresholds.yaml（可按平台覆盖）
├── scripts/            # 模型下载、服务启动
├── tests/              # 单元测试 + 级联/parity 集成测试
├── fixtures/           # 测试音频与其文案
└── docs/               # 架构、接口协议、协作规范、开发计划
```

## 模型与许可

- Laya 决策模型：Convai Innovations 以 Apache-2.0 开源，本项目使用社区 ONNX 导出
  （默认 mizchi/laya-multilingual-onnx，fp16，与 MLX 参考实现逐题 parity 验证）
- WhisperLiveKit：Apache-2.0
- 本项目代码：Apache-2.0
