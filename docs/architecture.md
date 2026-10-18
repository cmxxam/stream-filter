# 架构说明

## 全链路

```mermaid
flowchart LR
    A[音频输入<br/>macOS软件 / 麦克风 / 文件] --> B[SenseVoice或Whisper<br/>流式 ASR]
    B -->|累积行的新增后缀| C[语义分片器<br/>句边界 + 连贯性 + 缓冲重组]
    C -->|完整语义单元| D[Laya 决策层<br/>choice + score + choice]
    D --> E[级联过滤<br/>阈值策略 + 滑块]
    E -->|filtered + 理由| F1[UI 转写流标注]
    E -->|保留句| G[快缓冲：UI 实时]
    E -->|保留句| H[慢缓冲：攒批]
    H -->|条数 / 时间 / 话题切换| I[LLM 摘要<br/>API 或 Ollama]
    I --> F1
    D --> J[话题追踪<br/>连续确认防抖]
    J -->|切换事件| H
```

## 三原语与级联顺序

当前 ONNX 运行时逐题推理三个问题，随后按话题、行动项、密度的顺序分类：

1. **topic（choice）**：候选 = 会话话题表 + "其他闲聊"。闲聊概率高出最优话题
   `off_topic_margin`、达到当前置信度门槛且至少0.80 → 过滤（理由：话题偏离）；中等冲突保留复核
2. **density（score）**：0-10 级量表取期望值。低于 `keep_min` → 保留待复核；
   达到 `high_value` → 进入高价值通道
3. **action（choice）**：明确执行要求选项A概率达到 `action.min_confidence`（默认0.65），且相关话题概率高于其他话题 → 标记高价值待办；选项B为事实、知识解释与理解确认

缺少明确跑题证据时，参与判断的问题置信度低于 `low_confidence_bar` 会保留原句待复核。完整ASR原文始终保存。相关性、内容价值、明确待办与存疑分别输出；程序阈值与模型概率分开记录。

场景与用户规则在分析入队时固定版本。原句修订保留原文与revision，按字符范围更新现有分析；重判保留seq并递增analysis_revision。同一文字与场景版本只分析一次，同来源的重复待处理任务合并。实际token计数写入每条判断，问题、选项或正文超限直接报错，不截断。场景快照存入会议context.json。

## 温度校准

Laya 导出图自带 `rl_agent_config.json`：`temperature` 按问题类型三档、
`temperature_by_options` 按 (类型, 选项数) 分桶。推理时 logits 先除以温度再做
softmax。温度值被钳制在 [0.5, 5.0]：低于 1 的原始温度是锐化因子，会把 0.24
的顶部概率发布成 0.99，使置信度门控失真；被钳制过的分桶以 RuntimeWarning 提示，
相关置信度按未校准对待。中文场景的真实温度需要按方案文档的阶段二用标注数据重拟合。

## 运行时抽象

`runtime/base.py` 定义 `DecisionSession`（`load` / `predict` / `unload`），
`decision/laya_engine.py`封装该接口。新增运行时的步骤：

1. 在 `runtime/` 下新建包，实现 `DecisionSession`
2. 处理图的固定维度差异（fp16 导出为动态序列，int8 导出定长 1024、marker 槽位 20）
3. 通过 `tests/test_parity.py` 的基准集：answers 逐题一致、概率误差 ≤ 1e-2

当前基准由 ONNX 输出建立，用于固定结果回归；尚无独立 MLX 对照证据。
测试只读取已保存基准，基准缺失或为空时直接失败。

性能优化需测量后评估：MLX 原生路径、三题共享计算的前缀缓存、按平台验证量化导出。
所有优化均以相同输入、概率一致性测试和实际性能记录为依据。

## 平台边界

平台合同与选择入口位于 `platforms/base.py`、`platforms/factory.py`，原生实现放 `platforms/<平台>/`。Mac 捕获、Apple Whisper 和 Qwen3 MLX 调用已归入 `platforms/macos/`；公共 ASR 编排和 ONNX/CPU 路径保留。网页通过公共 bridge 调用私有原生桥，普通浏览器继续使用网页回退。系统声音当前仍只接入 Mac，Windows WASAPI 与手机客户端按开发计划继续推进。迁移和验收范围见 [平台索引](platforms/README.md)。

## 服务与界面

FastAPI 单进程承载三件事：`/ws/audio` 接收浏览器麦克风 PCM（int16/16kHz/单声道）、
`/events` SSE 广播决策与状态事件、REST 控制接口（滑块、话题、文件转写）。
事件协议见 docs/api.md。

事件总线为进程内 `asyncio.Queue` 广播，带 500 条历史回放，新订阅方（如刷新页面）
能拿到之前的决策流。决策推理通过 `asyncio.to_thread` 下放线程池，事件循环只做编排。

未配置在线密钥时本地转写、分析、保存与要点摘录继续可用。分析失败终止相应任务并发布analysis_error，后续输入与等待传播原始错误。等待完成同时监测后台任务。摘要独立执行，错误可见；修订期间完成的旧摘要不发布，会议总结写入前再次核对原稿版本。
