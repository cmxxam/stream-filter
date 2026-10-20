import {hasNativeCapability} from "./platforms/bridge.js";
import {describeLiveProgress} from "./live-progress.js?v=live-drain-1";

// Presentation only: keep the existing controls, handlers and server contracts.
export function createLiveLayout({navigate, openMeeting, exportMeeting}) {
  const $ = id => document.getElementById(id);
  const shell = document.createElement("section");
  shell.id = "live-shell";
  shell.innerHTML = `
    <section id="workspace-preparation" aria-labelledby="preparation-title">
      <div class="preparation-heading"><div><h2 id="preparation-title">开始一场记录</h2><p>确认声音来源，其余设置可以按需修改。</p></div><div class="session-actions"><button data-workspace-drawer="settings" id="prepare-settings">本场设置</button><button data-workspace-drawer="phone" id="prepare-phone">连接手机</button></div></div>
      <div class="input-navigation"><button data-input="live" aria-pressed="true">实时录制</button><details id="other-inputs"><summary>其他输入</summary><button data-input="file">处理已有录音</button><button data-input="subtitle">导入视频字幕</button><button data-input="browser">浏览器麦克风 · 兼容入口</button></details></div>
      <div id="workspace-destination"></div>
      <section id="input-live" class="input-page"><div id="source-configuration"></div><div id="prepare-start"></div></section>
      <section id="input-file" class="input-page" hidden><h3>处理电脑上的录音</h3><p>填写服务所在电脑的文件路径；相对路径以项目目录为起点。</p><div id="file-input-host"></div></section>
      <section id="input-subtitle" class="input-page" hidden><h3>导入视频已有字幕</h3><p>取得平台字幕后分析文字，不采集视频播放声音。</p><div id="subtitle-input-host"></div></section>
      <section id="input-browser" class="input-page" hidden><h3>浏览器麦克风</h3><p>允许麦克风权限后进入同一实时工作区，使用“结束并保存”收尾；此输入暂不支持暂停续录。</p><div id="browser-input-host"></div></section>
      <p id="input-busy-notice" role="status" hidden></p>
      <p id="workspace-input-status" role="status"></p>
      <p id="workspace-settings-summary" class="workspace-caption"></p>
    </section>
    <section id="workspace-session" aria-label="当前记录状态" hidden>
      <div><strong id="workspace-meeting-name">当前会议</strong><p id="workspace-source-name"></p></div>
      <div id="workspace-session-status"><strong id="workspace-phase" role="status"></strong><span>本段 <span id="workspace-elapsed">00:00</span></span><span id="workspace-processing-status" role="status"></span></div>
      <div class="session-actions"><button id="workspace-pause">暂停</button><button id="workspace-stop">结束并保存</button><button id="workspace-cancel-input" hidden>取消启动</button><button data-workspace-drawer="source">音源详情</button></div>
    </section>
    <div id="workspace-notices" aria-live="polite"></div>
    <div id="workspace-completed" hidden><span>会议已归档</span><button id="workspace-view-record">查看本场记录</button><button id="workspace-export">导出记录</button><button id="workspace-new">开始下一场</button></div>
    <div class="workspace-toolbar"><div id="workspace-tabs" role="tablist" aria-label="会议阅读内容"><button id="workspace-tab-transcript" role="tab" aria-selected="true" aria-controls="workspace-transcript" data-workspace-tab="transcript">原文</button><button id="workspace-tab-minutes" role="tab" aria-selected="false" aria-controls="workspace-minutes" data-workspace-tab="minutes" tabindex="-1">小结</button><button id="workspace-tab-structure" role="tab" aria-selected="false" aria-controls="workspace-structure" data-workspace-tab="structure" tabindex="-1">结构</button></div><div class="workspace-tools"><button id="workspace-settings" data-workspace-drawer="settings">本场设置</button><button id="workspace-phone" data-workspace-drawer="phone">连接手机</button><button id="workspace-diagnostics" data-workspace-drawer="diagnostics">状态详情</button><details id="workspace-more"><summary>更多</summary></details></div></div>
    <div id="workspace-body">
      <div id="workspace-content"><section id="workspace-transcript" role="tabpanel" aria-labelledby="workspace-tab-transcript"></section><section id="workspace-minutes" role="tabpanel" aria-labelledby="workspace-tab-minutes" hidden></section><section id="workspace-structure" role="tabpanel" aria-labelledby="workspace-tab-structure" hidden></section></div>
      <aside id="workspace-drawer" aria-labelledby="workspace-drawer-title" hidden><div class="drawer-heading"><h2 id="workspace-drawer-title"></h2><button id="workspace-drawer-close" aria-label="关闭侧栏">关闭</button></div><div id="drawer-sentence" hidden></div><div id="drawer-settings" hidden></div><div id="drawer-phone" hidden></div><div id="drawer-diagnostics" hidden></div><div id="drawer-source" hidden><p id="workspace-source-help"></p></div></aside>
    </div>`;
  const oldWorkspace = document.querySelector(".live-workspace");
  oldWorkspace.before(shell);
  const move = (host, ...nodes) => $(host).append(...nodes.filter(Boolean));
  const originalStart = $("start-listening");
  const originalPause = $("pause-listening");
  const originalStop = $("stop-listening");
  const main = document.querySelector("main");
  move("workspace-destination", document.querySelector(".meeting-destination"));
  const sources = $("source-configuration");
  sources.append(document.querySelector('label[for="audio-source"]'), $("audio-source"), $("refresh-sources"), $("audio-permission"));
  move("prepare-start", originalStart);
  originalPause.hidden = true; originalStop.hidden = true;
  move("drawer-diagnostics", document.querySelector(".live-status-row"));
  $("live-elapsed").before(document.createTextNode("本段 "));
  $("live-elapsed").title = "当前采集段时长；暂停续录仍属于同一会议，总录音时长以归档记录为准";
  move("workspace-notices", $("live-error"), $("stream-warning"), $("meeting-autosave-status"), $("meeting-save-status"));
  move("workspace-transcript", main, document.querySelector(".playback-bar"));
  const utterance = document.createElement("section"); utterance.id = "workspace-utterance";
  const utteranceTitle = document.createElement("strong"); utteranceTitle.textContent = "当前发言";
  utterance.append(utteranceTitle, $("partial")); main.querySelector(".panel-head").after(utterance);
  move("drawer-sentence", document.querySelector(".sentence-inspector"));
  const original = document.createElement("details"); original.id = "workspace-original";
  original.innerHTML = '<summary>原始识别与上下文</summary><p id="workspace-original-text"></p><div id="workspace-original-context"></div>';
  $("sentence-state").after(original);
  move("drawer-phone", $("pairing-panel")); $("pairing-panel").open = true;
  move("workspace-minutes", $("rolling-minutes"), document.querySelector(".summary-card"));
  document.querySelector(".summary-card").open = false;
  move("workspace-structure", $("live-outline"));
  move("drawer-diagnostics", $("analysis-backlog"), document.querySelector(".intelligence-strip"), $("auto-recheck-panel"), document.querySelector(".diagnostics"), document.querySelector("footer"));
  move("drawer-settings", $("session-setup"));
  $("session-setup").hidden = false;
  const profile = document.createElement("label"); profile.className = "setting-field"; profile.textContent = "阅读场景"; profile.append($("reading-profile"));
  $("meeting-guidance").querySelector("summary").after(profile);
  const sceneActions = document.createElement("div"); sceneActions.className = "session-actions";
  sceneActions.append($("scene-new"), $("scene-edit"), $("scene-delete"), $("scene-apply"));
  profile.after(sceneActions, $("scene-status"));
  $("meeting-guidance").querySelector("summary").textContent = "内容引导";
  $("meeting-guidance").open = true;
  const topicCard = document.querySelector(".topic-card"); topicCard.open = false;
  topicCard.querySelector("summary").textContent = "高级：话题管理";
  topicCard.querySelector('label[for="reading-profile"]').remove();
  move("drawer-settings", topicCard);
  const strength = document.createElement("label"); strength.className = "setting-field"; strength.textContent = "过滤强度（全文始终保留）";
  strength.append($("strength"), $("strength-value")); $("context-form").before(strength);
  const processing = document.createElement("details"); processing.id = "workspace-processing"; processing.open = true;
  const processingTitle = document.createElement("summary"); processingTitle.textContent = "处理与小结";
  processing.append(processingTitle, document.querySelector(".response-settings"));
  const apply = document.createElement("button"); apply.id = "workspace-apply-response"; apply.textContent = "应用处理与小结设置";
  const responseStatus = document.createElement("p"); responseStatus.id = "workspace-response-status"; responseStatus.setAttribute("role", "status");
  processing.append(apply, responseStatus); move("drawer-settings", processing);
  const globalSettings = document.createElement("button"); globalSettings.textContent = "打开服务设置：模型与在线服务";
  globalSettings.onclick = () => navigate("settings"); move("drawer-settings", globalSettings);
  const fileInput = $("audio-input"); fileInput.open = true;
  move("browser-input-host", $("btn-mic")); move("file-input-host", $("choose-audio"), fileInput);
  fileInput.querySelector("summary").hidden = true;
  move("subtitle-input-host", $("subtitle-input")); $("subtitle-input").open = true; $("subtitle-input").querySelector("summary").hidden = true;
  $("file-path").placeholder = "例如 fixtures/meeting.mp3，或电脑上的绝对路径";
  document.querySelector('label[for="file-path"]').textContent = "电脑上的录音路径";
  const taskStrip = document.querySelector(".recording-strip"); move("workspace-notices", taskStrip); taskStrip.append($("stop-audio"));
  const options = document.createElement("details"); options.className = "workspace-reading-options";
  const optionsTitle = document.createElement("summary"); optionsTitle.textContent = "阅读选项";
  const readingControls = document.querySelector(".reading-controls");
  const follow = $("follow-transcript"), latest = $("return-latest");
  readingControls.before(options); options.append(optionsTitle, readingControls, document.querySelector(".panel-head .reading-tabs"));
  document.querySelector(".panel-head").append(follow, latest);
  const correction = document.createElement("details"); correction.id = "workspace-correction";
  const correctionTitle = document.createElement("summary"); correctionTitle.textContent = "校对这句";
  correction.append(correctionTitle, document.querySelector('label[for="sentence-correction"]'), $("sentence-correction"), $("sentence-correction-save"), $("sentence-correction-status"));
  $("sentence-reanalyze").before(correction);
  const technical = document.createElement("details"); technical.id = "workspace-sentence-details";
  const technicalTitle = document.createElement("summary"); technicalTitle.textContent = "详细评分与处理依据";
  technical.append(technicalTitle, document.querySelector(".sentence-facts"), document.querySelector(".density-track"), document.querySelector(".analysis-evidence"), $("sentence-context"), $("sentence-timing"), $("sentence-reanalyze"));
  document.querySelector(".sentence-inspector").append(technical);
  move("workspace-more", $("compact-window"), $("export-notes"), $("edit-meeting-content"), $("start-tour"));
  $("compact-window").textContent = hasNativeCapability("meetingWindow") ? "会议小窗" : "精简阅读";
  $("compact-pin").hidden = !hasNativeCapability("meetingWindow");
  $("danmaku-click-through").hidden = !hasNativeCapability("meetingWindow");
  document.querySelectorAll(".compact-resize").forEach(node => { node.hidden = !hasNativeCapability("meetingWindow"); });
  const sizeHint = $("compact-font-size").parentElement.querySelector("span");
  if (sizeHint && !hasNativeCapability("meetingWindow")) sizeHint.textContent = "浏览器精简视图";
  move("drawer-settings", $("toggle-session-setup")); $("toggle-session-setup").hidden = true;
  // Keep the existing source/control nodes connected for their business handlers.
  oldWorkspace.hidden = true;
  document.querySelector("main > .right").hidden = true;
  document.querySelector(".live-reading-tabs").hidden = true;
  document.body.dataset.workspaceLayout = "focused";

  let drawer = null, drawerReturnFocus = null, input = "live", live = {state: "idle"};
  let paused = false, busyInput = false, archivedId = null, currentMeeting = null;
  let readyForNext = true, lastRun = null, touring = false;
  let currentInput = null, restoring = 0, stopping = false;
  let lastCapture = null;
  let micPending = false;
  const phaseNames = {starting: "准备中", listening: "正在录制", reconnecting: "恢复连接中", switching: "切换来源中", paused: "已暂停 · 可继续同一会议", stopping: "正在停止采集", processing: "正在处理尾句", saving: "正在保存", completed: "已归档", error: "录制或保存失败"};
  const drawerNames = {sentence: "句子详情", settings: "本场设置", phone: "连接手机副屏", diagnostics: "状态详情", source: "音源详情"};
  function tab(name, focus = false) {
    for (const button of shell.querySelectorAll("[data-workspace-tab]")) {
      const selected = button.dataset.workspaceTab === name;
      button.setAttribute("aria-selected", String(selected)); button.tabIndex = selected ? 0 : -1;
      $("workspace-" + button.dataset.workspaceTab).hidden = !selected;
      if (selected && focus) button.focus();
    }
    shell.dataset.tab = name;
  }
  function closeDrawer(restoreFocus = true) {
    drawer = null; $("workspace-drawer").hidden = true; shell.classList.remove("drawer-open");
    shell.querySelectorAll("[data-workspace-drawer]").forEach(button => button.setAttribute("aria-expanded", "false"));
    if (restoreFocus && drawerReturnFocus?.isConnected) drawerReturnFocus.focus({preventScroll: true});
    render();
  }
  function openDrawer(name, focus = true) {
    if (!drawer) drawerReturnFocus = document.activeElement;
    drawer = name;
    Object.keys(drawerNames).forEach(key => { $("drawer-" + key).hidden = key !== name; });
    $("workspace-drawer-title").textContent = drawerNames[name];
    $("workspace-drawer").hidden = false; shell.classList.add("drawer-open");
    if (name === "phone") $("pairing-panel").open = true;
    shell.querySelectorAll("[data-workspace-drawer]").forEach(button => button.setAttribute("aria-expanded", String(button.dataset.workspaceDrawer === name)));
    render();
    if (focus) $("workspace-drawer-close").focus({preventScroll: true});
  }
  function setInput(name) {
    input = name;
    for (const key of ["live", "file", "subtitle", "browser"]) $("input-" + key).hidden = key !== name;
    shell.querySelectorAll("[data-input]").forEach(button => button.setAttribute("aria-pressed", String(button.dataset.input === name)));
    $("other-inputs").open = false;
    $("preparation-title").textContent = name === "live" ? "开始一场记录" : {file: "处理已有录音", subtitle: "导入视频字幕", browser: "浏览器麦克风"}[name];
    render();
  }
  function summary() {
    const selected = id => $(id).selectedOptions?.[0]?.textContent || $(id).value;
    $("workspace-settings-summary").textContent = `${selected("reading-profile")} · ${selected("response-preset")} · 小结${selected("rolling-summary")} · ${selected("asr-engine")}　背景：${$("context-focus").value || "未填写（可选）"}`;
  }
  function render() {
    const browser = currentInput?.kind === "browser_microphone";
    const active = !browser && ["starting", "listening", "reconnecting", "switching", "stopping"].includes(live.state);
    const resumable = !browser && paused && live.state === "stopped" && live.ready !== false;
    const occupied = active || resumable || busyInput || !!currentMeeting?.in_progress || !!currentInput;
    const pendingStart = busyInput && !currentInput && !active && !resumable && !currentMeeting?.in_progress;
    const phase = browser ? currentInput.state : resumable ? "paused" : active ? live.state : currentInput?.state || (busyInput ? "starting" : "completed");
    $("workspace-preparation").hidden = occupied || !readyForNext;
    const preparing = !$("workspace-preparation").hidden;
    shell.dataset.preparing = String(preparing);
    $("workspace-content").hidden = !touring && (preparing || pendingStart);
    document.querySelector(".workspace-toolbar").hidden = !touring && (preparing || pendingStart);
    $("workspace-body").hidden = !touring && (preparing || pendingStart) && !drawer;
    $("workspace-session").hidden = !occupied;
    $("workspace-completed").hidden = !archivedId || occupied || readyForNext;
    $("workspace-meeting-name").textContent = (pendingStart ? $("meeting-name").value : currentMeeting?.name) || "当前会议";
    $("workspace-source-name").textContent = (browser || currentInput?.kind === "file" ? currentInput.name : live.device_name || live.name) || (busyInput ? "正在准备输入来源" : "声音来源待确认");
    $("workspace-phase").textContent = !browser && phase === "stopping" && live.capture_stopped ?
      (live.processing_phase === "saving" ? "正在保存本段" : "正在处理已录音频") : phaseNames[phase] || "正在处理已有材料";
    $("workspace-processing-status").textContent = describeLiveProgress(browser ? currentInput : live);
    if (currentInput?.error) { $("live-error").hidden = false; $("live-error").textContent = currentInput.error; }
    const seconds = Number(currentInput && currentInput.kind !== "live" ? currentInput.seconds || 0 : live.seconds || 0);
    $("workspace-elapsed").textContent = `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(Math.floor(seconds % 60)).padStart(2, "0")}`;
    const pause = $("workspace-pause"); pause.textContent = resumable ? "继续" : "暂停";
    pause.hidden = browser || currentInput?.kind === "file" || (busyInput && !active);
    pause.disabled = resumable ? originalStart.disabled : originalPause.disabled;
    const ending = stopping || ["starting", "stopping", "processing", "saving"].includes(phase);
    $("workspace-stop").disabled = ending || !occupied;
    $("workspace-stop").textContent = phase === "error" && browser ? "重试保存" : "结束并保存";
    $("workspace-cancel-input").hidden = !pendingStart;
    $("workspace-session-status").dataset.paused = String(resumable);
    for (const prefix of ["compact", "danmaku", "recording-quick"]) {
      const pauseButton = $(prefix + "-pause"), resumeButton = $(prefix + "-resume"), stopButton = $(prefix + "-stop");
      if (pauseButton) { pauseButton.hidden = pause.hidden; pauseButton.disabled = pause.disabled; }
      if (resumeButton) { resumeButton.hidden = pause.hidden; resumeButton.disabled = !resumable || pause.disabled; }
      if (stopButton) stopButton.disabled = $("workspace-stop").disabled;
    }
    $("recording-quick-controls").hidden = !occupied;
    $("recording-quick-status").textContent = $("workspace-phase").textContent + " · " + $("workspace-elapsed").textContent;
    const sourceInDrawer = active || resumable;
    $("workspace-source-help").textContent = browser ? "本场由最初启动的浏览器页面采集麦克风，可从任意电脑页面结束保存；此输入不支持暂停或切换音源。" : "录制中更换来源仍属于同一会议；实际设备以服务状态为准。";
    const settingsLocked = active || browser || currentInput?.kind === "file";
    for (const id of ["reading-profile", "response-preset", "response-budget", "rolling-summary", "workspace-apply-response"]) $(id).disabled = settingsLocked;
    if (browser) {
      $("workspace-response-status").textContent = "浏览器麦克风处理期间不可修改；结束并保存后应用。";
      $("workspace-response-status").dataset.captureLocked = "true";
    } else if ($("workspace-response-status").dataset.captureLocked) {
      $("workspace-response-status").textContent = ""; delete $("workspace-response-status").dataset.captureLocked;
    }
    $("audio-source").disabled = browser || currentInput?.kind === "file" || live.state === "stopping";
    const sourceHost = sourceInDrawer ? $("drawer-source") : $("input-live");
    const startHost = sourceInDrawer ? $("drawer-source") : $("prepare-start");
    if (sources.parentElement !== sourceHost) sourceHost.prepend(sources);
    if (originalStart.parentElement !== startHost) startHost.append(originalStart);
    originalStart.hidden = !sourceInDrawer && input !== "live";
    for (const id of ["btn-file", "btn-subtitle", "choose-audio"]) $(id).disabled = occupied;
    $("btn-mic").disabled = occupied;
    $("input-busy-notice").hidden = true;
    $("workspace-new").disabled = occupied;
    summary();
  }
  shell.querySelectorAll("[data-workspace-tab]").forEach(button => {
    button.onclick = () => tab(button.dataset.workspaceTab);
    button.onkeydown = event => {
      const names = ["transcript", "minutes", "structure"], index = names.indexOf(button.dataset.workspaceTab);
      const next = {ArrowRight: (index + 1) % 3, ArrowLeft: (index + 2) % 3, Home: 0, End: 2}[event.key];
      if (next !== undefined) { event.preventDefault(); tab(names[next], true); }
    };
  });
  shell.querySelectorAll("[data-workspace-drawer]").forEach(button => {
    button.setAttribute("aria-controls", "workspace-drawer"); button.setAttribute("aria-expanded", "false");
    button.onclick = () => drawer === button.dataset.workspaceDrawer ? closeDrawer() : openDrawer(button.dataset.workspaceDrawer);
  });
  shell.querySelectorAll("[data-input]").forEach(button => { button.onclick = () => setInput(button.dataset.input); });
  $("workspace-drawer-close").onclick = () => closeDrawer();
  shell.addEventListener("keydown", event => { if (event.key === "Escape" && drawer) { event.preventDefault(); closeDrawer(); } });
  $("workspace-pause").onclick = () => (paused ? originalStart : originalPause).click();
  async function stopCurrent() {
    if (stopping) return;
    stopping = true; render();
    try {
      const target = currentInput ? {meeting_id: currentInput.meeting_id, capture_id: currentInput.capture_id} : {meeting_id: currentMeeting?.id};
      const response = await fetch("/api/audio/stop", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(target)});
      const result = await response.json();
      if (!response.ok) throw Error(result.detail || "结束保存失败");
      if (result.input) acceptCapture(result.input);
      await restore();
    } catch (error) { $("live-error").hidden = false; $("live-error").textContent = error.message; }
    finally { stopping = false; render(); }
  }
  $("workspace-stop").onclick = stopCurrent;
  $("workspace-cancel-input").onclick = () => document.dispatchEvent(new CustomEvent("workspace-cancel-input"));
  for (const prefix of ["compact", "danmaku", "recording-quick"]) {
    const button = $(prefix + "-stop"); if (button) button.onclick = stopCurrent;
  }
  $("workspace-export").onclick = () => { if (archivedId) exportMeeting(archivedId, currentMeeting?.name || "会议记录"); };
  $("workspace-view-record").onclick = () => { if (archivedId) openMeeting(archivedId); };
  $("workspace-new").onclick = () => {
    readyForNext = true; setInput("live"); tab("transcript"); closeDrawer(false);
    $("meeting-name").value = ""; render(); $("meeting-name").focus();
  };
  document.addEventListener("sentence-inspected", event => {
    if (event.detail.following) return;
    tab("transcript"); openDrawer("sentence", false);
  });
  document.addEventListener("workspace-open", event => {
    if (event.detail.tab) tab(event.detail.tab);
    if (event.detail.drawer) openDrawer(event.detail.drawer, event.detail.focus !== false);
    if (event.detail.correction) $("workspace-correction").open = true;
  });
  document.addEventListener("live-ui-state", event => {
    live = event.detail.status; paused = event.detail.paused;
    if (["starting", "listening", "switching"].includes(live.state) || paused) readyForNext = false;
    render();
  });
  document.addEventListener("workspace-input", event => {
    micPending = event.detail.busy;
    busyInput = event.detail.busy;
    if (busyInput) { archivedId = null; readyForNext = false; }
    else if (!currentInput && !currentMeeting?.in_progress) readyForNext = true;
    render();
  });
  shell.addEventListener("change", summary);
  document.addEventListener("workspace-navigate", event => {
    if (event.detail !== "live") closeDrawer(false);
    const actions = [$("compact-window"), $("export-notes"), $("edit-meeting-content"), $("start-tour")];
    (event.detail === "live" ? $("workspace-more") : document.querySelector("#app > header")).append(...actions);
  });
  document.addEventListener("workspace-tour-step", event => {
    touring = true;
    tab(event.detail.tab || "transcript");
    if (event.detail.drawer) openDrawer(event.detail.drawer, false); else closeDrawer(false);
    if (event.detail.drawer === "source") { $("drawer-source").prepend(sources); $("drawer-source").append(originalStart); }
    $("workspace-correction").open = !!event.detail.correction;
    $("workspace-more").open = !!event.detail.more;
  });
  document.addEventListener("workspace-tour-close", () => { touring = false; closeDrawer(false); $("workspace-more").open = false; render(); });
  function sync(settings) {
    restore().catch(() => {});
    summary();
  }
  async function restore() {
    const ticket = ++restoring;
    const response = await fetch("/api/mobile/snapshot", {cache: "no-store"});
    if (!response.ok) return;
    const snapshot = await response.json();
    if (ticket !== restoring) return;
    if (snapshot.meeting?.id && snapshot.meeting.id !== currentMeeting?.id) {
      $("meeting-save-status").hidden = true; $("meeting-autosave-status").hidden = true;
      document.dispatchEvent(new CustomEvent("workspace-meeting", {detail: snapshot.meeting.id}));
    }
    const keepPreparing = readyForNext && currentMeeting?.id === snapshot.meeting?.id && !currentMeeting?.in_progress;
    currentMeeting = snapshot.meeting;
    currentInput = snapshot.input || null;
    if (currentInput?.capture_id === lastCapture?.capture_id && (lastCapture?.revision || 0) > (currentInput?.revision || 0)) currentInput = lastCapture;
    if (currentInput?.kind === "browser_microphone") micPending = false;
    busyInput = micPending;
    paused = !!snapshot.meeting?.paused;
    if (snapshot.meeting?.in_progress) readyForNext = false;
    document.dispatchEvent(new CustomEvent("workspace-capture", {detail: currentInput}));
    if (snapshot.meeting?.ended_at && snapshot.saved?.ended) {
      archivedId = snapshot.meeting.id;
      if (!keepPreparing && !micPending) readyForNext = false;
    }
    else {
      archivedId = null;
    }
    render();
  }
  function event(value) {
    if (value.type === "input_status") {
      acceptCapture(value);
      return;
    }
    if (value.type === "file_started" || (value.type === "live_audio" && value.run_id && value.run_id !== lastRun)) {
      lastRun = value.run_id;
      if (value.type === "file_started") { busyInput = true; readyForNext = false; archivedId = null; closeDrawer(false); tab("transcript"); }
      restore().catch(() => {});
    }
    if (value.type === "transcript" && value.meeting_id && value.meeting_id !== currentMeeting?.id) restore().catch(() => {});
    if (["file_done", "audio_error"].includes(value.type)) busyInput = false;
    if (value.type === "meeting_saved" && currentMeeting?.id === value.id) restore().catch(() => {});
    render();
  }
  function acceptCapture(value) {
    if (value.capture_id === lastCapture?.capture_id && (value.revision || 0) < (lastCapture.revision || 0)) return;
    lastCapture = value;
    document.dispatchEvent(new CustomEvent("workspace-capture", {detail: value}));
    if (value.capture_id === currentInput?.capture_id && value.meeting_id === currentMeeting?.id) {
      currentInput = value; render();
    }
    if (value.meeting_id !== currentMeeting?.id || ["completed", "error"].includes(value.state) || !currentInput) restore().catch(() => {});
  }
  restore().catch(() => {}); render();
  async function beforeInput() {
    const response = await fetch("/api/mobile/snapshot", {cache: "no-store"});
    if (!response.ok) throw Error("无法确认当前会议，请先恢复连接。");
    const snapshot = await response.json();
    if (snapshot.meeting?.in_progress || snapshot.meeting?.paused || busyInput) {
      throw Error("当前会议尚未结束。请先停止并完成保存，再开始其他输入。");
    }
  }
  return {tab, openDrawer, closeDrawer, sync, event, render, beforeInput, restore, meetingId: () => currentMeeting?.id};
}
