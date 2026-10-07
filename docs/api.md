# 接口协议

服务默认监听 `127.0.0.1:8300`。对接方有两条消费通道（内容一致，按需选用）
与一条音频上行通道。

## SSE：`GET /events`

`text/event-stream`，每条消息为 `data: <JSON>\n\n`，15 秒无事件时发 `: keepalive`。
新订阅方会先收到最近 500 条历史事件。事件类型：

### decision（一个语义单元的判定结果）

```json
{
  "type": "decision",
  "seq": 12,
  "text": "周五之前把标注数据整理到五百条。",
  "label": "high_value",
  "topic": "项目进度",
  "density": 8.4,
  "action_item": true,
  "action_probability": 0.71,
  "reasons": ["检出行动项（P=0.71）"],
  "latency_ms": 2970.5,
  "details": {
    "probabilities": {
      "topic": {"技术方案": 0.03, "项目进度": 0.94, "其他闲聊": 0.01},
      "density": [0.01, 0.01, 0.02, 0.04, 0.08, 0.12, 0.18, 0.22, 0.19, 0.09, 0.03],
      "action": {"false": 0.29, "true": 0.71}
    },
    "confidence": {"topic": 0.94, "density": 0.22, "action": 0.71},
    "chat_prob": 0.01
  }
}
```

`label` 取值：`high_value` / `normal` / `filtered`。`density` 的概率数组与
0-10 量表下标对应。

### 其余事件

| type | 字段 | 说明 |
|---|---|---|
| partial | text | ASR 未稳定的中间文本 |
| pet_state | state | idle / listening / filtering / detected / noise |
| summary | summary, covered, stats | 摘要文本、覆盖的 seq 列表、会话统计 |
| summary_error | error | 摘要层失败原因（主链路不受影响） |
| topic_switch | from, to | 话题确认切换 |
| topics | topics | 当前话题表（增补后广播） |
| strength | strength, effective | 滑块变更后的生效阈值 |
| file_done | path | 文件转写结束 |

## WebSocket：`GET /ws/events`

连接后服务端持续下发与 SSE 相同的 JSON 事件（文本帧）。适合需要双向通道的
对接方；只读消费建议直接用 SSE。

## 音频上行：`WebSocket /ws/audio`

浏览器 `getUserMedia` 采集后下行 PCM 二进制帧：int16 小端、16kHz、单声道。
发送文本帧 `"finish"` 结束一路会话，服务端会冲刷尾部缓冲并清理。

## REST

| 方法与路径 | 请求体 | 返回 |
|---|---|---|
| GET /api/state | — | topics、current_topic、strength、effective、stats、summary_ready |
| POST /api/strength | {"strength": 0-100} | 生效后的强度 |
| POST /api/topics | {"name": "...", "description": "..."} | 话题表 |
| POST /api/file | {"path": "音频路径", "realtime": false} | 启动文件转写（相对路径按仓库根解析） |

## Python 内嵌

不想走服务时可以直接复用核心对象：

```python
from stream_filter.config import load_config, load_thresholds
from stream_filter.decision.laya_engine import LayaEngine
from stream_filter.decision.cascade_router import CascadeRouter
from stream_filter.filter.threshold_policy import ThresholdPolicy

engine = LayaEngine.from_config(load_config())
engine.load()
policy = ThresholdPolicy(load_thresholds())
router = CascadeRouter(engine, load_thresholds())
decision = router.decide("周五之前把报告发给我。", {"项目进度": "任务与节点"}, policy.effective())
```

完整链路（含 ASR、缓冲、摘要）见 `stream_filter.pipeline.FilterPipeline`，
`stream_filter.cli` 是最小用法示例。
