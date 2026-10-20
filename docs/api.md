# 接口协议

## 手机当前会议操作

手机接口沿用主机、Origin和JSON校验。手机不得新建采集或选择音源；`/ws/audio`、`/api/audio/pause`、`/api/audio/scope`、`/api/subtitle/import`、`/api/settings`、`/api/settings/key`、`/api/models`、`/api/asr/engine`、`/api/context`、`/api/strength`仅允许电脑本机访问。手机调节当前会议须使用下表专用接口，并提交当前会议与服务标识。

| 接口 | 合同 |
|---|---|
| GET /api/mobile/settings | 只读，返回session_id、当前活动meeting_id、run_id、strength、profile、focus、terminology、response及capabilities；无活动会议不提供操作能力 |
| POST /api/mobile/control | `{session_id,meeting_id,run_id,action}`；action仅pause/resume/stop，额外字段拒绝。只操作当前live，resume沿用服务保存的原来源；成功返回最新设置/能力，不表示最终保存完成 |
| POST /api/mobile/settings | `{session_id,meeting_id,group,value}`；group为strength/context/profile/response；每次只应用一组，返回实际值。strength为0–100整数；context仅focus/terminology；profile仅profile；response仅preset/max_wait_s/rolling_summary_s，范围沿用既有合同 |
| PUT /api/mobile/transcript/{source_id} | `{session_id,meeting_id,text,expected_revision}`；仅当前活动会议在本进程中的稳定原句。原始text保留，修订写revised；返回修订版本与排队状态，判断随后由decision发布 |

capabilities包含read、local_reading_preferences、control、pause、resume、stop、settings、restricted_settings、revise、reason。它们描述当前状态，提交时仍重新校验；不能只凭paused标志判断尾句/保存已完成。受限参数需已暂停、采集任务和音频锁/分析均空闲。校对仍遵守访问锁、session与revision；服务重启后历史记录不视为可恢复采集。

手机控制、设置或校对遇到错误使用既有HTTP/detail：未配对401，访问拒绝403，会议/采集段/状态/原句版本变化409，参数422。网络恢复不重发写操作。`mobile_settings_changed`为轻量通知，客户端重读设置与快照，桌面保留未提交草稿；已有strength/context_version等事件保留。完成状态以快照、meeting_saved和实际归档为准。

原文版本检查、译文、人工总结和结构图编辑的字段、冲突及导出规则见[内容编辑接口](content-editing-api.md)。

## 实时响应与服务选择

`GET /api/audio/response-policy`读取实际响应参数。`POST`接收`{"preset":"balanced","max_wait_s":12,"rolling_summary_s":120}`。preset为fast/balanced/careful/custom；custom要求max_wait_s为2至45秒。rolling_summary_s为0或30至600秒，省略时默认120。返回包含max_wait_s、minimum_s、preview_s、preview_interval_s、review_wait_s和rolling_summary_s。录制或分析仍在进行时拒绝切换，非法参数返回422。语段等待不包括模型和网络执行耗时。

`GET /api/online-services`返回所选识别、分类、地区、工作空间、模型、服务地址和超时，以及configured中的三个布尔值。任何读取响应均不返回密钥。

`POST /api/online-services`接受下列字段；未知字段返回422。录音、文件处理、分类或复识别仍在执行时返回409。选择本地方式无需密钥；选择在线方式缺少对应独立凭据时返回422。设置保存后下一次录制使用。

| 字段 | 类型与取值 |
|---|---|
| asr_provider | local / fun-asr / groq / hybrid，默认local；hybrid保留本地主识别 |
| asr_hybrid_provider | fun-asr / groq，默认fun-asr，仅在识别hybrid模式生效 |
| asr_hybrid_mode | verify / share，默认verify；抽样修订或逐句对照 |
| decision_provider | laya / hybrid，默认laya；jev兼容已存配置 |
| fun_asr_model | 1至80个英文字母、数字、点、下划线或短横线；默认fun-asr-realtime |
| fun_asr_base_url | 最多300字符；空值按地区与工作空间生成；远程必须wss，回环允许ws，禁止凭据、查询或片段 |
| region | cn-beijing / ap-southeast-1 |
| workspace_id | 最多80字符，百炼工作空间编号 |
| fun_asr_key / groq_key / jev_key | 各自最多256字符，空字符串保留现有值 |
| groq_model | 最多80字符，官方默认whisper-large-v3-turbo |
| groq_base_url | 最多300字符，空值使用Groq官方；远程地址须HTTPS，不接受地址内凭据、查询或片段 |
| jev_model | jev-latest / jev-1.13.0 / jev-1.14.0，仅兼容已有配置 |
| timeout_s | 5至120秒 |
| jev_timeout_s | 1至60秒 |

`POST /api/online-services/test`接收`{"provider":"fun-asr"}`，provider也可为groq或jev。Fun-ASR检查WebSocket认证连接，Groq检查配置服务的模型入口，Jev发送独立连接检查文本；检查不发送会议内容，不代表实际声音或中文分类验收。Jev检查可能计费。请求失败返回502，不自动更换服务。

混合识别默认关闭。选择asr_provider=hybrid后，每十句及含数字的确认句发送对应音频（可通过asr_hybrid配置抽样规则）；verify模式分歧走原句修订，share模式发送每个确认句并仅记录对照。人工revised优先，原始text保留。系统采集与浏览器PCM输入使用相同复核链路。

事件asr_hybrid_compare包含session_id、source_id、mode、engine、local_text、cloud_text、agree、billed_seconds、latency_ms；保存于recognition.asr_verify。live_audio新增verify_stats（checked/agree/corrected/errors）、verify_billed_seconds及verify_error。复核费用与主识别billed_seconds分开；Fun-ASR计费取服务端usage，Groq时长按发送音频计算。复核失败显示错误，保留本地结果，不自动重试。

分类hybrid先运行Laya，低置信或超过laya_timeout_ms的choice/score题目交给配置的API重判，默认DeepSeek。任务仅读取当前句，课堂noul保持本地。details.engine_notes记录rescued、rescuer_model、laya_latency_ms、rescuer_latency_ms、total_ms及rescuer_error/rescuer_skipped。缺少凭据仍可本地运行；成功兜底的decision.latency_ms包含两段耗时。

GET /api/themes返回[{id,name,description}]，资源位于static/themes/及assets/。GET /api/models条目增加role（engine/auxiliary）与recommended，installed单独表示安装状态；顶层download_directory为新模型实际下载目录。GET /api/device-profile返回platform、machine、chip、memory_gb和recommendations；GET /api/data-roots返回meetings、recordings、models、subtitles目录，其中models在Mac默认入口保持原用户模型容器目录语义，不追加models子目录；Windows显式模型目录与download_directory一致。已安装权重可来自其他搜索目录。

## 过程小结

过程小结按确认音频位置达到周期边界后生成，同一识别批次共享时间范围的原句完整纳入；不使用句数或墙钟暂停时间触发。在线方式读取本窗口全部原稿与必要前文，并结合原稿核查生成草稿；未启用在线总结时保存本地原文摘录。结束时处理尾段。每场会议的rolling-summaries.json保存结构、引用、状态与版本，rolling-summaries.md提供可阅读记录；summary.md单独保存整场总结。

| 方法与路径 | 请求 | 返回 |
|---|---|---|
| GET /api/rolling-summaries | 无 | meeting_id、state、covered_s、confirmed_s、next_s、entries |
| POST /api/meetings/{id}/rolling-summaries/retry | {password:string} | 更新后的会议详情，含rolling_summaries；处理剩余完整窗口，已结束会议补齐尾段 |
| PUT /api/meetings/{id}/rolling-summaries/{entry_id} | {text:string,expected_revision:int,password:string} | 已保存的小结，revision递增，manual=true |

