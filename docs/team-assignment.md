# stream-filter 双人开发任务书

更新日期：2026-10-09。开发依据：`development-plan.md`；现有接口：`api.md`；当前责任与接口缺口：`team-interface-handoff.md`；实时工作区设计：`live-workspace-design.md`。

## 分工

| 负责人 | 开发环境 | 任务 |
|---|---|---|
| A | macOS | T003 摘要来源、T005 收藏与历史、T010 账号、T006 macOS 捕获、T007 评测与 M5 材料、整体集成；后续 T012 Linux |
| B | Windows | T011 Windows 系统声音捕获、T004 手机界面与 PWA、Windows 采集及手机实测 |

A 当前完成实时工作区、macOS 持续监听服务接入、会话倾向与摘要适配，再继续历史与账号；B 从 T011 开始，再完成 T004。
配对、二维码、事件续传和文件音频幅值修复已经完成，可复用。
双方分别验收自己的模块，A 负责集成后的完整复测。

## 任务领取记录

| 日期 | 任务 | 领取方 | 状态 |
|---|---|---|---|
| 2026-10-08 | T003 摘要关联原句 | A | 来源协议与查询已接入；原句查看交互在本地开发分支通过浏览器验证；真实 API/Ollama 验收待完成 |
| 2026-10-08 | 桌面会议阅读 | A | 界面、阅读跟随控制和行动项筛选已实现，真实事件浏览器验收通过；跨话题摘要及手机实机待验收 |
| 2026-10-08 | T006 macOS 系统声音捕获 | A | 核心实现、十分钟采集、实际转写与停止通过；权限拒绝、设备及服务内切换待验收 |
| 2026-10-08 | T011 Windows 捕获、T004 手机界面 | B | 待 B 确认 |

T005 在 T003 真实后端验收通过后领取（依赖其输出结构）；T006 与 T003 无依赖，可并行。

## 代码基准与修改范围

双方使用包含配对和续传功能的同一代码基准。A 提供源码及对应版本，
附版本或文件校验信息；双方从同一基准创建独立分支。凭据、模型和开发环境不进入交接包。

以下模块路径相对于 `src/stream_filter/`。

| 负责人 | 修改范围 |
|---|---|
| B | `asr/platform/windows.py`、`server/static/mobile/` 手机独立资源、对应测试 |
| A | `llm/`、`state/`、存储与账号模块、平台抽象、macOS/Linux 捕获、桌面页面与公共样式、评测与材料 |
| A 统一修改 | `pipeline.py`、`server/app.py`、`server/auth.py`、配置、依赖声明、`docs/api.md` |

B 提供音频启动/停止、路由、依赖与配置的接入说明，A 修改共享文件。B 对公共页面、配对组件和公共样式的需求由 A 统一接入，双方不同时修改同一文件。

## T011：Windows 系统声音捕获

负责人：B。目标：会议软件或浏览器播放声音经 WASAPI loopback 进入现有 Whisper ASR。

- 使用支持 WASAPI loopback 的音频库，查询真实输出设备，支持默认与指定输出。
- 将实际格式转换为 16 kHz、单声道、PCM16 little-endian。
- 沿用 `AsrSource`：`chunks_async()` 输出 PCM bytes，`close()` 释放资源。
  需要异步停止扩展时提供接口说明，由 A 同步平台抽象。
- 提供有界传输、启动、停止与设备错误信息；停止后释放设备和线程。
- 交付库名、版本、设备参数、Windows 安装说明及服务接入说明。

验收：真实播放进入实际 ASR；连续十分钟采集；检查无设备、耳机、输出切换、暂停和停止。
记录系统/设备/库版本、字节、采样率、CPU、原句抽检与停止结果；
按开发计划核验句级丢失率和 CPU 指标，注明测量方法。

## T004：手机界面与 PWA

负责人：B。配对与现有转写可以直接接入，来源/收藏/历史接口等待 T003/T005。

- 响应式转写、摘要、统计导航，滑块与话题操作；来源查看、收藏、手动摘要和历史。
- 显示连接状态、历史缺失和配对过期；撤销后关闭连接并回到配对页面。
- 安全文本渲染，manifest、图标、受支持环境下的 service worker 与亮屏保持。
  仅缓存静态资源，会议内容、凭据及历史接口不进入离线缓存。
- 提供 HTTPS、证书信任与配对说明，由 A 接入服务；保留 HTTP 配对功能并显示环境限制。

