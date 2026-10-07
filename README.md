# stream-filter

流式视频实时语义过滤与学习辅助系统。面向会议、网课等流式音视频场景，在本地实时判断
"哪些话值得留下"：ASR 流式转写之后、LLM 摘要之前，插入一层本地决策模型 Laya，
对每个语义单元回答三个类型化问题——话题归属（choice）、信息密度（score）、是否行动项
（noul）——只把高价值内容送入 LLM，压缩摘要输入，同时把过滤过程完整暴露给用户。

## 工作方式

- 决策完全在本地推理（ONNX Runtime，CPU），不上传音频与转写文本
- 低置信度保守放行：宁可多留一句废话，不漏掉一句要点
- 过滤强度滑块实时调节保留阈值，被过滤句保留在界面上并给出理由
- 摘要层走 OpenAI 兼容接口或本地 Ollama，凭据只从环境变量读取
- 附带桌宠（可独立窗口），状态机映射当前过滤状态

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
│   ├── server/         # FastAPI 服务 + Web 界面（含桌宠）
│   └── cli.py          # 终端 demo
├── config/             # default.yaml / thresholds.yaml（可按平台覆盖）
├── scripts/            # 模型下载、服务启动
├── tests/              # 单元测试 + 级联/parity 集成测试
├── fixtures/           # 测试音频与其文案
└── docs/               # 架构、接口协议、协作规范
```

## 快速开始

需要 Python 3.11-3.13。macOS 上建议先装好 libsndfile（`brew install libsndfile`）。

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -e ".[dev]"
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

# Web 界面 + 桌宠：浏览器打开 http://127.0.0.1:8300
.venv/bin/python scripts/serve.py
```

首次运行会自动下载 whisper small 模型（约 461MB）。测试音频可以用 fixtures 里的文案重新生成：

```bash
grep -v '^#' fixtures/meeting_transcript.txt | sed '/^$/d' | say -v Tingting -o fixtures/meeting.aiff
```

## 实测数据（Apple M1 / 8GB，CPU 推理）

fixtures/meeting.aiff（102 秒中文组会合成音频，26 个语义单元）全链路实测：

| 指标 | 数值 |
|---|---|
| 单段三原语判定延迟 | 稳态约 3-6s（fp16，动态序列，约 1s/题） |
| 闲聊句过滤 | 食堂闲聊/宠物闲谈密度 0.0-0.3，正确过滤 |
| 实质内容保留 | 关键结论密度 5 以上，行动项内容全部保留 |
| 输入压缩 | 默认强度约 26%，滑块调高后可达 50%+ |

已知边界：noul 行动项原语在中文会议语境下欠报（真实行动项 P 约 0.4 上下，
靠保守放行兜底保留），需要方案阶段二的中文标注微调后重标定阈值；ASR 对
TTS 合成口音有少量错字（句边界→据边界）。决策延迟的瓶颈是内存带宽：
每题都要流过 617MB 权重，优化路径见 docs/architecture.md。

## 模型与许可

- Laya 决策模型：Convai Innovations 以 Apache-2.0 开源，本项目使用社区 ONNX 导出
  （默认 mizchi/laya-multilingual-onnx，fp16，与 MLX 参考实现 63 题 parity 验证）
- WhisperLiveKit：Apache-2.0
- 本项目代码：Apache-2.0