小结包含id、state（processing/complete/error/stale）、start_s、end_s、boundary_s、source_ids、context_sources、revision及sections。在线结果附checks、model和audit；local_excerpt明确表示本地摘录。失败不推进成功覆盖，原稿与失败状态保持。引用原句或前文修订后仅相关小结显示stale。人工编辑保存manual_text及旧版本，自动生成不能覆盖。锁定会议需要密码；版本冲突返回409。生成中重复重试返回409。

事件`rolling_summary_progress`包含meeting_id、state、covered_s、next_s及可用时的confirmed_s；`meeting_rolling_summary`包含id（会议编号）与entry（保存后的小结）。会议详情和Markdown导出包含累计小结。

实时原稿修订与`POST /api/context/reanalyze`保存或接受请求后立即返回`queued`和`reanalyzed:0`；分类结果通过后续decision事件发布。场景或实际前文版本变化时重新取得有效依据，过期在线复核不能覆盖修订后的判断。

## 已确认术语

`PUT /api/meetings/{meeting_id}/terms`接收`{"password":"","terms":[{"original":"原稿错词","canonical":"正确写法","reason":"确认依据","evidence_url":null,"source_ids":[1,2]}]}`。original/canonical长度2–100，reason长度1–800，source_ids非空；evidence_url选填HTTP或HTTPS链接。仅对本会议对应未删除ASR原句生效。没有对应原文、同一错词存在冲突名称或有循环替换时返回409并保持原文件；非法字段返回422；锁定会议必须提供密码。实时进行中的会议使用逐句校对，此接口返回409。

成功返回`{"terms":[...]}`，确认注释保存于`transcript.json`各原句annotations，status为confirmed，含canonical、reason、evidence_url、confirmed_at。GET会议详情新增confirmed_terms及原句term_reading；text保持原始ASR，人工revised优先。确认会使总结、结构图过期；后续生成各批和整场整理共用该词表，结构图新增confirmed_terms及evidence.reading，evidence.quote为原始ASR。原句版本比较包含注释，生成期间修改会拒绝保存过时结果。旧识别快照写入仍保留已确认注释。

实时修订、场景版本、规则管理及耗时字段见[实时修订接口](实时修订接口.md)。桌面启动入口仅监听 `127.0.0.1` 动态端口；下述固定端口用于通用服务，手机不能直接访问当前桌面包的环回监听。

服务默认监听 `0.0.0.0:8300`，电脑打开 `http://127.0.0.1:8300`。对接方有两条消费通道（内容一致，按需选用）
与一条音频上行通道。

## 配对与访问控制

本机环回连接可管理服务；局域网设备必须先配对。启动入口关闭代理请求头信任，
身份根据实际连接地址判断。未配对设备访问业务接口返回 401，访问首页转到 `/pair`。
邀请生成/撤销、录音路径导入和接口文档仅允许本机访问，远程设备返回403；已配对设备可读取已登记媒体与全文。
主机名必须在允许列表内，Origin 必须与当前服务地址一致；写入接口要求 JSON。

| 方法与路径 | 请求体 | 返回与权限 |
|---|---|---|
| GET /api/pairing/status | — | local、paired；公开 |
| GET /api/pairing/addresses | — | 本机真实网络接口的局域网 URL；仅本机 |
| GET /api/pairing/connection | — | 当前监听模式、网卡候选（interface/address/url）、guarded、can_generate；页面刷新按钮消费此响应，旧地址失效不沿用；仅本机 |
| POST /api/pairing/token | {"base_url":"http://电脑局域网IP:8300"} | token、url、expires_in、qr_svg；仅本机，地址及端口必须属于当前服务 |
| POST /api/pairing/redeem | {"token":"一次性令牌"} | paired；设置 HttpOnly、SameSite=strict 会话 cookie |
| POST /api/pairing/logout | {} | 撤销当前设备凭据 |
| POST /api/pairing/revoke | {} | 撤销全部邀请及设备凭据；仅本机 |

邀请默认有效 300 秒，生成新邀请会替换旧邀请，成功兑换后不可再次使用。
二维码链接采用 `/pair#token=...`，令牌保留在 URL fragment，配对页面读取后清除地址中的令牌。

### 自定义场景库

场景保存在用户数据 `Preferences/scenes.json`，仅保存用户填写的名称、用途与更新时间；编辑或删除库记录不影响已归档会议（会议保存应用时的场景快照）。

名称为去除首尾空白后的1–40字符字符串，用途为1–600字符字符串；创建与编辑采用相同限制，拒绝null、数字、未知字段及未知mode。mode仅接受learning/meeting。库文件同时保存最近一次成功应用的独立快照，重启恢复该快照；库中记录后续被编辑或删除也不改变快照。保存库记录不会自动应用。

| 方法与路径 | 请求体 | 返回与权限 |
|---|---|---|
| GET /api/scenes | — | `{scenes:[{scene_id,name,description,mode,updated_at}]}`；仅本机 |
| POST /api/scenes | {"name","description","mode"?} | 新建场景记录（scene_id 以 `scene-` 开头）；同名 409、超长或为空 422；仅本机 |
| PATCH /api/scenes/{scene_id} | {"name"?,"description"?,"mode"?} | 更新后返回该记录；404 不存在；仅本机 |
| DELETE /api/scenes/{scene_id} | {} | {"deleted":scene_id}；404 不存在；仅本机 |

`POST /api/profile` 在 `learning`/`meeting` 之外接受 `{"profile":"custom","scene_id":"scene-…"}`：从场景库读取该记录并以其名称与用途生成话题判断输入，`mode` 决定行动项判断口径（默认 meeting）。应用前执行输入预算校验，超限或场景已删除时返回 404/422 且不部分修改当前场景；会议归档保存应用时刻的完整场景快照。

`GET /api/state`与context_version事件的context新增可选`custom_scene_id`和`scene_snapshot`。自定义快照包含scene_id/name/description/mode/updated_at；内置场景快照为null。老客户端可忽略新增字段。`--data-dir`入口把Preferences放在指定数据目录下，未指定时使用用户数据根目录；不读取其他电脑的Preferences。

`GET /api/version`供本机或已配对设备读取`{version:"0.3.1",build:7,api_revision:"0.3.1-scenes-1"}`。Mac和Windows从同一config/release.yaml读取发布标识，不包含目录、凭据或会议内容。
设备会话默认有效 43200 秒；服务只保存凭据摘要，当前配对记录保存在内存，重启后需重新配对。
HTTP 局域网连接没有传输加密；使用 HTTPS 时 cookie 同时标记 Secure。
设备凭据失效后，SSE 发送 `pairing_required` 并结束连接，界面转到配对页面；
WebSocket 在下一次消息处理时以 1008 关闭。SSE 空闲连接最多 15 秒后检查凭据。

## 手机副屏入口

独立页面为`/mobile`（也接受`/mobile/`）。未配对设备跳转`/pair?target=mobile`，原`/`首页仍为桌面工作区。

`POST /api/pairing/token`增加可选`target: "mobile"`，生成`/pair?target=mobile#token=...`；省略时原链接及落地行为不变。配对页只识别固定mobile目标，其他查询值不能指定任意跳转地址。邀请、cookie、撤销和有效期沿用原合同。

`GET /api/mobile/snapshot`仅本机或已配对设备可读，返回`session_id/cursor/meeting/live/sentences/current_preview/latest_minutes/saved/stats/capabilities`。meeting为当前会议；服务重启后没有当前会议时可读取最近可见的保存记录，无记录为null。受锁保护的记录返回`meeting: {id,readable:false}`且不返回原文、预览或小结。快照无保存、推理或生成副作用，不返回数据目录和凭据。

