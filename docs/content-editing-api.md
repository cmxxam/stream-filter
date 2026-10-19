# 会议内容编辑接口

本文件面向开发者。软件帮助只开放使用帮助、组件与下载、功能更新三个用户文档。

## 持续保存与录音恢复

进行中的会议每三秒保存已确认原文、分析和新中间识别记录，相关JSON通过同目录临时文件同步并原子替换；SSE事件meeting_checkpoint包含id/sentences/saved_at/recorded_seconds，失败发meeting_checkpoint_error。结束前ended_at保持为空。浏览器PCM接收与识别并发运行，收到的声音先写入日志，不等待模型。

元信息的recording_checkpoint保存录音编号、声音偏移、已保存字节、所属进程及启动时间、此前录音累计时长和已确认区间。启动恢复跳过仍在运行的原进程与上锁文件夹；结束和暂停归档时清除对应检查点并记录已归档编号。意外中断录音以有界内存转换为会议目录内WAV，保存recording_interrupted/recording_recovered_at/unconfirmed_audio_seconds；相同日志不会重复导入。恢复录音不冒充未完成的文字转写。

## 复识别候选的分阶段保存

本地候选在在线比较前保存。报告包含candidate_review_state（pending/completed/disabled/error），错误时保留candidate_review_error；在线失败仍返回502，同时JSON local_results返回已保存的真实本地报告。当前和历史原句共用该规则。

报告context_sources记录实际送入比较的目标及前后文字版本，范围与在线上下文一致。保存建议及采纳候选时检查这些版本，邻句人工修改后拒绝过期内容；旧报告没有记录的上下文无法补算当时版本。

## 当前会议与原文

`GET /api/meeting-content`返回`{meeting:null}`或完整会议详情；进行中的会议先保存已确认原文快照，录制不中断。`GET /api/transcript`增加meeting_id。详情增加translations，现有原文、Laya、总结和结构图字段保持。

`PUT /api/meetings/{meeting_id}/transcript`的sentences项新增可选expected_revision。提供版本时不匹配返回409。当前会议已存在原句通过实时修订流程重新分析并保存，历史会议按原场景分析；原始text保持。当前进程的会议原句不接受deleted或audio_recheck_id字段，返回409；候选采纳使用实时修订接口，删除标记目前只支持历史会议。录制中的补充说明写入总结，避免新增编号与ASR冲突。

## 译文

`PUT /api/meetings/{meeting_id}/translations`请求`{password,translations:[{source_id,language,text,expected_revision,source_revision}]}`。每批1至50项；原文及译文版本均匹配才保存。language为1至80字，text最多12000字。返回`{translations:[...]}`，条目含source_id/language/text/source_revision/revision/origin/model/modified_at/history/stale。不存在译文时expected_revision为0。stale根据当前原句版本和删除状态计算。

`POST /api/meetings/{meeting_id}/translate`请求`{password,language,source_ids,expected_revisions}`。source_ids为1至30项，expected_revisions为原句编号到版本的映射；本次正文总长不超过12000字。使用指定DeepSeek Flash模型，完整检查返回编号；完成后再次检查原句及旧译文版本。没有凭据返回409，接口或输出错误返回502，版本变化返回409。前端对已有人工译文或草稿的生成操作请求确认，已保存版本进入history，草稿继续保留。

译文写入会议translations.json，不改写录音和原始ASR，不把译文交给Laya充当原始发言。

## 总结

`PUT /api/meetings/{meeting_id}/summary`增加expected_revision，响应增加revision。元信息保存summary_revision/summary_manual，人工保存清除旧模型复核，标记结构图需要核对，旧总结存summary-history.json。

自动总结保留人工版本。`POST /api/meetings/{meeting_id}/summarize`新增expected_revision及replace_manual；重新生成人工版本必须显式replace_manual=true。生成期间版本变化返回409，原文或模型判断变化的原有保护保持。

## 结构图

`PUT /api/meetings/{meeting_id}/structure`请求包含password、expected_revision、source_revisions、title、sections。source_revisions为引用原句编号到版本的映射。每个section包含title与points，每个point包含title、detail、kind、source_ids。

kind支持knowledge/decision/action/question/context。允许人工补充没有引用的要点；引用编号和版本必须有效，服务端从真实原稿生成quote与校订reading。客户端不提供quote。主题最多100项，每主题最多200个要点；空分组允许保存，绘制和导出跳过空分组。

保存生成manual=true并递增revision，旧图存structure-history.json；原模型复核保留在历史版本，不冒充人工内容的复核依据。`POST /api/structure`新增replace_manual，人工图需要显式确认重新生成；生成期间图形版本变化拒绝覆盖。

## 导出与访问

`POST /api/meetings/{meeting_id}/export`请求`{password}`，返回Markdown，包含校订全文、原始全文、逐句分析、译文及其过期状态、总结和结构图文字。`GET /api/export`默认导出当前会议，无会议时保留原运行记录导出。原生保存接收页面已取得的正文，不再次固定请求当前会议。

会议内容接口沿用本机/配对及主题/会议密码访问控制。版本与访问冲突使用JSON detail，草稿保留。浏览器草稿在当前页面会话内存中按会议和内容独立保存；关闭或重新加载前提示未保存内容，不写入绕过访问锁的持久浏览器存储。


## 手机归档单句校对

手机`PUT /api/mobile/history/{id}/transcript/{source_id}`接收`{text,expected_revision}`，使用本次已验证访问上下文，复用原按会议修订入口。仅修改已归档会议的现有稳定句；不允许新增、删除或编辑仍进行中的会议。当前会议沿用阶段二实时修订接口。

结束后通过“查看本场记录”校对；实际保存后重新读取，保留原始ASR及revision。409保留草稿，由用户载入最新版本依据后核对再保存。草稿按meeting_id/source_id隔离，仅页面内存保留；刷新/关闭前提示未保存内容，已保存记录可用链接中的会议标识重新读取。

小结及总结显示生成时已保存版本，原文校订后仅标记过期，不自动覆盖原文摘录。导出使用所选会议的已保存数据，包含修订及原始全文；不是当前会议默认导出。历史阅读、回听、导出均不更换采集目标。详见api.md新增手机历史合同。
