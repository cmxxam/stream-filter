// Revealing a panel never starts a recording or submits settings.
export const STEPS = [
  {selector: "#source-configuration", title: "确认声音从哪里来", placement: "left", reveal: {drawer: "source"},
   body: () => navigator.platform.toLowerCase().startsWith("win")
     ? "Windows当前选择耳机或扬声器，记录该输出设备上所有软件的声音，尚不支持单独选择某个软件。需要麦克风时使用其他输入中的浏览器麦克风。"
     : "先打开需要监听的软件，再刷新来源并选择它，例如哔哩哔哩客户端。也可以单独选择麦克风；开始录制前确认实际来源。"},
  {selector: "#workspace-settings", title: "会前准备，按需设置", placement: "bottom",
   body: "会前准备区填写名称和保存文件夹。本场设置可调整场景、背景、术语、过滤强度和处理节奏。场景支持新建、编辑、删除和保存记录，选择后点击应用场景；历史会议保留原快照。教程不会启动录制或提交设置。"},
  {selector: "#meeting-guidance", title: "说明本次内容", placement: "left", reveal: {drawer: "settings"},
   body: "填写关注要点与正确术语后应用。会中也能更新；历史判断和已有小结不会因此自动全部重写。"},
  {selector: "#workspace-processing", title: "处理节奏与小结", placement: "left", reveal: {drawer: "settings"},
   body: "沿用当前响应偏好和小结周期即可。修改后需要应用；录制中受限的设置请先暂停，并等待尾句处理完成。"},
  {selector: "#workspace-tabs", title: "围绕内容阅读", placement: "bottom",
   body: "录制或导入内容后，在原文、小结、结构中切换阅读。教程会展示这些区域；尚无会议时显示空白提示。切换页签不停止录制，也不会重新生成内容。"},
  {selector: "#transcript", title: "选句查看与校对", placement: "top",
   body: "产生原文后，点击其中一句会打开句子详情，再展开校对并保存修改。尚无原文时无法选句。暂停跟随只改变阅读位置，不停止录制。"},
  {selector: "#workspace-phone", title: "连接手机副屏", placement: "bottom",
   body: "确认已开启局域网监听，再点击刷新状态。一个候选地址自动选择，多个地址先选择与手机同网络的地址，再刷新或生成二维码。手机实际打开后才算连接；只填写地址不会开启监听。"},
  {selector: "#workspace-tab-structure", title: "查看本场结构", placement: "bottom", reveal: {tab: "structure"},
   body: "结构集中显示在独立页签，点击原句引用返回原文。小结和结构中的待核对标记会保留。"},
  {selector: "#compact-window", title: "精简阅读与小窗", placement: "bottom", reveal: {more: true},
   body: "小窗显示当前句与理解。Mac原生小窗支持置顶、字号、透明度和四角缩放；拖动空白处移动，拖选文字后可复制，按住Option可从文字处拖动。点击返回或按Escape回到完整页面，展开后可编辑校对。普通浏览器提供精简阅读；Windows原生窗口能力以其客户端实现为准。"},
  {selector: "#workspace-tabs", title: "结束后确认归档", placement: "bottom",
   body: "录制中可暂停并继续同一会议。结束并保存后等待归档，归档区提供查看本场记录、导出记录和开始下一场；小结和结构的后续处理状态另外显示。"},
];
