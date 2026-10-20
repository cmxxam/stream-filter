# A/B 接口核查与开发责任

公共源码版本为0.3.1。完整字段、权限、错误及事件以[api.md](api.md)和[实时修订接口](实时修订接口.md)为准，工作顺序统一读取[开发计划](development-plan.md)。接口文档存在不代表消费端已经完成集成测试。

## 两平台发布与兼容

共享服务、页面、场景和事件保持同一份源码；Mac与Windows分别构建并记录实际验收结果。发布标识来自config/release.yaml，GET /api/version返回version/build/api_revision。Mac打包脚本核对项目版本并据此生成Info.plist；Windows构建由Windows端维护，本仓库当前仅提供其源码服务入口。Mac安装包不能作为Windows可执行产物。双方交接提供同一源码标识与接口标识、依赖版本、产物校验值及未验收项。

新增场景CRUD及完整快照均属共享实现，管理接口仅本机；手机不得直接调用这些管理接口。旧learning/meeting参数继续有效。界面保存库记录与应用分开，重启恢复最近应用快照，历史上下文不随库编辑变化。显式--data-dir同时指定Preferences、会议与录音目录。配对刷新在有效地址确定时同次更新二维码，不撤销已配对会话。

Laya长正文按真实token预算无损切分，每批仍经过当前决策模式。混合模式保留逐批兜底、真实引擎说明和用量；正文预算报错来自本地输入检查。界面及教程媒体使用相对资源，进入wheel和平台包；本机模型软链、密钥、用户数据、私人录音和内部检查记录均不得交付。Windows指定软件采集、原生麦克风及原生小窗仍须分别声明能力和验收，不能由共享页面推定。

## 0.3.1接入要求

macOS 0.3.1以本机真实运行与相关测试作为平台交付依据。源码PR供Windows和手机继续适配，Mac应用通过对应Release提供。源码不包含模型权重；Mac应用仅包含启动必需Laya。密钥、私人录音、用户数据及内部开发记录不进入交付内容。

- 识别新增hybrid及独立asr_hybrid_provider/asr_hybrid_mode；复核错误读取live_audio.verify_error，复核用量读取verify_billed_seconds。
- 原句按(session_id,source_id)更新，recognition.asr_verify和asr_hybrid_compare表示同一句的云端对照，不新增口播句；人工revised优先。
- 分类新增hybrid；details.engine_notes说明实际模型、耗时及错误，失败不显示成云端已复核。
- 小窗需保留文字选择期间的内容，并在取消选择后刷新；移动与四角缩放相互独立。macOS的meetingWindow消息、位移方向和尺寸限制见[桌面应用](platforms/macos/desktop-app.md)，Windows窗口按同等交互接入。
- transcript/current_sentence保留可选speaker；编号仅表示本场说话人。模型列表分别读取role、installed和recommended。
- 桌面包包含启动必需Laya；可选ASR模型通过软件内下载，手机不下载本地模型。桌面仍监听127.0.0.1动态端口，手机联调使用配对的通用局域网服务。
- Windows和手机由B交付，当前未验收。B需提供基准提交、系统/设备版本、真实PCM、重连、撤销和尾句记录；A维护公共服务、接口、配置和依赖。

## 当前分工

术语核验使用PUT /api/meetings/{meeting_id}/terms；会议详情包含confirmed_terms、原句term_reading，结构图包含confirmed_terms及evidence.reading。evidence.quote保留原始ASR，界面分别标识原文与校订阅读。确认更新会标记总结/结构图过期，冲突或无原句依据拒绝保存。

长图生成事件meeting_structure_progress使用state=generating，phase区分analyzing/organizing；total包含整场整理步骤。structure包含请求/复用数量、分批输入编号与合并来源；section.part表示最早来源批次，parts包含全部来源批次。通用展示读取title/points。

语段复核包含assessments、decision.details.semantic_review/laya_result、原句semantic_reviews、会议review_batches/structure和structure_stale。消费端同时处理手动复核、结构图生成/设置/状态和内嵌教程事件，不丢弃原始判断。