局域网 HTTP 通常不属于安全上下文，service worker 和 Wake Lock 要求安全上下文。
依据：[MDN Secure Contexts](https://developer.mozilla.org/en-US/docs/Web/Security/Defenses/Secure_Contexts)、
[MDN Screen Wake Lock API](https://developer.mozilla.org/en-US/docs/Web/API/Screen_Wake_Lock_API)。

验收：iOS Safari、Android Chrome 实机扫码、撤销、重连、来源查询与收藏；窄屏无横向溢出。
HTTP/HTTPS 能力分别记录，安装、亮屏和后台行为按真实设备核验。
交付页面代码、HTTPS 说明、设备/系统/浏览器版本与实测记录。

## T003：摘要关联原句

负责人：A。

当前已接入来源协议、实际输入预算、结构化事件及当前会话原句查询；
要点和行动项支持展开来源原句，来源失效与配对失效提供明确提示。
来源支持定位到当前转写上下文，定位时显示全部片段并暂停跟随；视图未保留的来源仍可查看原文。
真实 API/Ollama 输出与语义忠实度验收尚未完成，T003 保持进行中。

Pydantic 定义要点、行动项与每条 source_seqs，保留 summary 文本兼容性。
行动项包含内容、负责人及期限；原文缺失字段保存 null，界面显示“未说明”。
提示词携带编号，预算截断后 covered 与实际输入一致；非法字段、空内容、无效来源明确报错。
来源查询使用 `(session_id, seq)`。

验收真实 Ollama 与配置的 API 输出，核对数字、期限、负责人及原句；
编号有效性和语义忠实度分别报告。交付代码、字段文档、请求/输出及核对记录。

## T005：会话、收藏、历史与导出

负责人：A。摘要接入依赖 T003。

SQLite 保存 sessions、segments、summaries、stars，使用可配置目录，记录 schema 版本。
片段以 `(session_id, seq)` 唯一识别，收藏幂等；过滤句可收藏后与自动保留句去重进入下一批摘要。
生成开始时固定输入快照，期间取消收藏影响下一批，旧纪要保留原来源。
提供新建/结束会话、历史、来源查询、收藏、手动摘要与 Markdown 导出。
切换会话正确处理 ASR、缓冲和编号；事件携带 session_id，纪要使用 summary_id。

验收真实数据库重启恢复、跨会话隔离、重复收藏、过滤句加入摘要及导出来源；
交付代码、schema、正式接口、数据库测试与备份说明。

## T010：账号与配对历史

负责人：A。依赖 T005。

SQLite users/pairings，bcrypt 密码摘要，注册、登录、注销、有效期与撤销。
历史和收藏归属账号；设备登录仍需配对，持久化凭据只保存摘要。
验收重启恢复、账号隔离、注销/撤销、换机历史；交付代码、权限和数据库版本说明及越权测试。

## T006：macOS 系统声音捕获

负责人：A。

Swift ScreenCaptureKit 辅助程序经 stdout 输出 16 kHz 单声道 PCM16 little-endian，
stderr 输出诊断；Python 管理子进程与有界传输。使用 AVAudioConverter 按实际格式转换，
保持 CoreMedia 内存所有权。实现权限、启动、停止、异常退出和源切换；停止时等待资源释放。
验收权限拒绝、真实播放进入 ASR、无需重启的源切换、十分钟采集及停止回收。
交付源码、构建/启动与权限说明、实际录音、CPU 和原句抽检记录。

## T012：Linux 系统声音捕获

负责人：A。依赖可运行 PipeWire monitor 的 Linux 验收环境。
提供 Linux 模块并真实验证采集、ASR 与停止；当前缺少实机环境，保持待办。

## T007 与 M5：评测和参赛材料

负责人：A；B 提供 Windows 和手机实测记录。
全链路验收依赖 T003–T006、T011，账号验收依赖 T010。

使用真实会议和句级标注，评测行动项召回、来源忠实度、压缩、延迟、CPU/内存、
断网、手机后台和重启恢复。数字保留输入、输出、命令与测量方法。
本地与 API 使用同批输入，按 M4 完成真实参与者盲评，缺少参与者时记录待评。
本地评测通过后调整默认摘要配置。按原始比赛规则交付方案、视频与答辩 PDF，核对匿名及格式。

## 接口草案

由 A 实现并更新 `api.md` 后生效；B 使用正式业务数据验收界面。

| 能力 | 接口草案 | 约束 |
|---|---|---|
| 会话列表/新建 | GET/POST `/api/sessions` | 稳定 session_id |
| 片段与来源 | GET `/api/sessions/{session_id}/segments` | 按 seq 查询与分页；先验证权限 |
| 收藏/取消 | PUT/DELETE `/api/sessions/{session_id}/stars/{seq}` | 幂等，写入遵守 JSON 要求 |
| 手动摘要 | POST `/api/sessions/{session_id}/summaries` | 返回任务或摘要标识，避免重复消费 |
| 导出 | GET `/api/sessions/{session_id}/export` | Markdown，验证会话权限 |
| summary 事件 | 新增 session_id、summary_id、items、actions | 保留 summary、covered、stats；逐条使用 source_seqs |

seq 识别片段，event_id 是续传游标；接口变化同步文档与消费方。

## 交付与验收

每项任务交付代码分支、改动说明、真实测试输出、退出状态与未验证项。
双方运行相关测试、代码规范、格式与敏感信息检查，界面检查 JavaScript 语法。
缺少模型导致的跳过单独报告，采集和手机行为使用真实设备验证。
A 完成集成复测，通过后更新任务状态与交付记录。

## 给 B 的任务消息

“你负责 T011 Windows WASAPI 系统声音捕获，以及 T004 手机界面与 PWA。
先完成捕获，再完成手机界面。我负责 macOS 捕获、摘要、数据服务、账号和整体集成。
你修改 asr/platform/windows.py、server/static/mobile/ 及对应测试；共享服务文件、公共页面与样式、配置和依赖
由我统一修改，请提供接入说明。详细任务书见 docs/team-assignment.md，接口见 docs/api.md。
使用统一代码基准与独立分支，交付代码、真实采集和手机测试记录、退出状态及未验证项。”

## T006 任务交接消息

"你领取 T006 macOS 系统声音捕获，按本任务书 T006 一节执行：Swift
ScreenCaptureKit 辅助程序输出 16kHz 单声道 PCM16，Python 管理子进程并接入
现有 AsrSource 接口（chunks_async / close）。T003 来源协议和编号显示位于
feat/summary-ui 分支；本任务不修改 llm/ 与 pipeline.py 共享文件，
新增代码放 asr/platform/macos/ 与对应测试。开始前把任务领取记录里 T006
的状态改为已领取。完成标准：权限拒绝路径、真实播放进入 ASR、十分钟采集、
停止回收全部有真实记录。"