sentences按本场会议过滤，包含source_id、text、revised、revision、start/end、speaker和decisions。判断按source_ids关联，source_revisions说明适用原稿版本。live仅包含录制状态与展示字段，analysis_backlog沿用实际积压信息；seconds为当前采集段时长，duration_s为已保存会议音频时长，不能无条件相加。saved为实际保存的句数、文件更新时间及结束状态；stats只统计本场原文，行动项显示以当前版本判断为准。

手机先建立事件流并暂存事件，再加载快照；cursor对应快照内存复制时点，丢弃已覆盖事件后合并增量。重连、stream_gap或恢复前台重新加载；配对失效停止读取并清除手机视图。手机字号/阅读筛选只在客户端生效，本阶段没有开放新的远程录制和参数写入权限。实现与使用范围见[手机实时副屏](mobile-companion.md)。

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
该提示使用空 SSE `id:` 清除旧游标。全文客户端应查询 `/api/transcript` 恢复当前进程的完整原文，按 `(session_id, source_id)` 去重，决策按 `(session_id, seq)` 关联。摘要仍受事件历史范围限制，持续提示缺失状态。服务重启会清空内存，不宣称可以恢复上次会话。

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
      "action": {"A: 明确分配需要执行的工作、交付事项、负责人或完成期限": 0.71, "B: 仅陈述事实、解释知识、确认理解或交流，没有要求执行具体事项": 0.29}
    },
    "confidence": {"topic": 0.94, "density": 0.22, "action": 0.71},
    "chat_prob": 0.01
  }
}
```

`label` 取值：`high_value` / `normal` / `filtered`。`density` 的概率数组与
0-10 量表下标对应。本地课堂任务使用 `noul`，`action_probability` 读取 true 选项概率；会议任务及Jev使用明确选项的 `choice`，读取任务选项概率。默认确认门槛为0.65，接近门槛的结果标记待复核；概率尚需领域校准。

`details.decision_policy` 为 `scene_constraints_v3`，`scene_input` 保存当前句与必要指代背景。Laya的任务判断独立读取 `task_input.body`，避免前文任务被算入当前句；相关性与价值判断保留前文。Jev一次请求共享当前句及前文，`task_input` 与其实际请求保持相同。`applied_rules` 保存本轮用户规则，`review_required` 表示判断需要复核。话题判断读取当前句、候选话题标准、会议目标及相关性规则；仅选择“课堂学习”没有说明具体关注范围时，不据此过滤为跑题。低密度不能单独过滤；跑题过滤还需满足概率至少0.55、超过最优话题0.15及用户当前置信度门槛。录制中的关注内容更新固定于后续入队任务，历史可主动重判；重判保留seq并递增analysis_revision。details.dimensions保存四维模型结果，program_policy记录程序依据，prompt_usage记录实际token；完整字段见实时修订接口文档。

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

默认DeepSeek使用 `response_format: {"type":"json_object"}`，schema写入提示并由本地Pydantic校验。关闭json_mode时使用严格JSON schema response_format；本机Ollama通过format传递schema。不支持当前配置的服务直接报错。
协议依据：[OpenAI Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs)、
[Ollama Structured Outputs](https://docs.ollama.com/capabilities/structured-outputs)。
结构与编号校验不证明语义忠实度；真实 API/Ollama 输出仍需按 T003 验收。

来源查询只支持当前运行会话；原稿、分析与总结同时持久化到会议文件夹，重启后通过会议接口读取。

### 其余事件

| type | 字段 | 说明 |
|---|---|---|
| partial | text | ASR 未稳定的中间文本 |
| summary | session_id, summary_id, summary, covered, items, actions, stats | 结构化纪要、实际输入及逐条来源 |
| topic_switch | from, to | 话题确认切换 |
| topics | topics | 当前话题表（增补后广播） |
| strength | strength, effective | 滑块变更后的生效阈值 |
| file_done | name, stats | 文件转写结束，name 是文件名 |
| stream_gap | reason, retained | 无法连续续传，全文重新查询完整原文，事件按编号去重 |
| pairing_required | — | 设备凭据失效，重新进入配对页面 |

## WebSocket：`GET /ws/events`

连接后服务端持续下发与 SSE 相同的 JSON 事件（文本帧）。重连可使用
`/ws/events?last_event_id=<上次收到的 event_id>`，服务执行相同续传与缺失提示。
适合需要双向通道的对接方；只读消费建议直接用 SSE。

## 音频上行：`WebSocket /ws/audio`

浏览器 `getUserMedia` 采集后向服务端发送 PCM 二进制帧：int16 小端、16kHz、单声道。
发送文本帧 `"finish"` 结束一路会话，服务端会冲刷尾部缓冲并清理。

## REST

| 方法与路径 | 请求体 | 返回 |
|---|---|---|
| GET /api/state | — | session_id、topics、current_topic、strength、effective、stats、summary_ready、profile、context_version、rules、context_history、analysis_backlog |
| GET /api/sessions/{session_id}/segments?seq=12&seq=13 | — | session_id、segments；每条含 seq、text、created_at |
| POST /api/strength | {"strength": 0-100} | 生效后的强度 |
| POST /api/topics | {"name": "...", "description": "..."} | 话题表 |
| POST /api/file | {"path": "音频路径"} | started、path；相对路径按仓库根解析，一次一个输入 |

## 全文、媒体与场景

客户端文件：桌面 `server/static/app.js`、`fulltext-view.js`；手机资源位于 `server/static/mobile/`，通过独立`/mobile`入口使用。成功响应直接返回业务JSON，没有统一的code/data包装；HTTP错误使用detail。JSON写入请求必须声明Content-Type: application/json。手机操作遵循限定会议的mobile接口权限；本机管理、原始采集与场景库管理保持本机限制。

### 原文事件 transcript

原文在对应 Laya 结果之前发布。稳定 ASR 原文编号与决策编号分别递增，不能假定一一相等。

| 字段 | 类型 | 规则 |
|---|---|---|
| type | string | transcript |
| session_id | string | 当前会话 |
| source_id | int | 当前会话 ASR 原文编号，从 1 递增 |
| text | string | ASR 原文，包含过滤内容 |
| start / end | number 或 null | 媒体时间，单位秒；直播可能无时间值 |
| media_id | string 或 null | 导入文件的媒体编号；无文件时为 null |
| decisions | array | 发布时为空，查询快照时包含已完成的 decision 对象 |

decision 新增 `source_ids: array[int]`、`start: number|null`、`end: number|null`。source_ids 指向同会话原文；start/end 覆盖关联原文的首尾时间。decision 对象还包含 type、session_id、seq、text、label、topic、density、action_item、action_probability、reasons、latency_ms、details，定义与 decision 一节一致。摘要 source_seqs 引用 decision.seq，回听需经 source_ids 找到原文与媒体。

### GET /api/transcript

没有请求参数。返回当前进程全部原文，无最近 300 段限制或分页。

| 响应字段 | 类型 | 说明 |
|---|---|---|
| session_id | string | 当前会话 |
| sentences | array[object] | 完整原文记录 |
| sentences[].type / session_id / source_id / text | string / string / int / string | transcript 类型、会话、原文编号和正文 |
| sentences[].start / end / media_id | number或null / number或null / string或null | 媒体时间和编号 |
| sentences[].decisions | array[object] | 对应的实际 decision 对象；等待分析时为空 |
| raw_stream | array[object] | 未确认中间输出日志，不能拼接当成原稿；连续全文按sentences[].text原顺序连接 |
| raw_stream[].at / text | number或null / string | 中间输出的时间与内容，后续可能被修正 |
| media_id | string 或 null | 最近导入媒体编号 |
| name | string 或 null | 最近导入文件名 |

### GET /api/audio/media

| 请求位置 | 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| Query | media_id | string | 否 | 当前进程登记的媒体编号；不填使用最近媒体 |
| Header | Range | string | 否 | 文件字节范围，如 bytes=0-255 |

返回媒体文件内容，完整请求 200，有效范围请求 206，无效范围 416。没有登记的媒体返回 404；接口不接受任意文件路径。

### GET /api/export

没有请求参数。返回 `text/markdown`，包含保留内容与全部原文、原文编号和音频时间；没有摘要模型结果时不生成替代纪要。导出在当前进程内读取，不提供跨重启历史。

### POST /api/audio/stop

请求 JSON `{}`，没有必填业务字段，原生输入原有响应保持兼容。也可传入可选 `meeting_id/capture_id`，任一指定标识与当前输入不一致时返回409，防止旧页面结束新会议。仅本机调用，手机不能直接调用。

浏览器 `/ws/audio` 也可由此入口结束；首次返回 `{stopped:false,state:"stopping",input:{...}}` 表示已请求停止收音，尾句处理与保存继续进行。所有电脑页面通过 `input_status` 事件或快照查看进度，直到归档，不将该响应视为保存成功。原页面释放麦克风与连接；原有 `finish` 和断线收尾仍有效。保存失败保留会议、PCM和重试入口，同一接口可重试保存。浏览器输入本轮不支持暂停续录。

`GET /api/mobile/snapshot` 新增可选 `input`（空闲为null）：`kind` 为 `browser_microphone/live/file`，以及 `meeting_id/capture_id/name/state/seconds/can_pause/can_stop`；浏览器状态为starting/listening/stopping/processing/saving/completed/error，错误可带error。浏览器状态变化广播 `input_status`，同一capture_id下revision递增，用于避免迟到快照回退状态；不覆盖 `/api/audio/live` 的原生设备字段或语义。`seconds` 是本段采集时长。原有快照字段、锁保护和手机操作权限保持；新增状态不是手机控制授权。

### POST /api/profile

| 请求字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| profile | string | 是 | learning / meeting |

learning 使用课程话题与学习任务问题；meeting 使用会议话题与行动项问题。响应为 `/api/state` 同样的 session_id、topics、current_topic、strength、effective、stats、summary_ready。操作广播 topics 和 topic_switch；有音频正在处理时返回 409，场景值无效返回 422。此接口不支持任意术语或自由填写倾向。

## 模型管理、识别引擎与词义校对

`POST /api/transcript/{source_id}/audio-recheck`请求JSON空对象，使用当前原句的真实音频来源与时间偏移；`POST /api/meetings/{meeting_id}/audio-recheck`请求`{source_id,password}`，受会议与主题锁保护。同一服务一次运行一个复识别任务，已有任务返回409。结果包含id、source_id、source_revision、original、current、start/end、target_start/target_end、sample_rate/samples、audio_sha256、context、candidates、total_ms、status、note。候选含text、sentences、recognition及elapsed_ms；不确定提示回显不提供采纳操作。start/end指实际送入模型的声音范围，不能作为逐词对时。相同结果不等于识别正确。

实际声音范围包含目标句，优先补足前文并保留后续声音，总长最多45秒。结果增加`reused`：相同声音SHA256、完整识别背景与模型配置的近期比较复用本地结果，`total_ms`为本次读取耗时，候选的`elapsed_ms`保留原识别耗时。安装平台对应的增强录音对照模型且`quality.enhanced_audio_recheck=true`时，候选额外包含`name=增强模型对照`及`model_id`。实时默认模型不随该功能切换。

在线校对开启且`quality.audio_candidate_review=true`时，结果增加`candidate_review`，字段为`source_id/decision/candidate_index/sentence_index/text/reason/evidence_source_ids/model/api_latency_ms/created_at/audio_sha256/context_revisions/note`。`decision=candidate`的两个索引为零起始，`text`由服务端从实际候选的`sentences`提取；`decision=listen`时索引和text为null。接口只接收文字及语境，不接收录音；没有生成新原话或自动采纳。每组比较计入quality.calls一次，达到max_calls或响应无效返回502和JSON detail；原稿及原录音保持。关闭在线功能不影响本地比较。恢复已有有效报告不重复调用接口。

实时原稿PUT增加可选audio_recheck_id，历史原稿修订项同样支持；提供时校验所属原句、版本和实际候选句子，错误或旧版本拒绝。采纳关联保存在原句audio_recheck_adoptions，完整复识别记录保存为会议audio-rechecks.json，GET会议响应增加audio_rechecks。

实时原稿PUT还支持term_original和term_canonical；两个字段同时填写且分别对应ASR原词和采纳文本时，作为用户确认的本场词义保存。学习词表进入effective recognition_context，GET /api/asr/engine增加learned_terms；下一场会议清理。新原句保存audio_ref（id、offset、kind），归档meeting.json的audio_sources映射到实际音频name。旧多音频记录缺少来源映射时拒绝猜测对应关系。

`GET /api/audio-recheck/queue`返回`{enabled,error,recovering,skipped_locked,recovery_errors,jobs}`；`POST /api/audio-recheck/queue`请求`{"enabled":false}`暂停后续自动任务，当前任务仍完成。设置保存在会议根目录`.recheck-settings.json`，跨重启保留；没有保存过时采用`quality.auto_audio_recheck: true`。SSE事件`audio_recheck_queue`携带同样状态，`audio_recheck`携带实时原句比较结果。

`POST /api/audio-recheck/queue/recover`请求JSON空对象，重新扫描未上锁会议中的未完成复查，返回队列状态；已有恢复扫描时409。启动后自动扫描，recovering表示正在扫描，skipped_locked为跳过的上锁目录数，recovery_errors包含无法读取的会议标识及原因；单个会议的JSON/文件错误公开报告并停止恢复该会议，其他会议继续。

自动任务仅从当前版本的语段校对annotations中选取inferred/unsure、原词仍存在且录音范围有效的句子。按session_id、meeting_id、context_version和audio_ref/起止范围去重；各句结果拥有独立id、source_revision，共享comparison_id。任务包含source_ids/source_revisions、annotations、state/message、results；状态为queued/waiting/running/completed/stale/error/cancelled。音频输入繁忙时等待，空闲后每15秒最多开始一段；当前录制期间不运行自动复识别，开始新输入会等待已经执行的比较。最多40段等待任务，超出时明确显示error，可手动复查。失败不自动重试，原稿不自动改写。

任务状态与依据保存为会议`audio-recheck-queue.json`，GET会议增加audio_recheck_queue；结果仍在audio-rechecks.json。任务额外保存context_snapshot与archive_fingerprint，后者包括原会议背景、已确认术语及目标原句的文字、修订、删除标记和录音关联。重启恢复queued/waiting/running/cancelled任务，已修改的会议内容使旧任务stale；缺少快照的旧任务error，不猜测背景。已保存且指纹/修订匹配的比较结果直接复用，全部完成时不重复推理。历史及恢复结果携带meeting_id/group_source_ids/archive_fingerprint，保存前再次检查；group_source_ids属于同一声音范围，各原句保持独立采纳编号。

恢复任务restored为true，meeting_name用于显示，点击原句应打开meeting_id对应历史详情，不能把旧source_id当作新会话编号。上锁目录跳过，解锁后可重新扫描；保存期间锁定则显示error/storage_error，禁止绕过访问锁。未归档PCM通过原audio_ref的有效UUID与录音日志目录读取，缺少对应日志或文件录音尚未归档时明确报错。恢复范围为复查任务，音频采集与文件转写不会因恢复队列自动重启。

以下接口要求本机或已配对设备；写入请求必须声明application/json。

| 接口 | 请求 | 成功响应 |
|---|---|---|
| GET /api/models | 无 | models: [{id, name, kind, installed, target}]、progress: {model, state, percent, downloaded_bytes, total_bytes, error} |
| POST /api/models | JSON {"model": "sensevoice"} | 202，{model, state: started}；下载进度查 GET /api/models 的 progress |
| GET /api/asr/engine | 无 | {engine: qwen3/sensevoice/whisper, recognition_context: {focus, terms, version}} |
| POST /api/asr/engine | JSON {"engine": "sensevoice"} | {engine}；切换在下次监听或导入时生效 |
| GET /api/quality | 无 | {enabled, available, calls, error, state, annotations, context_suggestion, assessments, sentence_checks}；state为idle/reviewing/error；annotations仅含当前会议/原句修订/背景版本有效的结果 |
| POST /api/quality | JSON {"enabled": true} | {enabled} |
| POST /api/quality/review | JSON {"source_ids": [1, 2]}，可省略source_ids | {reviewed, applied}；省略时选择最近20句；手动请求允许重新检查同一修订/场景，仅处理当前会议。未启用返回409，编号非正整数或超过200项返回422，锁定会议返回409 |
| POST /api/context/suggest | JSON {} | 202，{focus, terminology, topics}；同时广播 context_suggestion 事件 |
| GET /api/settings | 无 | {provider, model, key_configured, key_hint, summary_ready, summary_error}；密钥永不回显完整值 |
| POST /api/settings/key | JSON {"api_key": "sk-…"} | {summary_ready, quality_available}；写入 ~/.stream-filter.env 并热启用，无需重启 |

model 支持的编号以 GET /api/models 为准。sensevoice 从公网 GitHub 发布包下载（约 229MB，校验 host 拒绝私网与环回地址），laya 两个变体从 Hugging Face 拉取。未配置时保留原用户模型目录布局；Windows 开发入口默认下载到仓库 `models/`，可通过 `--models-dir` 或启动配置 `models_directory` 指定模型目录，目录下直接使用 `asr/`、`fp16/` 等子目录。网页显示实际下载位置，暂不提供目录选择接口。Windows入口下载前检查目录可写性，失败保留具体目录与原因，不更改权限或自动切换位置。同一时间只允许一个下载任务，进行中再次请求返回 409；模型已安装返回 409。

Windows入口通过`platforms/windows/models.py`显式注入目录写入预检查和代理兼容：内置固定 HTTPS 模型链接的下载兼容 `198.18.0.0/16` fake-IP 解析，使用完整链接匹配并保留 TLS 校验；其他私网、环回和链路本地地址仍拒绝。Mac默认入口保持原有严格下载校验且不运行本项预检查；例外不适用于用户输入的服务或字幕地址。

engine 切换在音频处理中返回 409；切 sensevoice 时模型未安装返回 409 并提示先下载。切换会重建识别器，不影响已保留的转写。

quality 按完整语段结合最近6条前文、关注目标、术语和规则执行分类复核与词义校对。凭据从 `~/.stream-filter.env` 或环境变量 DEEPSEEK_API_KEY 读取，指定模型为deepseek-flash。默认新内容满180字或最早一句等待45秒后调用，每批最多20句、约3200字，保持单句完整。没有凭据时本地功能可用。suggest生成场景建议，用户确认后通过POST /api/context应用。

复核返回annotations、context_suggestion、assessments及sentence_checks。sentence_checks每句恰好一项，包含source_id、verdict（clear/suspect/incomplete）、reason；clear仅表示没有发现明显文本异常。annotations包含source_id、original、candidates、reason、status（inferred/unsure）、issue_type（term/syntax/fragment/contradiction）、evidence_source_ids、source_revision、context_version；suspect必须对应异常片段，clear不能同时含异常注释。候选没有其他引用原句的逐字支持或人工词义确认时标记unsure；没有候选也保留异常，不自动覆盖原文。

assessment字段为source_ids、topic、relevance（related/unrelated/uncertain）、kind（knowledge/decision/action/question/chitchat/other）、value（0–10）、action_item、reason、evidence（source_id、quote）。软件按实际原句构造quote，分类与逐句质量检查均须完整覆盖本批编号且不重复。自动批次最多20句/3200字，其中最多三句回访已有存疑内容；只有新增后文时再次回访。结束检查以已读后文编号防止无限请求。请求失败不无限自动重试，手动请求可以重试。

符合当前文本修订与场景版本的复核更新已有decision，details.semantic_review保留复核依据，details.laya_result保留原始Laya结果；原始Laya概率不作为API概率展示。过期报告不会覆盖新版本。未设置明确关注范围时，unrelated不能直接过滤；uncertain保留并标记复核。每个原句附semantic_reviews，完整批次存reviews.json。max_calls为配置中的运行期间调用上限；错误通过quality_error显示。复核、总结、绘图分别调用服务。

SSE新增quality_progress（state=reviewing、source_ids、calls）、quality（enabled、state、calls、applied、annotations、context_suggestion、assessments）、quality_error（error）、quality_switch（enabled）；复核更新沿用decision事件，并发布summary_invalidated。会议归档依次发布meeting_saved、meeting_summary_progress（state=reviewing/summarizing）、meeting_summary、meeting_structure_progress和meeting_structure；各项错误单独显示，已保存原稿仍可读取。

## 内嵌教程与会议结构图

| 方法与路径 | 请求 | 响应 |
|---|---|---|
| GET /api/help/{document} | document为guide/components/changes | 200 text/markdown完整文档，只读取软件内白名单；未知名称404 |
| GET /api/structure | 无 | {enabled, available, generating}；当前运行有会议时增加meeting_id、structure、stale；锁定会议要求通过会议详情访问 |
| POST /api/structure/settings | {"enabled":true} | {enabled}，结束后自动绘图开关，当前运行期间有效 |
| POST /api/structure | {"meeting_id":"会议编号","password":""}，两个字段可省略 | 完整结构图；省略编号使用当前会议，过程中先保存已确认原稿。无会议409、同会议生成中409、无密钥409、结果校验或版本过期拒绝；该请求等待生成完成 |

structure字段：title、model、created_at、source_fingerprint、summary_review_fingerprint、parts、covered_source_ids、sections、audit。section为{part,title,points}；point为{title,detail,kind,evidence,audit_point_ids}，kind为knowledge/decision/action/question/context，evidence为{source_id,quote,reading}。全部有效原句按连续字符数分批，默认每批24000字，保留超长单句；整场复核预算默认180000字，超出时明确失败。covered_source_ids表示实际送入分析的原句，引用表示要点依据，不表示全部原句均成为图形要点。

结构图存于会议structure.json，会议GET响应增加structure；meeting.json增加structure_stale。生成期间原稿、判断或有效总结复核变化则拒绝写入旧结果。原稿修订、重新判断、总结更新后标记图需要更新。SSE：meeting_structure_progress为{id,state,phase,completed,total}，state保留generating，phase为analyzing/reviewing/organizing，completed为已完成步骤数，total包含整场原稿复核和已确认要点整理。meeting_structure为{id,structure}；meeting_structure_error为{id,error}；后台结束流程错误为meeting_completion_error（id、error）。前端支持主题概览、展开、搜索和完整SVG导出。

草稿先按完整原稿复核，audit为{method:"whole_meeting_context",model,records,note}。record包含point_id、status（supported/corrected/removed/uncertain）、title、detail、kind、reason、draft、evidence；补充要点的draft为null、point_id以addition-开头。可靠解释与不清引文分开记录，只有supported/corrected进入确认结构图。每个草稿恰好复核一次，每个确认要点恰好归组一次，章节与分组标题必须逐字来自该组已复核标题。

structure还包含requests（本次实际请求数）、reused_requests、original_sections、original_points、part_source_ids；整场整理后的point有merged_point_ids、audit_point_ids和parts。section的part表示最早来源批次，parts列出全部来源批次；消费端按title/points展示。单个要点最多引用60条实际原句，整场复核允许引用后续讲评来源，不限于草稿原批次。

会议structure-progress.json保存每个步骤的实际响应、输入指纹和校验状态；模型、关注内容、原稿、系统说明或schema变化会使对应步骤重新请求。相同且已验证的步骤复用，失败响应保留但不复用；最终structure.json仅在所有步骤通过后更新。缓存与会议一同受文件夹锁保护，删除会议时一同删除。

密钥配置：POST /api/settings/key 把密钥写入 `~/.stream-filter.env`（保留文件内其他条目），注入当前进程并立即启用会议总结与词义校对，服务全程无需重启。首次使用未配置密钥时服务照常启动，摘要不可用并在 GET /api/settings 的 summary_error 说明原因。

## 会议记录库

记录落在真实目录（默认 `~/Documents/Stream Filter/Meetings/`）：`<主题>/<会议文件夹>/` 内含meeting.json（元信息）、transcript.txt（原始ASR全文）、transcript.json（原稿、判断、注记及修订）、context.json（场景与规则版本）、summary.md（总结）、audio/（原始音频）、.lock.json（软件内锁定）。暂停续录与分段并入同一会议。上锁后会议详情与编辑要求密码。以下接口要求本机或已配对设备：

| 接口 | 请求 | 成功响应 |
|---|---|---|
| GET /api/meetings | 无 | topics: [{name, meetings: [{id, name, started_at, ended_at, duration_s, locked, has_summary, sentence_count}]}] |
| POST /api/meetings/topics | JSON {"name"} | 201 {name}；重名 409 |
| PATCH /api/meetings/topics/{name} | JSON {"name": "新名称"} | {name}；真实目录与下属会议元信息同时更新；文件夹已锁定、名称重复或音频处理中返回 409 |
| GET /api/meetings/{id}?password= | 无 | {id, meta, sentences, summary, locked}；上锁且密码错误或缺失 404 |
| PUT /api/meetings/{id}/transcript | JSON {"password"?, "sentences": [{source_id, text, deleted?}]} | {updated}；source_id=0 新增人工补充，deleted=true 隐藏删除；原稿保留，修订重新进行 Laya 分析 |
| PUT /api/meetings/{id}/summary | JSON {"password"?, "text"} | {saved} |
| PATCH /api/meetings/{id} | JSON {"name"? , "topic"?, "password"?} | 改名或移动主题（目标主题不存在则新建） |
| DELETE /api/meetings/{id} | JSON {"password"?} | {deleted}；删除会议文件夹全部内容 |
| POST /api/meetings/{id}/lock | JSON {"password"} | {locked: true} |
| POST /api/meetings/{id}/unlock | JSON {"password"} | {locked: false} |
| POST /api/meetings/{id}/summarize | JSON {"password"?} | 202 {saved}；全部未删除原句按字符预算分批总结，包含人工修订；未配置在线服务时可手工编辑总结 |
| POST /api/meetings/{id}/review | JSON {"password"?: string} | 200 {quality: array, review_batches: int}；完整检查未核验且未删除的原句，逐批保存后返回 |
| POST /api/meetings/topics/{name}/lock | JSON {"password"} | 主题锁定后隐藏会议列表，并限制下属会议和音频访问 |
| POST /api/meetings/topics/{name}/unlock | JSON {"password"} | 验证密码后移除主题锁 |
| GET /api/meetings/{id}/audio/{name}?password= | 无 | 历史音频播放，支持 Range；验证主题及会议密码 |

锁定功能限制软件内访问，磁盘文件保持原有格式，可以通过文件管理器直接读取。主题可用于分别管理使用者或会议类别。会议详情返回 path 字段显示实际目录。锁定主题前请先解除其下会议的独立锁，以便统一管理密码。

会议详情的`quality`按原句返回`source_id`、`verdict`、`reason`、`issues`及有效检查的`batch_id`。`verdict`为`unchecked`（未完成当前版本检查）、`clear`（未发现明显文本异常）、`suspect`（存在具体疑点）、`incomplete`（语意缺失）、`manual`（人工修订）。`clear`不表示逐字准确。`issues`包含实际原文片段、候选、原因、状态及证据编号；无依据的候选保持空数组。

整场检查要求已开启在线核验且已配置指定服务，否则409；密码或版本冲突409，在线请求、响应校验或次数上限失败502。请求完成前通过`meeting_quality_progress`发送`id: string`、`completed: int`、`total: int`，数字表示本次缺失检查覆盖进度。部分失败时已成功保存的批次保留，再次请求只处理仍未检查的句子。背景、目标及实际前后文变化会使旧检查失效。原始ASR、人工修订与音频保持，后续分类单独保存并保留原Laya结果。

结束会议、重新总结及生成结构图会补查缺失原句。检查失败时停止后续自动生成，原稿与录音可继续读取。逐句核验状态随来源进入总结与图形复核，存疑或未检查来源不能作为正式结论；本地摘录也将这类原句单独列出。已保存的人工总结不会自动覆盖。

会议 id 即文件夹名，含路径分隔符或 `..` 的 id 直接拒绝。会议保存时写入 summary.md：未启用在线服务时依据 Laya 判断摘录要点与行动项，可人工修改；已启用在线服务时对完整原稿分批生成总结。在线总结失败发布 summary_error 事件，不影响转写与过滤。在线请求使用可配置输出上限，Flash 默认关闭思考模式；原始校对候选保留推断状态，需人工核对。

### 错误与消费顺序

| 状态 | 触发条件 |
|---|---|
| 401 | 非本机且设备未配对或凭据失效 |
| 403 | 远程设备调用本机管理接口 |
| 404 | 媒体未登记或文件不存在 |
| 409 | 音频输入占用、切换固定profile时仍在处理音频，或修订/场景版本冲突；自由引导可在处理中提交 |
| 415 | 写入请求未声明 JSON |
| 416 | 请求无效媒体字节范围 |
| 422 | 场景值无效、规则或场景提示预算超限等明确校验失败 |

部分控制接口当前使用 dict 接收 JSON，字段缺失尚无完整统一校验；不能宣称所有错误输入都会返回 422。

消费顺序：配对或本机连接 → GET /api/state 与 GET /api/transcript → 订阅 /events → transcript 按原文编号累积 → decision 按 source_ids 更新对应原文 → 选句通过 media_id 和 start/end 回听。stream_gap 后重新查询完整原文并去重；服务重启提示内存记录已清空。

### 录制前与录制中引导：POST /api/context

前端由app.js提交，后端由server/app.py处理。JSON请求成功返回200状态对象；错误采用HTTP状态与JSON detail字段，没有业务code包装。请求要求Content-Type: application/json，本机或已配对连接受通用访问规则约束。

| 请求字段 | 类型 | 必填 | 规则 |
|---|---|---|---|
| focus | string | 否 | 默认空字符串，最多1000字符；当前内容与关注要点 |
| terminology | string | 否 | 默认空字符串，最多1000字符；术语及人工纠正提示 |
| topics | array[object] | 否 | 默认空数组，最多4项；focus非空时可提供具体话题 |
| topics[].name | string | 否 | 处理时转字符串、去空白并截取16字符；空名称忽略 |
| topics[].description | string | 否 | 空描述使用名称；进入Laya的话题选项 |

| 响应字段 | 类型 | 说明 |
|---|---|---|
| session_id | string | 当前处理会话标识 |
| topics | object | 动态话题名到描述字符串的映射 |
| current_topic | string | 当前话题 |
| strength | int | 当前过滤强度 |
| effective | object | 当前有效阈值，包含keep_min、high_value、topic_min_confidence、action_min_confidence |
| stats | object | segments、filtered、high_value、action_items为累计整数，char_reduction为比例 |
| summary_ready | bool | 是否启用在线/生成式总结器 |
| note | string | 生效说明；音频未占用时为空字符串 |
| profile / context_version | string / int | learning或meeting；本次更新后的场景版本 |
| rules / context_history / analysis_backlog | array / array / object | 当前规则、场景快照与等待状态，嵌套字段见实时修订接口文档 |

请求字段类型或长度错误422；访问规则错误401/403。音频处理中允许提交，Qwen3每次解码读取最新的focus与terminology，两者合计最多600字，超限422且不修改当前上下文。场景与术语同时进入后续Laya分析和在线校对。SenseVoice没有术语提示能力；Whisper提示在下次录制生效。清空focus恢复默认话题。此接口不重写已有ASR文字，也不表示历史句子已重新分析。识别记录的recognition保存实际使用的focus、terms、version、runtime和timestamp_precision；Qwen3目前时间精度为utterance。

`GET /api/asr/engine`返回当前engine和recognition_context，另有`enhanced_recheck:{model_id,installed,enabled}`说明当前平台录音对照模型。`POST /api/asr/engine`可选择`zipformer`、`qwen3`、`sensevoice`或`whisper`；音频进行中返回409。Qwen3按平台使用MLX或ONNX，模型缺失返回409并提示在软件内下载。

`POST /api/models`另支持`qwen3-mlx-recheck`（Apple芯片MLX 1.7B 8bit）与`qwen3-recheck`（ONNX 1.7B int8），使用固定模型版本，独立于实时识别模型安装。下载直接写入目标模型目录，不额外保留全量权重副本；失败原因由progress.error报告。

历史会议详情增加summary_audit，保存整场语境复核的逐项处理、修改原因和软件从原稿直接复制的证据。summary_stale为true时该复核已经过期。自动总结按原稿版本检查后写入summary.md与summary-audit.json；人工编辑总结移除自动复核文件。相同输入的成功服务结果保存在summary-progress.json中复用，生成错误经summary_error显示。识别提示疑似回显经asr_uncertain发布，保存在raw_stream，不进入确认原稿、Laya与总结。

### 暂停续录：POST /api/audio/pause

本机JSON空对象请求。公共create_app默认wait_for_pause=true：停止采集、排空识别与分析、保存本段音频及原稿后返回202，会议保持进行中。Mac正式入口沿用该行为。Windows入口显式wait_for_pause=false：提出暂停后先返回202，后台继续收尾；paused=true仅表示暂停已请求，不代表保存成功。两种入口均须读取GET /api/audio/live或live_audio事件，仅当state=stopped且ready=true时开放续录。

| 响应字段 | 类型 | 说明 |
|---|---|---|
| paused | bool | 成功固定true |
| meeting | string | 当前会议目录标识 |
| sentences | int | 当前处理进程的累计原句数，包含此前会议 |
| state | string | 当前采集状态；异步应答通常为stopping，成功收尾为stopped |
| ready | bool | 仅本段识别、分析与保存成功后为true；false时不得续录 |
| processing_phase | string/null | 当前处理阶段，枚举及状态字段见下表 |

无进行中的采集或未关联live会议返回409。暂停成功后POST /api/audio/live按原会议续录；各段音频留在同一audio目录，duration_s累计各段采集时长。暂停处理期间调用/api/audio/live或/api/audio/stop返回409，不提前归档。保存失败时保留原始PCM和待存音频引用，state=error、ready=false；排除保存故障后可在本机明确请求/api/audio/stop重新结束保存，手机不能绕过失败状态续录。未授权远端直接调用这些本机管理接口返回403，手机控制仍通过/api/mobile/control并按capabilities判断。

live_audio事件和GET /api/audio/live增加以下可选字段；手机snapshot.input中的原生live输入同步这些字段。既有字段及202响应码保留。

| 状态字段 | 类型 | 含义 |
|---|---|---|
| capture_stopped | bool | 采集已停止，识别或保存可能仍在进行 |
| capture_error | string/null | 真实采集来源错误；ASR或保存错误不会标成采集缺音 |
| processed_seconds | number | 当前采集段已送入识别处理的秒数，不包含此前续录段 |
| lag_seconds | number | 当前段已保存但尚未处理的音频秒数，最小0 |
| ready | bool | 本段处理与保存成功；失败固定false |
| processing_phase | string | capturing/recognizing/finalizing/analysis/saving/done/error，依次表示采集、排空识别、尾句、分析复核、保存、完成、失败 |
| failure_phase | string/null | 失败前处理阶段；正常过程为null |

调用顺序：请求暂停→Windows可先收到202→持续消费状态→state=stopped且ready=true→允许按原会议续录或结束归档。手机还须满足capabilities.resume=true；state=error时先在电脑处理错误。

### 平台字幕：POST /api/subtitle/import

本机JSON请求。服务先实际获取字幕，成功后202启动Laya分析与会议保存，因此请求可能等待平台响应；202不表示整场分析或总结已完成。

| 请求字段 | 类型 | 必填 | 规则 |
|---|---|---|---|
| url | string | 是 | 8–2000字符；支持的公网视频地址 |
| topic | string | 否 | 默认空字符串，最多60字符；空值使用未分类 |
| name | string | 否 | 默认空字符串，最多60字符；空值使用“视频字幕导入” |

| 响应字段 | 类型 | 说明 |
|---|---|---|
| started | bool | 成功固定true |
| lines | int | 下载的原始字幕条数 |

已占用输入409；获取失败或没有所选语言字幕422 detail；请求类型或长度错误422。公网地址校验异常仍存在未统一转换为HTTP错误的缺口。每次下载使用独立目录，防止读入上次视频字幕。SRT解析后合并碎行用于Laya；原始字幕条目另存raw_stream。当前实现仅消费SRT文件，平台仅提供其他格式时不能宣称支持完整导入。

### 保存事件消费顺序

前端先订阅事件，然后启动录制。停止后继续显示末尾识别状态；meeting_save_progress的state=saving表示归档正在执行，meeting_saved表示文件已写入，可立即查询会议；meeting_summary_progress表示后台生成总结，meeting_summary表示总结文件写入完成。进度目前没有百分比，界面使用不定进度条。

| 事件 | 字段 | 类型与说明 |
|---|---|---|
| meeting_save_progress | state、id | state为saving/discarded；saving包含string id，discarded可无id |
| meeting_saved | id、sentence_count | string目录标识、int本次保存的新句数，累计句数以会议详情为准 |
| meeting_summary_progress | id、state | string目录标识，state固定summarizing |
| meeting_summary | id | string目录标识 |
| summary_error | id、error | 会议总结失败含string id及错误；实时摘要错误可只有error |

总结失败不撤销已保存的原稿和音频。会议新增transcript.txt保存原始确认文字的连续全文；人工修订保存在transcript.json中。

### macOS 电脑声音与麦克风

以下接口全部仅本机调用；非本机返回 403，写入请求必须声明 application/json。

| 接口 | 请求 | 成功响应 |
|---|---|---|
| GET /api/audio/sources | 无 | supported: bool、permission: on-start/unavailable、microphone_permission: granted/required/denied、applications: [{pid: int, name: string, bundle_id: string}]；软件列表读取不请求录屏权限 |
| POST /api/audio/permission | JSON {} | 兼容旧客户端，仅返回 permission: on-start；权限在开始所选软件录制时由系统请求 |
| GET /api/audio/live | 无 | 当前监听状态 |
| POST /api/audio/live | JSON {"pid": 123} | 202，已接受的启动状态；模型与采集后台初始化 |
| POST /api/audio/live | JSON {"source": "microphone"} | 202，使用系统当前麦克风，首次使用由系统请求权限 |
| POST /api/audio/live | JSON {"source": "system", "device_index": 18} | Windows WASAPI 输出混音；device_index 可省略，开始时解析默认输出；202 后等待 listening |

source 默认为 application，可取 application 或 microphone。application 必须提供当前列表内的正整数 pid；省略或传入0返回422，不提供全局声音采集。microphone 使用系统当前输入设备，采集本人讲话与外界声音。可选 topic、name 指定保存文件夹与会议名称。按软件采集使用 Core Audio 进程音频，包含所选应用的音频子进程，不请求录屏权限，需要 macOS 14.2 或以上版本。参数无效422，软件已退出404，输入已占用409，捕获组件或权限不可用503。软件列表包含普通应用窗口进程，同一浏览器的多个标签页属于同一来源。麦克风与软件声音分别选择。

上述 application/microphone 为 Mac 原有合同，Windows 新增 source=system，不复用 pid。Windows 的 GET /api/audio/sources 保留 supported、permission、applications（空数组），增加 capabilities={system:true,application:false,microphone:false} 与 outputs=[{index,name,is_default,sample_rate,channels,available}]，permission 为 not-required。Mac 原响应字段及语义不变。索引仅对当前设备列表有效；system 的 device_index 为可选非负严格整数，不能传应用 pid；其他来源不能传 device_index，非法组合返回422。找不到输出返回404，不支持的来源或没有唯一回环返回503。默认输出在请求时解析为具体设备，此次采集及自动恢复固定该设备，不随系统默认输出变化静默改选。采集的是所选设备上所有应用的播放，不提供 Windows 单应用隔离或原生麦克风。POST /api/audio/scope 使用同样设备字段切换；live_audio 状态额外返回 device_index/device_name，PCM 格式写入录音日志。Windows 声音统一转换为16kHz单声道PCM16，沿用逐句事件、暂停续录及会议归档。

状态字段：state 为 idle/starting/listening/stopping/stopped/error；name 为软件名称或 null；seconds 为接收的实际 PCM 时长；level 为最近一块归一化 RMS；error 为错误文本或 null。开始后另有 pid、run_id、lag_seconds，run_id 为此次监听标识，lag_seconds 为已接收但尚未完成本轮识别的时长。事件流发送 type=live_audio 及相同字段，通常每秒更新；页面重连时以 GET 查询恢复当前状态。202 不表示已经开始采集，须等待 listening；停止成功须等待 stopped。

电脑声音和原生麦克风共用流式识别与逐句分析，发送partial、transcript、decision事件，source_id和source_ids规则不变。录制原始PCM同步写盘，暂停或结束归档WAV，历史会议音频接口可回听；实时原句media_id仍为null。句子时间来自识别词时间，不能作为系统墙钟时间。停止请求可能先返回，必须等待meeting_saved确认归档；发生识别错误不会生成替代文本。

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


## 手机历史与会后回顾

`/api/mobile/history`沿用现有配对及Origin检查。以下均为新增手机合同，不改变旧`/api/meetings`、本机控制或Mac默认返回语义。

| 方法与路径 | 请求／结果 |
|---|---|
| GET `/api/mobile/history` | `{topics}`，无磁盘root；锁定文件夹默认隐藏会议 |
| POST `/api/mobile/history/topics/{name}/access` | `{password}`；验证已有密码并返回目录，保持锁文件 |
| POST `/api/mobile/history/{id}/read` | `{password?}`；返回id、白名单meta、in_progress、sentences、全部rolling_summaries、summary、structure、translations、audio和editable |
| PUT `/api/mobile/history/{id}/transcript/{source_id}` | `{text,expected_revision}`；仅已归档会议的一条现有原句；复用原会议修订/重判，保留ASR原稿与冲突保护 |
| GET `/api/mobile/history/{id}/audio/{name}` | 仅该会议登记音频，支持Range；无自动播放或逐句定位 |
| POST `/api/mobile/history/{id}/export` | `{password?}`；下载指定会议已保存Markdown，UTF-8附件名 |
| POST `/api/mobile/history/forget` | `{}`；清理当前访问身份的临时密码上下文 |

详情读取不保存、不触发生成；当前会议已确认内存修订按source_id合并，历史查看不更换pipeline采集目标。归档编辑返回409表示会议仍在进行/未归档或版本冲突；不存在的原句404，资料密码/访问失败403，未配对401。错误不自动重试写操作。

密码只通过JSON提交，音频URL不含密码。服务内存上下文绑定现有配对身份和会议/文件夹，最长15分钟、容量128，页面返回实时/退出时清理；每次读取仍校验实际锁。撤销配对后原身份不能读取；服务重启或新配对重新验证。该访问不删除锁、不提供新增/取消锁或资料删除接口。响应标记no-store，不在浏览器持久存储会议正文或密码。

原句判断按当前修订版本选择；引用优先source_ids/evidence.source_id，旧source_seqs必须唯一映射到对应决策来源，归属不明不猜测。校对不自动重写已有小结/总结，过期内容标记待核对。缺少结构/译文时如实显示，不调用在线生成。

手机归档保存若仍复用当前运行的修订队列，会等待该队列完成并再次保存受影响原句，确保确认后可读到已落盘判断；仅新增手机回调采用此收尾，旧桌面接口保持原行为。手机导出复用原Markdown渲染前按当前修订筛选判断，并添加校订/ASR原稿/旧小结总结的版本说明；旧导出接口不变。


## 手机连接状态与开启引导

新增仅本机`GET /api/pairing/connection`，远程未配对或已配对均返回403。返回`mode`（loopback/lan/unknown）、`host`（未知为null）、当前`port`、`server_platform`、`entry`、`candidates:[{interface,address,url}]`、`guarded`与`can_generate`，响应no-store。不含目录、会议正文、命令行完整参数或凭据。

实际绑定信息由启动入口显式传给create_app；Windows入口使用与uvicorn相同host/port，且显式启用邀请限制。该入口仅本机或无适用网卡时生成邀请返回409；地址不在该监听覆盖的候选列表或端口不符返回422。候选仅已连接的IPv4局域网网卡，排除回环及169.254链路本地；带网卡原名称，不保证虚拟网卡或手机侧可达。局域网状态不能视为配对成功。

旧入口未传信息时mode=unknown，旧`/api/pairing/status`、`/api/pairing/addresses`及邀请请求/响应保持兼容；未知模式不从HTTP Host、客户端地址或网卡数量猜测。原Host/Origin、配对/本机限制保持。Mac桌面入口和Windows源码入口均显式报告实际监听信息并启用候选限制。

桌面连接卡片按状态限制无效邀请，刷新和生成前重读。点击刷新会清理旧二维码，只有一个候选时自动选择；多个候选保留仍有效的选择，地址变化时仅在原网卡有唯一候选时沿用。存在合法选择时，同次刷新生成新二维码；缺少唯一选择时提示用户。更新邀请不撤销已有设备会话。教程读取既有`/api/help/guide`的手机章节，不新增启动、重启或防火墙控制接口。Mac桌面包默认仅本机，显式--lan开放局域网配对。
