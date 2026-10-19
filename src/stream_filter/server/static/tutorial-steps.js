// Revealing a panel never starts a recording or submits settings.
export const STEPS = [
  {selector: "#source-configuration", title: "确认声音从哪里来", placement: "left", reveal: {drawer: "source"},
   body: () => document.querySelector('#audio-source option[value="system:default"]')
     ? "Windows选择实际耳机或扬声器，会记录该设备所有应用的播放声。默认输出在开始时确定，不会跟随系统静默切换。"
     : "按当前平台提供的列表选择具体软件或麦克风。实时录制、已有录音和视频字幕有各自的输入入口。"},
  {selector: "#workspace-settings", title: "会前准备，按需设置", placement: "bottom",
   body: "开始前确认名称和保存文件夹。本场设置集中放置场景、背景、术语、过滤强度和处理节奏，背景与术语可以留空。"},
  {selector: "#meeting-guidance", title: "说明本次内容", placement: "left", reveal: {drawer: "settings"},
   body: "填写关注要点与正确术语后应用。会中也能更新；历史判断和已有小结不会因此自动全部重写。"},
  {selector: "#workspace-processing", title: "处理节奏与小结", placement: "left", reveal: {drawer: "settings"},
   body: "沿用当前响应偏好和小结周期即可。修改后需要应用；录制中受限的设置请先暂停，并等待尾句处理完成。"},
  {selector: "#workspace-tabs", title: "围绕内容阅读", placement: "bottom",
   body: "原文、小结、结构分别阅读。切换页签不停止录制，也不会请求重新生成。阅读选项只改变展示，全文始终保留。"},
  {selector: "#transcript", title: "选句查看与校对", placement: "top",
   body: "点击原句打开句子详情，再展开校对。明确保存成功才算落盘；未保存草稿保留。暂停跟随只改变滚动，不停止录制。"},
  {selector: "#workspace-phone", title: "连接手机副屏", placement: "bottom",
   body: "先看本机或局域网监听模式，再按教程选择与手机同网络的电脑地址。填写地址或撤销配对，都不会改变服务监听方式。"},
  {selector: "#workspace-tab-structure", title: "查看本场结构", placement: "bottom", reveal: {tab: "structure"},
   body: "结构集中显示在独立页签，点击原句引用返回原文。小结和结构中的待核对标记会保留。"},
  {selector: "#compact-window", title: "精简阅读", placement: "bottom", reveal: {more: true},
   body: "精简视图显示当前句和理解。原生窗口支持的置顶、拖动与缩放按能力提供；普通浏览器不提供原生置顶。"},
  {selector: "#workspace-tabs", title: "结束后确认归档", placement: "bottom",
   body: "录制中可暂停并继续同一会议。结束并保存后等待归档，再查看本场记录或开始下一场；小结和结构的后续处理状态另外显示。"},
];
