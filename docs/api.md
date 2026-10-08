# 接口协议

服务默认监听 `0.0.0.0:8300`，电脑打开 `http://127.0.0.1:8300`。对接方有两条消费通道（内容一致，按需选用）
与一条音频上行通道。

## 配对与访问控制

本机环回连接可管理服务；局域网设备必须先配对。启动入口关闭代理请求头信任，
身份根据实际连接地址判断。未配对设备访问业务接口返回 401，访问首页转到 `/pair`。
配对管理、文件读取和接口文档仅允许本机访问，远程设备返回 403。
主机名必须在允许列表内，Origin 必须与当前服务地址一致；写入接口要求 JSON。

| 方法与路径 | 请求体 | 返回与权限 |
|---|---|---|
| GET /api/pairing/status | — | local、paired；公开 |
| GET /api/pairing/addresses | — | 本机真实网络接口的局域网 URL；仅本机 |
| POST /api/pairing/token | {"base_url":"http://电脑局域网IP:8300"} | token、url、expires_in、qr_svg；仅本机，地址及端口必须属于当前服务 |
| POST /api/pairing/redeem | {"token":"一次性令牌"} | paired；设置 HttpOnly、SameSite=strict 会话 cookie |
| POST /api/pairing/logout | {} | 撤销当前设备凭据 |
| POST /api/pairing/revoke | {} | 撤销全部邀请及设备凭据；仅本机 |

邀请默认有效 300 秒，生成新邀请会替换旧邀请，成功兑换后不可再次使用。
二维码链接采用 `/pair#token=...`，令牌保留在 URL fragment，配对页面读取后清除地址中的令牌。
设备会话默认有效 43200 秒；服务只保存凭据摘要，当前配对记录保存在内存，重启后需重新配对。
HTTP 局域网连接没有传输加密；使用 HTTPS 时 cookie 同时标记 Secure。
设备凭据失效后，SSE 发送 `pairing_required` 并结束连接，界面转到配对页面；
WebSocket 在下一次消息处理时以 1008 关闭。SSE 空闲连接最多 15 秒后检查凭据。

## SSE：`GET /events`

`text/event-stream`，每条消息为 `id: <event_id>\ndata: <JSON>\n\n`，
15 秒无事件时发 `: keepalive`。普通事件的 JSON 增加 `event_id` 字段，
取值为服务实例标识与递增序号组成的字符串，与判定句子的 `seq` 分开。

新订阅方会先收到最近 500 条历史事件；浏览器 EventSource 自动重连时携带
`Last-Event-ID`，服务仅补发该事件之后的内容，然后继续发送实时事件。
续传仅覆盖当前进程保留的历史，刷新页面会建立新订阅，服务重启后历史清空。

如果游标无法在历史中找到（过期、服务重启或无效值），先发送
`{"type":"stream_gap","reason":"cursor_unavailable","retained":500}`，
再回放可用历史。`retained` 是实际可回放条数，可能为零。
设备消费速度过慢、待发送队列满时，清空其待发送队列，发送
`reason: "slow_consumer"` 的同类提示，随后重新回放最近历史。
该提示使用空 SSE `id:` 清除旧游标，客户端应清空旧转写与摘要视图再接收回放，
并持续提示用户部分历史无法补回。它不代表遗漏内容已经恢复。

协议依据：[WHATWG Server-sent events](https://html.spec.whatwg.org/multipage/server-sent-events.html)。
事件类型：

### decision（一个语义单元的判定结果）

```json
{
  "type": "decision",
  "session_id": "current-session",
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

### summary（结构化纪要与原句来源）

```json
{
  "type": "summary",
  "session_id": "current-session",
  "summary_id": "unique-summary-id",
  "summary": "【要点】\n- 标注目标为五百条。\n【行动项】\n- 提交五百条标注。（负责人：未说明；期限：周五之前）",
  "covered": [12],
  "items": [{"content": "标注目标为五百条。", "source_seqs": [12]}],
  "actions": [
    {"content": "提交五百条标注。", "source_seqs": [12], "owner": null, "deadline": "周五之前"}
  ],
  "stats": {"segments": 12, "filtered": 3, "high_value": 2, "action_items": 1, "char_reduction": 0.25}
}
```

`summary` 保留文本兼容性；每条 `items`、`actions` 的 `content` 非空，`source_seqs`
必须为本次实际模型输入中的正整数编号，不允许空列表或重复编号。
行动项的 `owner`、`deadline` 必须存在；原文未说明时为 null，相对期限保留原文。
客户端将 null 显示为“未说明”，使用 session_id 和 seq 查询原句。

`covered` 列出实际发送给模型的全部片段，与每条引用的 source_seqs 分开。
`filter.history_tokens` 当前按字符预算计算，包含实际输入 JSON 的编号、正文、话题、
标记及转义字符，按最近完整片段选择；最新单句超预算时直接失败，不截断原句。
未知字段、不完整 JSON、无效来源、空纪要和超出 `llm.summary_max_chars` 的纪要
均报错，不截断返回 JSON，不自动重试或替代内容。

API 提供方必须支持严格 JSON schema `response_format`；本机 Ollama 使用 `format`
传递同一 schema。不支持协议的服务直接返回错误。
协议依据：[OpenAI Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs)、
[Ollama Structured Outputs](https://docs.ollama.com/capabilities/structured-outputs)。
结构与编号校验不证明语义忠实度；真实 API/Ollama 输出仍需按 T003 验收。

当前会话和纪要仅保存在运行进程中，重启后原句与来源查询不可恢复；持久化由 T005 完成。

### 其余事件

| type | 字段 | 说明 |
|---|---|---|
| partial | text | ASR 未稳定的中间文本 |
| summary | session_id, summary_id, summary, covered, items, actions, stats | 结构化纪要、实际输入及逐条来源 |
| topic_switch | from, to | 话题确认切换 |
| topics | topics | 当前话题表（增补后广播） |
| strength | strength, effective | 滑块变更后的生效阈值 |
| file_done | path | 文件转写结束 |
| stream_gap | reason, retained | 无法连续续传，清空旧视图后加载最近历史 |
| pairing_required | — | 设备凭据失效，重新进入配对页面 |

## WebSocket：`GET /ws/events`

连接后服务端持续下发与 SSE 相同的 JSON 事件（文本帧）。重连可使用
`/ws/events?last_event_id=<上次收到的 event_id>`，服务执行相同续传与缺失提示。
适合需要双向通道的对接方；只读消费建议直接用 SSE。

## 音频上行：`WebSocket /ws/audio`

浏览器 `getUserMedia` 采集后下行 PCM 二进制帧：int16 小端、16kHz、单声道。
发送文本帧 `"finish"` 结束一路会话，服务端会冲刷尾部缓冲并清理。

## REST

| 方法与路径 | 请求体 | 返回 |
|---|---|---|
| GET /api/state | — | session_id、topics、current_topic、strength、effective、stats、summary_ready |
| GET /api/sessions/{session_id}/segments?seq=12&seq=13 | — | session_id、segments；每条含 seq、text、created_at |
| POST /api/strength | {"strength": 0-100} | 生效后的强度 |
| POST /api/topics | {"name": "...", "description": "..."} | 话题表 |
| POST /api/file | {"path": "音频路径", "realtime": false} | 启动文件转写（相对路径按仓库根解析） |

来源查询仅支持当前运行会话，必须提供 1–100 个正整数 `seq`，按查询顺序返回原句。
非法或缺失编号参数返回 422；任一编号不存在或会话不匹配返回 404，整个请求失败。
未配对设备返回 401；来源查询不绕过配对权限。历史分页由 T005 扩展。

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