| 内容 | A | B |
|---|---|---|
| 系统声音 | macOS 捕获、应用选择、权限与桌面接入 | Windows WASAPI 捕获、设备选择、Windows 实测；按应用捕获需单独声明能力 |
| 实时处理 | 音频输入管理、ASR、Laya、时间与积压测量 | 交付符合公共音频格式的采集模块和启停说明 |
| 界面 | 整体视觉规范、桌面工作区、当前句与全文 | 手机网页、扫码与手机实机验收；公共桌面布局改动提交独立需求及前后对照 |
| 质量与纪要 | 会话倾向、识别评测、摘要适配与来源校验 | Windows 和手机展示与真实平台测试记录 |
| 数据与服务 | 历史、收藏、账号、公共服务接口和整体集成 | 按正式接口消费数据，报告接口需求 |

## 写入范围

手机接入包括限定当前会议的mobile控制、设置和校对路由，复用原业务回调及原来源续录。电脑管理及原始采集接口仅允许本机访问，具体路径见api.md；Mac默认仅本机访问，显式--lan开放配对。共享变化同时影响两平台，Windows、手机与Mac实际验收分别记录，不能以接口实现代替真实平台测试。

A 修改 `pipeline.py`、`server/app.py`、`server/auth.py`、`asr/engine.py`、配置、依赖声明与 `docs/api.md`。A 维护桌面 `index.html`、`app.js`、`fulltext-view.js` 和公共样式。

B 修改 `platforms/windows/audio.py` 及 Windows 测试；手机新增页面与资源放 `server/static/mobile/`，独立维护手机测试。已有公共页面、配对组件与公共样式的修改先提供需求，由 A 统一接入，双方不同时修改同一文件。

手机阶段一新增独立`/mobile`及`/api/mobile/snapshot`，复用现有配对与事件；可选mobile邀请目标保持旧默认行为。经用户批准的接入范围包含只读快照、固定落地重定向、桌面配对目标选项及EventBus只读游标，不改变采集/模型/调度或既有本机控制权限。客户端与最小检查位于`server/static/mobile/`及`tests/mobile/`；Windows显式`--lan`入口与Mac默认启动保持分离。真实平台与手机完成状态仍以验收材料为准，不能仅因接口已实现标记手机全部完成。详细合同见[手机实时副屏](mobile-companion.md)和[服务接口](api.md)。

## 已有合同与缺口

| 接口 | 当前事实 | 尚缺 |
|---|---|---|
| 系统音频源 | `platforms/base.py` 定义 `AudioSource`，`platforms/factory.py` 选择平台；Mac 实现在 `platforms/macos/audio.py`，Windows WASAPI 实现在 `platforms/windows/audio.py`；输出16kHz单声道PCM16 little-endian | Windows当前仅支持输出设备混音，尚不支持指定软件采集；此需求由Windows端开发并独立实测 |
| macOS采集 | Core Audio指定应用进程或硬件麦克风；不提供全系统声音选项；同一浏览器多个标签页属于一个应用来源 | 软件隔离、即时性、人工准确率与长时间会议仍待验收；Windows模块仍须独立交付 |
| SSE / WebSocket 事件 | 配对、续传、transcript、decision、summary、保存进度及编号关系见api.md | B 消费端未验收 |
| 录音与全文 | 桌面基准已有 `/api/transcript`、媒体回听、原文导出、场景切换 | 不代表 Windows 包或手机端已经包含这些接口 |
| 手机连接 | Mac与Windows入口均支持显式`--lan`；Mac可指定`--port`，默认仍仅本机访问 | 实体手机、跨设备防火墙、锁屏和长会议须单独验收 |
| 直播输入控制 | 浏览器音频通过 `/ws/audio`；文件通过 `/api/file`；来源、权限与持续监听使用 `/api/audio/sources`、`/api/audio/permission`、`/api/audio/live` 和 `/api/audio/stop` | Mac 支持应用/麦克风；Windows 支持 WASAPI 输出混音；来源选择与录制仅本机操作，字段见 `api.md` |

