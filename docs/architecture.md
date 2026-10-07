# 架构说明

## 全链路

```mermaid
flowchart LR
    A[音频输入<br/>麦克风 / 文件] --> B[WhisperLiveKit<br/>流式 ASR]
    B -->|累积行的新增后缀| C[语义分片器<br/>句边界 + 连贯性 + 缓冲重组]
    C -->|完整语义单元| D[Laya 决策层<br/>choice + score + noul]
    D --> E[级联过滤<br/>阈值策略 + 滑块]
    E -->|filtered + 理由| F1[UI 转写流 / 桌宠]
    E -->|保留句| G[快缓冲：UI 实时]
    E -->|保留句| H[慢缓冲：攒批]
    H -->|条数 / 时间 / 话题切换| I[LLM 摘要<br/>API 或 Ollama]
    I --> F1
    D --> J[话题追踪<br/>连续确认防抖]
    J -->|切换事件| H
```

## 三原语与级联顺序

一个语义单元只做一次批量推理，三个问题各占一题：

1. **topic（choice）**：候选 = 会话话题表 + "其他闲聊"。闲聊概率高出最优话题
   `off_topic_margin` 且达到置信度门槛 → 过滤（理由：话题偏离）
2. **density（score）**：0-10 级量表取期望值。低于 `keep_min` → 过滤；
   达到 `high_value` → 进入高价值通道
3. **action（noul）**：P(true) 达到 `action.min_confidence` → 升格为高价值并标记行动项

任意原语的置信度低于 `low_confidence_bar` 时整体保守放行，该片段按 normal 处理，
理由栏记录"低置信度放行"。

## 温度校准

Laya 导出图自带 `rl_agent_config.json`：`temperature` 按问题类型三档、
`temperature_by_options` 按 (类型, 选项数) 分桶。推理时 logits 先除以温度再做
softmax。温度值被钳制在 [0.5, 5.0]：低于 1 的原始温度是锐化因子，会把 0.24
的顶部概率发布成 0.99，使置信度门控失真；被钳制过的分桶以 RuntimeWarning 提示，
相关置信度按未校准对待。中文场景的真实温度需要按方案文档的阶段二用标注数据重拟合。

## 运行时抽象

`runtime/base.py` 定义 `DecisionSession`（`load` / `predict` / `unload`），
`core` 层只依赖该接口。新增运行时的步骤：

1. 在 `runtime/` 下新建包，实现 `DecisionSession`
2. 处理图的固定维度差异（fp16 导出为动态序列，int8 导出定长 1024、marker 槽位 20）
3. 通过 `tests/test_parity.py` 的基准集：answers 逐题一致、概率误差 ≤ 1e-2

当前性能瓶颈与优化路径：CPU 推理每题都要把 fp16 权重（617MB）从内存过一遍，
M1 8GB 上约 1s/题。优先级依次为：MLX 原生路径（Apple Silicon，权重驻留统一内存）、
前缀缓存（同 state 三题共享 encoder 计算）、按平台挑选更激进的量化导出。

## 服务与界面

FastAPI 单进程承载三件事：`/ws/audio` 接收浏览器麦克风 PCM（int16/16kHz/单声道）、
`/events` SSE 广播决策与状态事件（桌宠独立窗口复用同一通道）、REST 控制接口
（滑块、话题、文件转写）。事件协议见 docs/api.md。

事件总线为进程内 `asyncio.Queue` 广播，带 500 条历史回放，新订阅方（如刷新页面）
能拿到之前的决策流。决策推理通过 `asyncio.to_thread` 下放线程池，事件循环只做编排。