Windows WASAPI 接入：sources 返回 capabilities 与 outputs，只有 system 输出混音可用；start/scope 采用 `{source:"system",device_index?:非负整数}`，不把设备索引塞入应用 pid。省略索引在请求时固定默认输出，重连不静默换设备；页面显示默认或指定输出。Mac application/microphone 原合同和响应不变。双方字段定义以 `api.md` 为准，Mac 实机回归与 ASR/M1 质量验收仍需独立完成。
| 用户倾向 | `/api/context`支持录制前/录制中引导；规则可增删改，场景入队冻结，历史可按当前版本重判；原句可修订并重新交给Laya与总结输入 | SenseVoice不支持提示词；规则和修订不能保证恢复音频真值，在线总结内容质量未通过 |
| 摘要 | API/Ollama适配、DeepSeek JSON模式与来源校验已有，整场分批总结后台生成 | 真实服务曾输出错误；分批结果缺少整场综合整理，不能认定内容质量通过 |

`event_id` 是事件续传游标；`source_id` 是 ASR 原文编号；`seq` 是 Laya 决策编号。三者不能混用。`decision.source_ids` 连接决策与原文；摘要 `source_seqs` 当前引用决策编号，查询原句或回听时还需映射到 ASR 原文。

B消费新增事件时：原文以revision去重；判断以(session_id,seq,analysis_revision)更新现有项；收到context_version更新设置；analysis_backlog显示等待与错误。不可把重判当作新增原句。AsrEvent新增可选asr_batch_ms，现有构造参数兼容；没有实测值时保持null。确认到发布时间不包含ASR与采集等待。

## 集成交付要求

0.3.1 build9保持Windows入口的wait_for_pause=false及WindowsMeetingMap注入。共享暂停响应增加state/ready/processing_phase；消费者须等待state=stopped且ready=true，收尾中结束或续录返回409。手机capabilities不会在保存失败后开放续录。Mac默认等待暂停保存完成的合同不变。具体字段及处理顺序见api.md“暂停续录”。

活动源码与配置统一位于项目根，构建输出位于build/macos/desktop、分发包位于build/releases。release.yaml是包号和接口标识的唯一来源；用户模型及正式配置保持在用户数据目录，不从开发环境复制。Mac本轮验证不代表Windows设备采集或原生构建通过。

| 工作 | 负责人 | 验收 |
|---|---|---|
| 实时工作区设计与桌面实现 | A | 来源选择、真实监听状态、全文与当前句同时阅读、明确分析等待、键盘与窄屏检查 |
| macOS 持续监听接入 | A | 真实目标软件播放进入 ASR 与 Laya，暂停恢复、停止尾句、权限与资源释放 |
| Windows 捕获交付 | B | 同一 PCM 合同，真实目标软件、十分钟连续采集、设备/线程释放；明确系统级与应用级能力 |
| 会话倾向与质量评测 | A | 预设/自填/不填写，配置实际进入三处处理，人工标注的识别错误与分类漏报分别统计 |
| DeepSeek 与本地摘要 | A | 明确输出协议，真实摘要、来源、数字与期限核对，完整会话覆盖 |
| 手机实时阅读 | B | 消费 transcript/decision/summary，连接恢复、当前句、历史阅读与真实手机检查 |

B 交付时提供代码基准、音频库与版本、构造参数、开始确认、停止回收、错误类型、真实输入与输出记录。A 提供统一版本的字段表、错误与权限说明及运行服务，再由双方使用同一真实输入核对事件。仅有文档或同名方法不构成联调完成。

双方以确认收到的同一接口版本进行开发。本文更新尚未经过 B 确认。


### 手机阶段三接入

共享`server/mobile_history.py`由app注入既有pipeline、MeetingStore、配对管理、当前会议查询和原单句修订回调。新增`MeetingStore.read_topic`及`topics(passwords=...)`仅用于验证密码后只读列目录，原`topics()`继续隐藏锁定目录、原unlock行为不变。公共业务仍为一份，不改两端私有采集、原生壳或启动参数。

`/mobile`三入口区分当前采集会议与正在查看的会议；历史校对、媒体、下载和引用绑定指定id。读取没有保存/在线生成副作用；锁访问不移除锁。新接口见api.md，草稿/版本及过期内容见content-editing-api.md。Windows功能验收不代表Mac实机回归或ASR/M1质量通过。
