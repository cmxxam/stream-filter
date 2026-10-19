// 主界面：SSE 消费决策/摘要/状态事件，麦克风走 WebSocket 推 PCM
import { textPrompt } from "./text-prompt.js";
import { createSourceView } from "./summary-sources.js";
import { createTranscriptView } from "./transcript-view.js?v=unified-input-5";
import { createFulltextView } from "./fulltext-view.js?v=unified-input-5";
import { createLiveAudio } from "./live-audio.js?v=unified-input-5";
import { createLiveLayout } from "./live-layout.js?v=unified-input-5";
import { renderVerbatim } from "./verbatim-view.js";
import { createHelpView } from "./help-view.js?v=pairing-connection-1";
import { createPairingConnection } from "./pairing-connection.js?v=pairing-connection-1";
import { createMeetingMap } from "./meeting-map.js";
import { createMeetingTerms } from "./meeting-terms.js";
import { createMeetingQuality } from "./meeting-quality.js";
import { applyRecognitionContext, syncRecognitionContext } from "./recognition-context.js?v=mobile-controls-3";
import { createAudioRecheck } from "./audio-recheck.js";
import { createRecheckQueue } from "./recheck-queue.js";
import { createContentWorkspace, hasContentDrafts } from "./content-editor.js";
import { createLiveWorkspace } from "./live-workspace.js?v=unified-input-5";
import { createRollingMinutes, rollingStructure } from "./rolling-minutes.js";
import { createTutorialOverlay, tutorialDone } from "./tutorial-overlay.js?v=unified-input-5";
import { createThemePicker, initThemeLink } from "./theme-switcher.js";
import { initThemeFx } from "./theme-fx.js";
import { createOnlineServices } from "./online-services.js";
import { hasNativeCapability, postNativeMessage } from "./platforms/bridge.js";
(function () {
  const $ = (id) => document.getElementById(id);
  const helpView = createHelpView();
  const pairingConnection = createPairingConnection({openHelp: () => navigate("help", "手机")});
  createOnlineServices();
  initThemeLink();
  initThemeFx();
  createThemePicker($("theme-cards"), $("theme-status"));
  const contentWorkspace = createContentWorkspace($("content-page"), {navigate,
    changed: (id, structure) => { if (structure && (!latestMapMeeting || latestMapMeeting === id)) mapView.render(structure); }
  });
  $("edit-meeting-content").onclick = () => {
    const current = document.body.dataset.page === "content" ? contentWorkspace.current() :
      document.body.dataset.page === "meeting" && selectedMeeting ? {id: selectedMeeting, password: meetingPasswords[selectedMeeting] || ""} : null;
    return contentWorkspace.open(current?.id || null, current?.password || "");
  };
  $("meeting-guidance").append($("context-form"), $("rule-panel"));
  $("model-panel").open = true;
  $("settings-page").append($("model-panel"));
  const serviceSettings = document.querySelector(".service-settings");
  serviceSettings.append($("api-key-input").parentElement, $("api-key-status"),
    $("quality-toggle").parentElement, $("quality-status"), $("quality-report"), $("context-suggestion"));
  const liveLayout = createLiveLayout({navigate, openMeeting: id => openMeeting(id),
    exportMeeting: (id, name) => exportNotes({id, name, password: meetingPasswords[id] || ""})});
  function navigate(page, helpQuery = "") {
    if (page === "structure" && document.body.dataset.page === "live") { liveLayout.tab("structure"); return; }
    document.body.dataset.page = page;
    $("library-page").hidden = !["library", "meeting"].includes(page);
    $("settings-page").hidden = page !== "settings";
    $("help-page").hidden = page !== "help";
    $("structure-page").hidden = page !== "structure";
    $("content-page").hidden = page !== "content";
    if (page === "help") helpView.open(helpQuery);
    document.dispatchEvent(new CustomEvent("workspace-navigate", {detail: page}));
    document.querySelectorAll(".workspace-nav [data-page]").forEach(button => {
      button.setAttribute("aria-pressed", String(button.dataset.page === page || (page === "meeting" && button.dataset.page === "library")));
    });
  }
  document.querySelectorAll(".workspace-nav [data-page]").forEach(button => button.addEventListener("click", () => navigate(button.dataset.page)));
  navigate("live");
  const liveWorkspace = createLiveWorkspace({navigate, locate: (sourceId, sessionId) => {
    navigate("live"); $("view-sentences").click(); fulltext.locateSource(sourceId, sessionId);
  }});
  const tutorial = createTutorialOverlay();
  $("start-tour").addEventListener("click", () => tutorial.open());
  $("help-tour").addEventListener("click", () => tutorial.open());
  // 自动化环境不自动弹出首启教程，避免遮罩挡住指针事件
  if (!tutorialDone() && !navigator.webdriver) setTimeout(() => tutorial.open(), 400);
  window.importAudioPath = async path => {
    navigate("live");
    try { await liveLayout.beforeInput(); await applyRecognitionContext(); }
    catch (error) { audioStatus(error.message); return; }
    const response = await fetch("/api/file", {method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({path, topic: $("recording-topic").value, name: $("meeting-name").value.trim()})});
    if (!response.ok) { audioStatus((await response.json()).detail); return; }
    audioStatus("正在转写录音，完成后保存到所选文件夹");
  };
  const transcript = $("transcript");
  const transcriptView = createTranscriptView(transcript);
  const fulltext = createFulltextView(transcript, transcriptView, onDecision);
  const recheckQueue = createRecheckQueue($("auto-recheck-panel"), {
    comparison: report => fulltext.comparison(report),
    locate: async (sourceId, sessionId, job) => {
      if (job.restored) { await openMeeting(job.meeting_id, sourceId); return; }
      navigate("live");
      $("view-sentences").click();
      await fulltext.restore();
      fulltext.locateSource(sourceId, sessionId);
    }
  });
  recheckQueue.restore();
  let latestMapMeeting = null;
  const mapView = createMeetingMap($("live-meeting-map"), {
    edit: () => contentWorkspace.open(latestMapMeeting, "", "structure"),
    generate: async ({replaceManual = false} = {}) => {
      const response = await fetch("/api/structure", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({replace_manual: replaceManual})});
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || "生成失败，请检查服务设置");
      return result;
    },
    locate: async sourceId => {
      const response = await fetch("/api/transcript");
      const state = await response.json();
      const source = state.sentences.find(sentence => sentence.source_id === sourceId);
      const decision = source?.decisions?.at(-1);
      if (decision) { navigate("live"); transcriptView.locate(decision.session_id, decision.seq); }
      else if (latestMapMeeting) await openMeeting(latestMapMeeting);
    }
  });
  $("open-live-map").onclick = () => {
    navigate("live"); liveLayout.tab("structure"); $("live-outline-nodes").hidden = false;
    $("live-outline").scrollIntoView({block: "nearest"});
  };
  const liveAudio = createLiveAudio();
  $("workspace-apply-response").onclick = async () => {
    const status = $("workspace-response-status");
    try { await liveAudio.applyResponse(); status.textContent = "处理与小结设置已生效。"; liveLayout.render(); }
    catch (error) { status.textContent = error.message; }
  };
  liveAudio.restore().then(async () => {
    const response = await fetch("/api/mobile/settings", {cache:"no-store"});
    if (!response.ok) return;
    const settings = await response.json();
    syncRecognitionContext(settings);
    liveLayout.sync(settings);
    await liveAudio.syncSettings(settings);
  }).catch(() => { $("context-status").textContent = "读取服务状态失败，请重新连接。"; });
  document.addEventListener("live-started", () => { document.body.classList.remove("has-file-audio"); fulltext.live(); });
  const decisionLog = $("decision-log");
  const displayedDecisionVersions = new Map();
  const partial = $("partial");
  const summary = $("summary");
  summary.addEventListener("source-locate", (event) => {
    transcriptView.locate(event.detail.sessionId, event.detail.seq);
  });
  const conn = $("conn");
  let currentTopic = "";
  const kept = $("kept");
  document.addEventListener("workspace-meeting", event => {
    fulltext.setMeeting(event.detail);
    displayedDecisionVersions.clear(); kept.replaceChildren(); decisionLog.replaceChildren();
    partial.textContent = ""; summary.textContent = "等待本场摘要…";
    fulltext.restore().catch(() => { $("reading-notice").textContent = "读取本场原文失败，请重新连接。"; });
  });
  function audioStatus(text) {
    $("audio-status").textContent = text;
    $("workspace-input-status").textContent = text;
  }
  function renderBacklog(state) {
    if (state.error) {
      $("analysis-backlog").textContent = "分析已停止：" + state.error + "；已确认原文保留。";
      return;
    }
    $("analysis-backlog").textContent = (state.processing ? "正在分析 · " : "") +
      (state.pending ? "等待 " + state.pending + " 个片段 · 最早等待 " + (state.oldest_wait_ms / 1000).toFixed(1) + " 秒" : "暂无待分析内容");
  }
  let ruleVersion = 1;
  let editingRule = null;
  function renderRules(state) {
    if (state.analysis_backlog) renderBacklog(state.analysis_backlog);
    ruleVersion = state.context_version ?? state.version;
    $("rule-count").textContent = state.rules.length + " 条";
    $("reading-profile").value = state.profile || "meeting";
    $("rule-list").replaceChildren();
    const names = {topic: "相关性", density: "内容价值", action: "明确待办"};
    for (const rule of state.rules) {
      const row = document.createElement("div");
      row.className = "judgment-rule";
      const text = document.createElement("span");
      text.textContent = names[rule.dimension] + " · " + rule.text;
      const edit = document.createElement("button");
      edit.type = "button"; edit.textContent = "编辑";
      edit.onclick = () => {
        editingRule = rule.id;
        $("rule-dimension").value = rule.dimension;
        $("rule-text").value = rule.text;
        $("rule-save").textContent = "保存规则";
        $("rule-cancel").hidden = false;
      };
      const remove = document.createElement("button");
      remove.type = "button"; remove.textContent = "删除";
      remove.onclick = async () => {
        const response = await fetch("/api/context/rules/" + rule.id + "?context_version=" + ruleVersion, {
          method: "DELETE", headers: {"Content-Type": "application/json"}, body: "{}"
        });
        const result = await response.json();
        if (!response.ok) { $("rule-status").textContent = result.detail; return; }
        renderRules(result);
      };
      row.append(text, edit, remove); $("rule-list").append(row);
    }
  }
  function resetRuleEditor() {
    editingRule = null; $("rule-text").value = "";
    $("rule-save").textContent = "添加规则"; $("rule-cancel").hidden = true;
  }
  $("rule-cancel").onclick = resetRuleEditor;
  $("rule-form").onsubmit = async event => {
    event.preventDefault();
    const response = await fetch("/api/context/rules" + (editingRule ? "/" + editingRule : ""), {
      method: editingRule ? "PUT" : "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({dimension: $("rule-dimension").value, text: $("rule-text").value, context_version: ruleVersion})
    });
    const result = await response.json();
    if (!response.ok) { $("rule-status").textContent = result.detail; return; }
    renderRules(result); resetRuleEditor();
    $("rule-status").textContent = "已保存到场景 " + result.context_version + "；后续判断采用此规则。";
  };
  function timeLabel(seconds) {
    return Math.floor(seconds / 60) + ":" + String(Math.floor(seconds % 60)).padStart(2, "0");
  }
  $("choose-audio").hidden = !hasNativeCapability("openAudio");
  $("choose-audio").addEventListener("click", () => postNativeMessage("openAudio", {}));
  $("export-notes").addEventListener("click", () => exportNotes());
  async function exportNotes(target = null) {
    if (hasContentDrafts() && !confirm("有尚未保存的草稿。导出当前已保存内容吗？")) return;
    const current = target || (document.body.dataset.page === "content" ? contentWorkspace.current() :
      document.body.dataset.page === "meeting" && selectedMeeting ? {id: selectedMeeting, password: meetingPasswords[selectedMeeting] || "", name: "会议记录"} :
      document.body.dataset.page === "live" && liveLayout.meetingId() ? {id: liveLayout.meetingId(), password: "", name: $("workspace-meeting-name").textContent} : null);
    const response = current ? await fetch("/api/meetings/" + encodeURIComponent(current.id) + "/export", {
      method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({password: current.password})}) : await fetch("/api/export");
    if (!response.ok) { alert((await response.json()).detail || "导出失败"); return; }
    const markdown = await response.text(), filename = (current?.name || "声页会议记录") + ".md";
    if (!postNativeMessage("exportNotes", {markdown, filename})) {
      const url = URL.createObjectURL(new Blob([markdown], {type: "text/markdown;charset=utf-8"}));
      const link = document.createElement("a");
      link.href = url;
      link.download = filename;
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    }
  }
  $("stop-audio").addEventListener("click", async () => {
    audioStatus("正在停止，等待当前识别完成…");
    const response = await fetch("/api/audio/stop", {method: "POST", headers: {"Content-Type": "application/json"}, body: "{}"});
    if (!response.ok) throw Error(await response.text());
    audioStatus("已停止接收新内容，等待归档状态；已确认原文保留。");
  });
  for (const name of ["kept", "summary"]) {
    $("show-" + name).addEventListener("click", () => {
      kept.hidden = name !== "kept";
      summary.hidden = name !== "summary";
      $("show-kept").setAttribute("aria-pressed", String(name === "kept"));
      $("show-summary").setAttribute("aria-pressed", String(name === "summary"));
    });
  }
  $("reading-profile").addEventListener("change", async (event) => {
    const response = await fetch("/api/profile", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({profile: event.target.value})});
    if (!response.ok) { audioStatus((await response.json()).detail); return; }
    audioStatus("阅读场景已更新，随后处理的内容使用新话题");
  });

  $("btn-subtitle").addEventListener("click", async () => {
    const url = $("subtitle-url").value.trim();
    if (!url) { audioStatus("请先粘贴视频链接"); return; }
    try { await liveLayout.beforeInput(); await applyRecognitionContext(); }
    catch (error) { audioStatus(error.message); return; }
    audioStatus("正在获取平台字幕…");
    const response = await fetch("/api/subtitle/import", {method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({url, topic: $("recording-topic").value, name: $("meeting-name").value.trim()})});
    const result = await response.json();
    if (!response.ok) { audioStatus(result.detail || "字幕导入失败"); return; }
    $("subtitle-url").value = "";
    audioStatus(`已取到 ${result.lines} 条字幕，正在逐句分析`);
  });

  $("context-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    try { await applyRecognitionContext(); }
    catch (error) { $("context-status").textContent = error.message; }
  });

  // 完整原稿使用已确认原文；识别中间结果只显示当前一份
  let verbatimView = false;
  const transcriptBox = $("transcript");
  for (const [name, value] of [["view-sentences", false], ["view-verbatim", true]]) {
    $(name).addEventListener("click", () => {
      verbatimView = value;
      $("view-sentences").setAttribute("aria-pressed", String(!value));
      $("view-verbatim").setAttribute("aria-pressed", String(value));
      if (value) { refreshTranscriptView(); } else { fulltext.restore(); }
    });
  }
  async function refreshTranscriptView() {
    const response = await fetch("/api/transcript");
    if (!response.ok) return;
    const data = await response.json();
    const currentSentences = data.sentences.filter(row => !data.meeting_id || row.meeting_id === data.meeting_id);
    renderVerbatim(transcriptBox, currentSentences, {onSelect: (sentence, decision) => {
      transcriptBox.dispatchEvent(new CustomEvent("sentence-locate", {detail: {sessionId: data.session_id, seq: decision?.seq}}));
    }});
    $("transcript-empty").hidden = currentSentences.length > 0;
    const pending = $("partial").textContent.replace("… ", "");
    if (pending) {
      const tail = document.createElement("span");
      tail.className = "verbatim-pending";
      tail.textContent = pending;
      transcriptBox.appendChild(tail);
    }
    transcriptBox.scrollTop = transcriptBox.scrollHeight;
  }
  let verbatimTimer = null;
  function scheduleVerbatim() {
    if (!verbatimView) return;
    clearTimeout(verbatimTimer);
    verbatimTimer = setTimeout(refreshTranscriptView, 800);
  }
  document.addEventListener("live-started", scheduleVerbatim);

  function fmtPct(x) { return Math.round(x * 100) + "%"; }

  function esc(text) {
    const div = document.createElement("span");
    div.textContent = text;
    return div.innerHTML;
  }

  // ---------- SSE ----------
  const source = new EventSource("/events");
  source.onopen = () => {
    conn.textContent = "已连接"; conn.className = "conn ok";
    fulltext.restore();
    liveAudio.restore();
    liveLayout.restore().catch(() => {});
    recheckQueue.restore();
    fetch("/api/state").then(response => response.json()).then(renderRules);
  };
  source.onerror = async () => {
    conn.textContent = "连接断开，重试中…";
    conn.className = "conn err";
    const response = await fetch("/api/pairing/status");
    if (response.ok) {
      const state = await response.json();
      if (!state.local && !state.paired) requirePairing();
    }
  };
  source.onmessage = (msg) => {
    const event = JSON.parse(msg.data);
    handle(event);
  };

  function handle(event) {
    if (event.type.startsWith("meeting_") && event.id && liveLayout.meetingId() &&
        event.id !== liveLayout.meetingId() && document.body.dataset.page === "live") {
      if (event.type === "meeting_saved") loadMeetings();
      return;
    }
    liveWorkspace.event(event);
    switch (event.type) {
      case "analysis_backlog":
        renderBacklog(event);
        break;
      case "analysis_error":
        $("analysis-backlog").textContent = "分析已停止：" + event.error + "；已确认原文保留。";
        break;
      case "live_audio":
        liveAudio.update(event);
        break;
      case "pairing_required":
        requirePairing();
        break;
      case "stream_gap":
        displayedDecisionVersions.clear();
        fulltext.restore();
        decisionLog.replaceChildren();
        kept.replaceChildren();
        partial.textContent = "";
        summary.textContent = "等待摘要更新…";
        $("latency").textContent = "— ms";
        $("reduction").textContent = "—";
        $("stream-warning").hidden = false;
        $("stream-warning").textContent =
          "正在从本机会话恢复完整原文，逐句判断可继续查看。";
        break;
      case "transcript":
        partial.textContent = "";
        fulltext.add(event);
        scheduleVerbatim();
        break;
      case "partial":
        partial.textContent = event.text ? "… " + event.text : "";
        if (event.preview_id) fulltext.preview(event);
        scheduleVerbatim();
        break;
      case "preview_decision":
        fulltext.preview(event);
        break;
      case "decision":
        onDecision(event);
        break;
      case "summary":
        onSummary(event);
        break;
      case "summary_error":
        summary.innerHTML = '<span class="error">摘要不可用：' + esc(event.error) + "</span>";
        $("meeting-save-progress").hidden = true;
        $("meeting-save-message").textContent = "录音与原稿已保留；总结生成失败：" + event.error;
        break;
      case "meeting_quality_progress": {
        const panel = document.querySelector(".meeting-quality");
        if (panel?.dataset.meetingId === event.id) {
          panel.querySelector(".quality-progress").textContent = `逐句检查 ${event.completed} / ${event.total}，已完成的结果已保存。`;
        }
        $("meeting-save-progress").hidden = false;
        $("meeting-save-progress").max = Math.max(1, event.total);
        $("meeting-save-progress").value = event.completed;
        $("meeting-save-message").textContent = `原稿核验 ${event.completed} / ${event.total}，录音与原稿已保存。`;
        break;
      }
      case "strength":
        $("strength").value = event.strength;
        $("strength-value").textContent = event.strength;
        break;
      case "topics":
        topicsCache = event.topics;
        renderTopics();
        break;
      case "topic_switch":
        flashTopic(event.to);
        break;
      case "file_done":
        conn.textContent = "文件转写完成";
        audioStatus("处理完成，可以阅读或导出全部记录");
        $("reading-profile").disabled = false;
        break;
      case "file_started":
        document.body.classList.add("has-file-audio");
        fulltext.media(event.media_id);
        $("audio-name").textContent = event.name;
        $("audio-progress").removeAttribute("value");
        $("audio-time").textContent = "正在识别";
        $("reading-profile").disabled = true;
        audioStatus("正在识别录音，首段内容处理后会出现");
        break;
      case "file_progress":
        $("audio-progress").value = event.processed / event.duration;
        $("audio-time").textContent = timeLabel(event.processed) + " / " + timeLabel(event.duration);
        audioStatus("已处理 " + event.stats.segments + " 个片段，过滤 " + event.stats.filtered + " 个");
        break;
      case "audio_stopped":
        conn.textContent = "音频转写已停止";
        $("reading-profile").disabled = false;
        audioStatus("已停止，已识别内容可以导出");
        break;
      case "audio_error":
        conn.textContent = "音频处理失败：" + event.error;
        conn.className = "conn err";
        $("reading-profile").disabled = false;
        audioStatus("处理失败：" + event.error);
        break;
      case "meeting_checkpoint": {
        const status = $("meeting-autosave-status");
        status.hidden = false; status.classList.remove("error");
        status.textContent = "当前记录已自动保存 " + event.sentences + " 句 · " + new Date(event.saved_at).toLocaleTimeString();
        break;
      }
      case "meeting_checkpoint_error": {
        const status = $("meeting-autosave-status");
        status.hidden = false; status.classList.add("error");
        status.textContent = "自动保存失败：" + event.error;
        break;
      }
      case "quality":
        renderQuality(event);
        break;
      case "audio_recheck":
        fulltext.comparison(event.result);
        break;
      case "audio_recheck_queue":
        recheckQueue.render(event);
        break;
      case "quality_progress":
        $("live-quality-status").textContent = `正在结合前文复核 ${event.source_ids.length} 条原句 · 已调用 ${event.calls} 次`;
        break;
      case "transcript_revision":
        fulltext.revise(event);
        scheduleVerbatim();
        break;
      case "mobile_settings_changed":
        fetch("/api/mobile/settings", {cache:"no-store"}).then(r => r.ok ? r.json() : null).then(settings => {
          if (!settings) return;
          syncRecognitionContext(settings);
          liveLayout.sync(settings);
          $("strength").value = settings.strength;
          $("strength-value").textContent = settings.strength;
          $("reading-profile").value = settings.profile;
          liveAudio.syncSettings(settings);
        }).catch(() => { $("context-status").textContent = "同步未完成，请重新读取服务状态。"; });
        break;
      case "context_version":
        renderRules(event.context);
        $("context-status").textContent = "场景 " + event.context.version + " 已生效；历史判断保留其场景版本。";
        break;
      case "summary_invalidated":
        $("sentence-correction-status").textContent = "原稿已更新，已有总结需重新生成。";
        break;
      case "quality_error":
        $("quality-status").textContent = "校对失败：" + event.error;
        $("live-quality-status").textContent = "语段复核失败：" + event.error;
        break;
      case "asr_uncertain":
        $("stream-warning").hidden = false;
        $("stream-warning").textContent = "有识别结果需要回听确认；原文与初步分析均可查看，音频已保留。";
        break;
      case "meeting_structure_progress":
      case "meeting_structure_error":
        mapView.progress(event);
        $("meeting-save-status").hidden = false;
        $("meeting-save-progress").hidden = Boolean(event.error);
        $("meeting-save-message").textContent = event.error ? "原稿已保存，结构图生成失败：" + event.error : event.phase === "organizing" ? "原稿与总结已保存，正在整理整场主题…" : `原稿与总结已保存，正在生成结构图 ${event.completed + 1}/${event.total}…`;
        break;
      case "meeting_structure":
        latestMapMeeting = event.id;
        mapView.render(event.structure);
        $("meeting-save-progress").hidden = true;
        $("meeting-save-message").textContent = "录音、全文、总结与内容结构图已保存。";
        if (selectedMeeting === event.id && document.body.dataset.page === "meeting" && !hasContentDrafts()
            && !meetingDetail.contains(document.activeElement)) openMeeting(event.id);
        break;
      case "meeting_completion_error":
        $("meeting-save-status").hidden = false;
        $("meeting-save-progress").hidden = true;
        $("meeting-save-message").textContent = "录音与原稿已保存，后续处理失败：" + event.error;
        break;
      case "context_suggestion":
        renderSuggestion(event);
        break;
      case "meeting_saved":
      case "meeting_summary":
        $("meeting-save-status").hidden = false;
        $("meeting-save-progress").hidden = true;
        $("meeting-save-message").textContent = event.type === "meeting_saved" ? "录音与完整原稿已保存。总结另外生成，不影响查看。" : "会议总结已保存。";
        loadMeetings();
        if (event.type === "meeting_saved") document.dispatchEvent(new CustomEvent("meeting-saved"));
        if (selectedMeeting === event.id && document.body.dataset.page === "meeting" && !hasContentDrafts()
            && !meetingDetail.contains(document.activeElement)) openMeeting(event.id);
        break;
      case "meeting_save_progress":
      case "meeting_summary_progress":
        $("meeting-save-status").hidden = false;
        $("meeting-save-progress").hidden = false;
        $("meeting-save-message").textContent = event.type === "meeting_save_progress" ? "正在归档录音与完整原稿…" : event.phase === "auditing" ? "原稿已保存，正在通读整场并复核否定、纠正与最终结论…" : event.state === "reviewing" ? "录音与全文已保存，正在完成剩余语段复核…" : "原稿与录音已保存，正在生成会议总结…";
        if (event.total) {
          $("meeting-save-progress").max = event.total;
          $("meeting-save-progress").value = event.completed;
          $("meeting-save-message").textContent += ` ${event.completed}/${event.total}`;
        } else $("meeting-save-progress").removeAttribute("value");
        break;
    }
    liveLayout.event(event);
  }

  // ---------- 识别引擎 / 模型 / 词义校对 ----------
  const modelList = $("model-list");
  let engineBusy = false;

  async function loadEngine() {
    const response = await fetch("/api/asr/engine");
    if (!response.ok) return;
    const state = await response.json();
    $("asr-engine").value = state.engine;
    if (state.engine === "zipformer") {
      $("engine-hint").textContent = "实时逐句识别与Laya分析持续更新；录音校订和总结在后台独立处理。";
      return;
    }
    if (state.enhanced_recheck?.installed && state.enhanced_recheck.enabled) {
      $("engine-hint").textContent = "增强录音对照已可用，疑似错误复查时加入独立模型；实时识别继续使用轻量模型。";
    }
  }

  // 辅助组件不参与识别引擎切换；服务端未提供 role 时按 id 归类
  const AUXILIARY_NOTES = {campplus: "逐句标注说话人，下载后重启服务启用"};
  const MODEL_ZONES = [
    {role: "engine", title: "识别与决策模型", hint: "桌面包已包含 Laya；首次使用请下载一种语音识别模型，并在上方切换处选用。"},
    {role: "auxiliary", title: "辅助组件", hint: "无需切换识别引擎，启用方式见组件说明。"},
  ];

  async function loadModels() {
    const response = await fetch("/api/models");
    if (!response.ok) return;
    const data = await response.json();
    $("model-download-location").textContent = data.download_directory
      ? `模型下载位置：${data.download_directory}` : "";
    modelList.replaceChildren();
    const groups = {engine: [], auxiliary: []};
    for (const item of data.models) {
      const role = item.role || (AUXILIARY_NOTES[item.id] ? "auxiliary" : "engine");
      if (groups[role]) groups[role].push(item);
    }
    for (const zone of MODEL_ZONES) {
      const items = groups[zone.role];
      if (!items.length) continue;
      const section = document.createElement("div");
      section.className = "model-zone";
      const heading = document.createElement("h4");
      heading.textContent = zone.title;
      const hint = document.createElement("p");
      hint.className = "zone-hint";
      hint.textContent = zone.hint;
      section.append(heading, hint);
      for (const item of items) {
        const row = document.createElement("div");
        row.className = "model-row";
        const state = document.createElement("span");
        state.textContent = item.installed ? "已安装" : "未安装";
        const button = document.createElement("button");
        button.textContent = item.installed ? "已安装" : "下载";
        button.disabled = item.installed || data.progress.state === "downloading";
        button.addEventListener("click", () => downloadModel(item.id));
        const name = document.createElement("span");
        name.textContent = item.name;
        if (item.recommended) {
          const badge = document.createElement("span");
          badge.textContent = "推荐";
          badge.className = "model-recommended";
          badge.title = "根据本机芯片与内存推荐";
          name.append(badge);
        }
        row.append(name, state, button);
        if (zone.role === "auxiliary") {
          const note = document.createElement("span");
          note.className = "auxiliary-note";
          note.textContent = AUXILIARY_NOTES[item.id] || "下载后自动生效";
          row.appendChild(note);
        }
        section.appendChild(row);
      }
      modelList.appendChild(section);
    }
    const progress = data.progress;
    if (progress.state === "downloading" || progress.state === "done" || progress.state === "error") {
      const line = document.createElement("p");
      line.className = "panel-description";
      line.textContent = progress.state === "downloading"
        ? `正在下载 ${progress.model}：${progress.percent}%`
        : progress.state === "done"
          ? `${progress.model} 下载完成`
          : `下载失败：${progress.error}`;
      modelList.appendChild(line);
      if (progress.state === "downloading") setTimeout(loadModels, 1500);
    }
  }

  async function downloadModel(id) {
    const response = await fetch("/api/models", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({model: id})});
    if (!response.ok) { $("engine-hint").textContent = (await response.json()).detail; return; }
    $("engine-hint").textContent = "开始下载 " + id;
    loadModels();
  }

  $("apply-engine").addEventListener("click", async () => {
    if (engineBusy) return;
    engineBusy = true;
    const engine = $("asr-engine").value;
    const response = await fetch("/api/asr/engine", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({engine})});
    engineBusy = false;
    if (!response.ok) { $("engine-hint").textContent = (await response.json()).detail; return; }
    $("engine-hint").textContent = "已切换到 " + ((await response.json()).engine) + "，下次监听或导入生效";
  });

  async function loadQuality() {
    const response = await fetch("/api/quality");
    if (!response.ok) return;
    const state = await response.json();
    $("quality-toggle").checked = state.enabled;
    renderQuality(state);
  }
  $("review-now").onclick = async () => {
    $("review-now").disabled = true;
    $("live-quality-status").textContent = "正在结合当前目标与前文复核…";
    try {
      const response = await fetch("/api/quality/review", {method: "POST", headers: {"Content-Type": "application/json"}, body: "{}"});
      if (!response.headers.get("content-type")?.includes("application/json")) throw new Error("服务请求失败，本次复核未完成。可以重试或检查服务设置。");
      const result = await response.json();
      $("live-quality-status").textContent = response.ok ? (result.reviewed ? `已复核 ${result.reviewed} 条原句，更新 ${result.applied} 条判断` : "当前版本已复核或尚无新内容") : result.detail;
    } catch (error) { $("live-quality-status").textContent = error.message; }
    finally { $("review-now").disabled = false; }
  };
  fetch("/api/structure").then(response => response.json()).then(state => {
    $("auto-structure").checked = state.enabled;
    latestMapMeeting = state.meeting_id;
    if (state.structure) mapView.render(state.structure, state.stale);
  });
  $("auto-structure").onchange = async event => {
    await fetch("/api/structure/settings", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({enabled: event.target.checked})});
  };

  $("quality-toggle").addEventListener("change", async (event) => {
    const response = await fetch("/api/quality", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({enabled: event.target.checked})});
    if (!response.ok) {
      event.target.checked = false;
      $("quality-status").textContent = (await response.json()).detail;
      return;
    }
    loadQuality();
  });

  $("suggest-context").addEventListener("click", async () => {
    const response = await fetch("/api/context/suggest", {method: "POST", headers: {"Content-Type": "application/json"}, body: "{}"});
    if (!response.ok) { $("quality-status").textContent = (await response.json()).detail; return; }
    renderSuggestion(await response.json());
  });

  function renderQuality(state) {
    if (state.enabled !== undefined) {
      $("quality-status").textContent = state.enabled
        ? `已开启 · 已调用 ${state.calls} 次` + (state.error ? " · 上次错误：" + state.error : "")
        : state.available ? "未开启" : "在线复核未开启，可在此保存服务密钥";
      $("live-quality-status").textContent = state.enabled ?
        (state.state === "reviewing" ? "正在复核完整语段" : `自动复核已开启 · 已调用 ${state.calls} 次` + (state.applied !== undefined ? ` · 本次更新 ${state.applied} 条判断` : "")) : "本地分析运行中 · 在线语段复核未开启";
    }
    const report = $("quality-report");
    report.replaceChildren();
    report.hidden = !state.annotations?.length;
    if (state.annotations?.length) {
      report.hidden = false;
      for (const note of state.annotations.slice(-12)) {
        const line = document.createElement("div");
        line.className = "row";
        line.textContent = `#${note.source_id} ${note.original}${note.candidates.length ? " → " + note.candidates.join(" / ") : " · 需要回听"}（${note.status === "inferred" ? "有上下文依据的候选" : "待确认"}：${note.reason}）`;
        for (const candidate of note.candidates) {
          const remember = note.issue_type === "term" && note.original.length >= 2 && candidate.length >= 2 && candidate.length <= 32;
          const apply = document.createElement("button");
          apply.textContent = (remember ? "采纳并记住“" : "采纳“") + candidate + "”";
          apply.addEventListener("click", async () => {
            apply.disabled = true;
            const state = await (await fetch("/api/transcript")).json();
            const sentence = state.sentences.find(item => item.source_id === note.source_id);
            const current = sentence?.revised ?? sentence?.text;
            if (!current?.includes(note.original) || sentence.revision !== note.source_revision || state.context_version !== note.context_version) {
              $("quality-status").textContent = "原句已经变化，请在逐句校对中确认。";
              apply.disabled = false;
              return;
            }
            const response = await fetch("/api/transcript/" + note.source_id, {
              method: "PUT", headers: {"Content-Type": "application/json"},
              body: JSON.stringify({session_id: state.session_id,
                text: current.replace(note.original, candidate), expected_revision: sentence.revision || 0,
                ...(remember ? {term_original: note.original, term_canonical: candidate} : {})})
            });
            $("quality-status").textContent = response.ok ? (remember ? "候选已采纳，本场后续Qwen3识别与校对将使用该术语；原稿仍保留。" : "候选已采纳，原稿仍保留。") : (await response.json()).detail;
            apply.disabled = false;
          });
          line.appendChild(apply);
        }
        report.appendChild(line);
      }
    }
    if (state.context_suggestion) {
      $("context-suggestion").hidden = false;
      $("context-suggestion").textContent = "场景提示：" + state.context_suggestion;
    } else {
      $("context-suggestion").hidden = true;
      $("context-suggestion").textContent = "";
    }
  }

  function renderSuggestion(suggestion) {
    const panel = $("context-suggestion");
    panel.hidden = false;
    panel.replaceChildren();
    const text = document.createElement("p");
    text.textContent = "建议场景：" + (suggestion.focus || "（无）") +
      "；术语：" + (suggestion.terminology || "（无）");
    const apply = document.createElement("button");
    apply.textContent = "应用建议";
    apply.addEventListener("click", async () => {
      const response = await fetch("/api/context", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({focus: suggestion.focus || "", terminology: suggestion.terminology || ""})});
      $("quality-status").textContent = response.ok ? "建议已应用，后续判断使用新场景" : "应用失败：" + (await response.json()).detail;
    });
    panel.append(text, apply);
  }

  loadEngine();
  loadModels();
  loadQuality();

  // ---------- DeepSeek 密钥配置 ----------
  async function loadApiKeyStatus() {
    const response = await fetch("/api/settings");
    if (!response.ok) return;
    const state = await response.json();
    $("service-url").value = state.base_url || "https://api.deepseek.com";
    $("online-summary").checked = state.summary_ready;
    $("service-timeout").value = state.timeout_s;
    $("api-key-status").textContent = state.key_configured
      ? `已配置（${state.key_hint}）· 模型 ${state.model}`
      : "尚未配置。填入密钥后会议总结与词义校对立即可用。";
  }

  $("save-api-key").addEventListener("click", async () => {
    const key = $("api-key-input").value.trim();
    const response = await fetch("/api/settings/key", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({api_key: key, base_url: $("service-url").value.trim(), summary_enabled: $("online-summary").checked, timeout_s: Number($("service-timeout").value)})});
    if (!response.ok) { $("api-key-status").textContent = (await response.json()).detail; return; }
    $("api-key-input").value = "";
    $("api-key-status").textContent = "服务设置已保存。在线总结按开关生效，词义校对可独立开启。";
    loadQuality();
  });
  loadApiKeyStatus();
  $("save-api-key").textContent = "保存服务设置";
  $("test-service").addEventListener("click", async () => {
    $("service-test-result").textContent = "正在检查地址、凭据和模型可用性…";
    const response = await fetch("/api/settings/test", {method: "POST", headers: {"Content-Type": "application/json"}, body: "{}"});
    const result = await response.json();
    $("service-test-result").textContent = response.ok ? "地址、凭据与模型列表检查通过，可使用 DeepSeek 4.1-Flash。" : result.detail;
  });

  // ---------- 会议记录 ----------
  const meetingsList = $("meetings-list");
  const meetingDetail = $("meeting-detail");
  let meetingPasswords = {};
  let selectedMeeting = null;
  const expandedFolders = new Map();

  async function topicAction(topic, action) {
    const password = await textPrompt(action === "unlock" ? "输入文件夹密码：" : "设置文件夹密码（仅限制软件访问）：", "", {secret: true});
    if (!password) return;
    const response = await fetch(`/api/meetings/topics/${encodeURIComponent(topic.name)}/${action}`, {
      method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({password})
    });
    if (!response.ok) { alert((await response.json()).detail); return; }
    meetingPasswords = {};
    selectedMeeting = null;
    meetingDetail.hidden = true;
    if (document.body.dataset.page === "meeting") navigate("library");
    await loadMeetings();
  }

  function renderFolderTree(topics) {
    const tree = $("folder-tree");
    tree.replaceChildren();
    for (const topic of topics) {
      const branch = document.createElement("details");
      branch.className = "folder-branch";
      branch.open = expandedFolders.get(topic.name) ?? true;
      branch.addEventListener("toggle", () => expandedFolders.set(topic.name, branch.open));
      const head = document.createElement("summary");
      const name = document.createElement("span");
      name.className = "folder-name";
      name.textContent = (topic.locked ? "🔒 " : "▱ ") + topic.name;
      name.title = topic.name;
      const menu = document.createElement("button");
      menu.className = "folder-menu";
      menu.textContent = "⋯";
      menu.setAttribute("aria-label", topic.name + "文件夹操作");
      const actions = document.createElement("div");
      actions.className = "folder-actions";
      actions.hidden = true;
      menu.addEventListener("click", event => {
        event.preventDefault();
        branch.open = true;
        actions.hidden = !actions.hidden;
      });
      const record = document.createElement("button");
      record.textContent = "录制到此处";
      record.disabled = topic.locked;
      record.onclick = () => { $("recording-topic").value = topic.name; navigate("live"); };
      const lock = document.createElement("button");
      lock.textContent = topic.locked ? "解锁文件夹" : "锁定文件夹";
      lock.onclick = () => topicAction(topic, topic.locked ? "unlock" : "lock");
      const rename = document.createElement("button");
      rename.textContent = "重命名文件夹";
      rename.disabled = topic.locked;
      rename.onclick = async () => {
        const value = await textPrompt("文件夹名称：", topic.name);
        if (!value || value === topic.name) return;
        const response = await fetch(`/api/meetings/topics/${encodeURIComponent(topic.name)}`, {
          method: "PATCH", headers: {"Content-Type": "application/json"}, body: JSON.stringify({name: value})
        });
        if (!response.ok) { alert((await response.json()).detail); return; }
        await loadMeetings();
        if (selectedMeeting) await openMeeting(selectedMeeting);
      };
      actions.append(record, rename, lock);
      head.append(name, menu);
      branch.append(head, actions);
      branch.addEventListener("dragover", event => {
        if (!topic.locked && [...event.dataTransfer.types].includes("application/x-stream-filter-meeting")) event.preventDefault();
      });
      branch.addEventListener("drop", async event => {
        const id = event.dataTransfer.getData("application/x-stream-filter-meeting");
        if (!id || topic.locked) return;
        event.preventDefault();
        const response = await fetch(`/api/meetings/${encodeURIComponent(id)}`, {
          method: "PATCH", headers: {"Content-Type": "application/json"},
          body: JSON.stringify({topic: topic.name, password: meetingPasswords[id] || ""})
        });
        if (!response.ok) { alert((await response.json()).detail); return; }
        await loadMeetings();
        if (selectedMeeting === id) await openMeeting(id);
      });
      for (const meeting of topic.meetings) {
        const row = document.createElement("button");
        row.className = "tree-meeting";
        row.textContent = (meeting.locked ? "🔒 " : "") + meeting.name;
        row.title = meeting.name + " · " + (meeting.started_at || "").slice(0, 16).replace("T", " ");
        row.dataset.meetingId = meeting.id;
        row.setAttribute("aria-current", selectedMeeting === meeting.id ? "page" : "false");
        row.draggable = !meeting.locked;
        row.addEventListener("dragstart", event => event.dataTransfer.setData("application/x-stream-filter-meeting", meeting.id));
        row.onclick = () => openMeeting(meeting.id);
        branch.append(row);
      }
      if (!topic.meetings.length) {
        const empty = document.createElement("p");
        empty.className = "folder-empty";
        empty.textContent = topic.locked ? "解锁后查看会议" : "暂无会议";
        branch.append(empty);
      }
      tree.append(branch);
    }
  }

  async function loadMeetings() {
    const response = await fetch("/api/meetings");
    if (!response.ok) return;
    const data = await response.json();
    renderFolderTree(data.topics);
    $("library-location").textContent = "保存位置：" + data.root;
    $("open-library-folder").hidden = !hasNativeCapability("openFolder");
    $("open-library-folder").onclick = () => postNativeMessage("openFolder", {path: data.root});
    const selected = $("recording-topic").value;
    $("recording-topic").replaceChildren();
    const names = new Set(["未分类", ...data.topics.filter(topic => !topic.locked).map(topic => topic.name)]);
    for (const name of names) $("recording-topic").add(new Option(name, name));
    if (names.has(selected)) $("recording-topic").value = selected;
    meetingsList.replaceChildren();
    if (!data.topics.length) {
      const empty = document.createElement("p");
      empty.className = "panel-description";
      empty.textContent = "还没有会议。开始监听或导入录音后会自动生成会议记录。";
      meetingsList.appendChild(empty);
      return;
    }
    for (const topic of data.topics) {
      const group = document.createElement("details");
      group.className = "meeting-topic";
      group.open = true;
      const head = document.createElement("summary");
      head.textContent = "文件夹 " + topic.name + (topic.locked ? "（已锁定）" : "（" + topic.meetings.length + " 场会议）");
      group.appendChild(head);
      const topicLock = document.createElement("button");
      topicLock.textContent = topic.locked ? "解锁主题" : "锁定主题";
      topicLock.addEventListener("click", async () => {
        const password = await textPrompt(topic.locked ? "请输入主题密码：" : "设置主题密码（限制软件内访问，磁盘文件仍可直接读取）：", "", {secret: true});
        if (!password) return;
        const action = topic.locked ? "unlock" : "lock";
        const response = await fetch(`/api/meetings/topics/${encodeURIComponent(topic.name)}/${action}`, {
          method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({password})
        });
        if (!response.ok) { alert((await response.json()).detail); return; }
        meetingDetail.replaceChildren();
        meetingDetail.hidden = true;
        meetingPasswords = {};
        loadMeetings();
      });
      group.appendChild(topicLock);
      for (const meeting of topic.meetings) {
        const row = document.createElement("button");
        row.className = "meeting-row";
        const locked = meeting.locked ? "🔒 " : "";
        const when = (meeting.started_at || "").replace("T", " ").slice(5, 16);
        row.textContent = `${locked}${meeting.name} · ${when} · ${meeting.sentence_count} 句`;
        row.addEventListener("click", () => openMeeting(meeting.id));
        group.appendChild(row);
      }
      meetingsList.appendChild(group);
    }
  }

  async function openMeeting(id, sourceId = null) {
    const params = meetingPasswords[id] ? {password: meetingPasswords[id]} : {};
    const response = await fetch("/api/meetings/" + encodeURIComponent(id) + "?" + new URLSearchParams(params));
    if (response.status === 404) {
      const detail = (await response.json()).detail;
      if (detail.includes("密码")) {
        const password = await textPrompt("此会议已上锁，请输入密码：", "", {secret: true});
        if (!password) return;
        meetingPasswords[id] = password;
        return openMeeting(id, sourceId);
      }
      alert(detail);
      return;
    }
    if (!response.ok) return;
    const meeting = await response.json();
    selectedMeeting = id;
    navigate("meeting");
    document.querySelectorAll(".tree-meeting").forEach(row => row.setAttribute("aria-current", row.dataset.meetingId === id ? "page" : "false"));
    try { renderMeetingDetail(meeting, sourceId); }
    catch (error) { $("conn").textContent = "会议详情加载失败：" + error.message; throw error; }
  }

  function renderMeetingDetail(meeting, sourceId = null) {
    meetingDetail.hidden = false;
    meetingDetail.replaceChildren();
    const title = document.createElement("h3");
    title.textContent = meeting.meta.name + " · " + meeting.meta.topic;
    title.tabIndex = -1;
    const location = document.createElement("p");
    location.textContent = "文件夹：" + meeting.path;
    if (meeting.meta.recording_interrupted) {
      const notice = document.createElement("p"); notice.className = "content-warning";
      notice.textContent = "这场录制曾意外中断，原始录音已恢复。末尾约 " + meeting.meta.unconfirmed_audio_seconds + " 秒可能尚未确认文字，请结合录音核对。";
      meetingDetail.append(notice);
    }
    const audioList = document.createElement("div");
    for (const name of meeting.meta.audio || []) {
      const label = document.createElement("p");
      label.textContent = name;
      const audio = document.createElement("audio");
      audio.controls = true;
      audio.preload = "metadata";
      audio.src = `/api/meetings/${encodeURIComponent(meeting.id)}/audio/${encodeURIComponent(name)}?` +
        new URLSearchParams({password: meetingPasswords[meeting.id] || ""});
      audioList.append(label, audio);
    }
    const close = document.createElement("button");
    close.textContent = "收起";
    close.addEventListener("click", () => { meetingDetail.hidden = true; navigate("library"); });
    const controls = document.createElement("div");
    controls.className = "engine-row";
    const lockButton = document.createElement("button");
    lockButton.textContent = meeting.locked ? "解锁" : "上锁";
    lockButton.addEventListener("click", async () => {
      const password = await textPrompt(meeting.locked ? "输入密码解锁：" : "设置上锁密码：", "", {secret: true});
      if (!password) return;
      const action = meeting.locked ? "unlock" : "lock";
      const response = await fetch(`/api/meetings/${encodeURIComponent(meeting.id)}/${action}`, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({password})});
      if (!response.ok) { alert((await response.json()).detail); return; }
      if (action === "unlock") delete meetingPasswords[meeting.id];
      await loadMeetings();
      await openMeeting(meeting.id);
    });
    const moveButton = document.createElement("button");
    moveButton.textContent = "移动主题";
    moveButton.addEventListener("click", async () => {
      const topic = await textPrompt("移动到主题（不存在会新建）：");
      if (!topic) return;
      const response = await fetch(`/api/meetings/${encodeURIComponent(meeting.id)}`, {method: "PATCH", headers: {"Content-Type": "application/json"}, body: JSON.stringify({topic, password: meetingPasswords[meeting.id] || ""})});
      if (!response.ok) { alert((await response.json()).detail); return; }
      await loadMeetings();
      await openMeeting(meeting.id);
    });
    const deleteButton = document.createElement("button");
    deleteButton.textContent = "删除";
    deleteButton.addEventListener("click", async () => {
      if (!confirm("删除这场会议的全部记录与音频？")) return;
      const response = await fetch(`/api/meetings/${encodeURIComponent(meeting.id)}`, {method: "DELETE", headers: {"Content-Type": "application/json"}, body: JSON.stringify({password: meetingPasswords[meeting.id] || ""})});
      if (!response.ok) { alert((await response.json()).detail); return; }
      meetingDetail.hidden = true;
      selectedMeeting = null;
      navigate("library");
      await loadMeetings();
    });
    const renameButton = document.createElement("button");
    renameButton.textContent = "重命名会议";
    renameButton.onclick = async () => {
      const name = await textPrompt("会议名称：", meeting.meta.name);
      if (!name || name === meeting.meta.name) return;
      const response = await fetch(`/api/meetings/${encodeURIComponent(meeting.id)}`, {
        method: "PATCH", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({name, password: meetingPasswords[meeting.id] || ""})
      });
      if (!response.ok) { alert((await response.json()).detail); return; }
      await loadMeetings();
      await openMeeting(meeting.id);
    };
    const editContent = document.createElement("button"); editContent.textContent = "编辑全部内容";
    editContent.onclick = () => contentWorkspace.open(meeting.id, meetingPasswords[meeting.id] || "");
    controls.append(editContent, renameButton, lockButton, moveButton, deleteButton);

    const revisions = new Map();
    const viewTabs = document.createElement("div");
    viewTabs.className = "reading-tabs";
    const editView = document.createElement("button");
    editView.textContent = "逐句编辑";
    editView.setAttribute("aria-pressed", "true");
    const verbatimButton = document.createElement("button");
    verbatimButton.textContent = "口播稿";
    verbatimButton.setAttribute("aria-pressed", "false");
    const correctedButton = document.createElement("button");
    correctedButton.textContent = "校订口播稿";
    correctedButton.setAttribute("aria-pressed", "false");
    viewTabs.append(editView, verbatimButton, correctedButton);

    function renderVerbatimView(revised = false) {
      const box = document.createElement("div");
      box.className = "scroll small meeting-verbatim";
      renderVerbatim(box, meeting.sentences, {revised});
      return box;
    }

    const list = document.createElement("div");
    list.className = "scroll small meeting-sentences";
    const deletedRows = new Map();
    let sentencePage = 0;
    const pageSize = 30;
    const pagination = document.createElement("div"); pagination.className = "engine-row";
    const previousPage = document.createElement("button"); previousPage.textContent = "上一页原句";
    const nextPage = document.createElement("button"); nextPage.textContent = "下一页原句";
    const pageRange = document.createElement("span"); pageRange.setAttribute("role", "status");
    pagination.append(previousPage, pageRange, nextPage);
    function renderSentencePage() {
      list.replaceChildren();
      const start = sentencePage * pageSize;
      pageRange.textContent = `原句 ${Math.min(start + 1, meeting.sentences.length)}–${Math.min(start + pageSize, meeting.sentences.length)} / 共 ${meeting.sentences.length} 条`;
      previousPage.disabled = sentencePage === 0;
      nextPage.disabled = start + pageSize >= meeting.sentences.length;
      for (const sentence of meeting.sentences.slice(start, start + pageSize)) {
      const item = document.createElement("div");
      item.className = "meeting-sentence";
      item.dataset.sourceId = sentence.source_id;
      const text = document.createElement("textarea");
      text.setAttribute("aria-label", "校对原句 " + sentence.source_id);
      const pending = revisions.get(sentence.source_id);
      text.value = (typeof pending === "string" ? pending : pending?.text) ?? sentence.revised ?? sentence.term_reading ?? sentence.text;
      text.rows = Math.min(4, Math.ceil(text.value.length / 28));
      text.addEventListener("change", () => revisions.set(sentence.source_id, text.value));
      const meta = document.createElement("p");
      meta.className = "panel-description";
      const decisions = sentence.revision_decisions?.length ? sentence.revision_decisions : sentence.decisions;
      const decision = decisions?.length ? decisions[decisions.length - 1] : null;
      const judgement = decision
        ? `${decision.label} · ${decision.topic} · 密度 ${Number(decision.density).toFixed(1)}`
        : "未决策";
      const notes = (sentence.annotations || []).map(note =>
        `${note.candidates.length ? `校对：${note.original} → ${note.candidates.join("/")}` : `存疑原文：${note.original}`}（${note.status === "confirmed" ? "已确认" : note.status === "inferred" ? "推断" : "待回听"}；${note.reason || ""}）`).join("；");
      const semantic = decision?.details?.semantic_review;
      meta.textContent = `#${sentence.source_id} ${semantic ? "语段复核" : "Laya"}：${judgement}` + (semantic ? " · " + semantic.reason : "") + (notes ? " · " + notes : "");
      const rowQuality = meeting.quality?.find(entry => entry.source_id === sentence.source_id);
      const batch = [...(sentence.semantic_reviews || [])].reverse().find(report => report.batch_id === rowQuality?.batch_id);
      const checked = batch?.assessments.find(report => report.source_ids.includes(sentence.source_id));
      if (checked) {
        const kind = {knowledge: "知识讲解", decision: "结论", action: "任务", question: "问题", chitchat: "闲聊", other: "其他内容"}[checked.kind];
        meta.textContent = `#${sentence.source_id} 语段复核：${{related: "相关", unrelated: "偏离关注范围", uncertain: "关联待确认"}[checked.relevance]} · ${kind} · ${checked.topic}。${checked.reason}` + (notes ? " · " + notes : "");
        const original = document.createElement("details");
        const caption = document.createElement("summary"); caption.textContent = "查看原始Laya判断";
        const text = document.createElement("p"); text.textContent = judgement;
        original.append(caption, text);
        item.append(original);
      }
      if (rowQuality?.verdict === "unchecked") meta.textContent = "当前版本未核验。历史判断：" + meta.textContent;
      item.append(text, meta);
      const recheck = document.createElement("details");
      const recheckTitle = document.createElement("summary"); recheckTitle.textContent = "对照录音复识别"; recheck.append(recheckTitle);
      recheckTitle.setAttribute("aria-label", "对照录音复识别 原句 " + sentence.source_id);
      const comparison = createAudioRecheck(recheck, {
        request: async () => {
          const response = await fetch(`/api/meetings/${encodeURIComponent(meeting.id)}/audio-recheck`, {method: "POST", headers: {"Content-Type": "application/json"},
            body: JSON.stringify({source_id: sentence.source_id, password: meetingPasswords[meeting.id] || ""})});
          const result = await response.json();
          if (!response.ok) { const error = new Error(result.detail || "读取录音失败"); error.localResults = result.local_results; throw error; }
          return result;
        },
        select: (candidate, report) => { text.value = candidate; revisions.set(sentence.source_id, {text: candidate, audio_recheck_id: report.id}); }
      });
      const previousRecheck = meeting.audio_rechecks?.filter(record => record.source_id === sentence.source_id && record.source_revision === (sentence.revision || 0)).at(-1);
      const queuedRecheck = meeting.audio_recheck_queue?.filter(job => job.source_ids.includes(sentence.source_id)).at(-1);
      if (queuedRecheck) {
        const queueStatus = document.createElement("p");
        queueStatus.textContent = "最近自动复查：" + queuedRecheck.message;
        recheck.append(queueStatus);
      }
      if (previousRecheck) comparison.render(previousRecheck);
      item.append(recheck);
      const remove = document.createElement("button");
      const markDeleted = (deleted) => {
        revisions.set(sentence.source_id, {text: text.value, deleted});
        item.classList.toggle("sentence-deleted", deleted);
        remove.textContent = deleted ? "恢复此句" : "删除此句";
      };
      if ((typeof pending === "object" ? pending.deleted : undefined) ?? sentence.deleted) {
        item.classList.add("sentence-deleted");
        remove.textContent = "恢复此句";
      } else {
        remove.textContent = "删除此句";
      }
      remove.addEventListener("click", () => markDeleted(!(revisions.get(sentence.source_id)?.deleted ?? sentence.deleted)));
      item.appendChild(remove);
      list.appendChild(item);
      }
    }
    previousPage.onclick = () => { sentencePage--; renderSentencePage(); };
    nextPage.onclick = () => { sentencePage++; renderSentencePage(); };
    renderSentencePage();
    editView.addEventListener("click", () => {
      editView.setAttribute("aria-pressed", "true");
      verbatimButton.setAttribute("aria-pressed", "false");
      correctedButton.setAttribute("aria-pressed", "false");
      list.hidden = false;
      pagination.hidden = false;
      verbatimBox.hidden = true;
      correctedBox.hidden = true;
    });
    const verbatimBox = renderVerbatimView();
    verbatimBox.hidden = true;
    const correctedBox = renderVerbatimView(true);
    correctedBox.hidden = true;
    verbatimButton.addEventListener("click", () => {
      verbatimButton.setAttribute("aria-pressed", "true");
      editView.setAttribute("aria-pressed", "false");
      correctedButton.setAttribute("aria-pressed", "false");
      list.hidden = true;
      pagination.hidden = true;
      verbatimBox.hidden = false;
      correctedBox.hidden = true;
    });
    correctedButton.onclick = () => {
      const current = meeting.sentences.map(sentence => {
        const pending = revisions.get(sentence.source_id);
        return pending === undefined ? sentence : {...sentence,
          revised: typeof pending === "string" ? pending : pending.text,
          deleted: typeof pending === "object" ? pending.deleted ?? sentence.deleted : sentence.deleted};
      });
      renderVerbatim(correctedBox, current, {revised: true});
      correctedButton.setAttribute("aria-pressed", "true");
      editView.setAttribute("aria-pressed", "false"); verbatimButton.setAttribute("aria-pressed", "false");
      list.hidden = true; pagination.hidden = true; verbatimBox.hidden = true; correctedBox.hidden = false;
    };
    const saveTranscript = document.createElement("button");
    saveTranscript.textContent = "保存原稿修订";
    saveTranscript.addEventListener("click", async () => {
      if (!revisions.size) { alert("没有修改"); return; }
      const sentences = [...revisions.entries()].map(([source_id, value]) =>
        ({source_id, expected_revision: meeting.sentences.find(row => row.source_id === source_id).revision || 0,
          ...(typeof value === "string" ? {text: value} : value)}));
      const response = await fetch(`/api/meetings/${encodeURIComponent(meeting.id)}/transcript`, {method: "PUT", headers: {"Content-Type": "application/json"}, body: JSON.stringify({sentences, password: meetingPasswords[meeting.id] || ""})});
      if (!response.ok) { alert((await response.json()).detail); return; }
      revisions.clear();
      alert("原稿已保存");
      openMeeting(meeting.id);
    });
    const addSentence = document.createElement("button");
    addSentence.textContent = "补充句子";
    addSentence.addEventListener("click", async () => {
      const text = await textPrompt("输入需要补充的内容：");
      if (!text?.trim()) return;
      const response = await fetch(`/api/meetings/${encodeURIComponent(meeting.id)}/transcript`, {
        method: "PUT", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({sentences: [{source_id: 0, text}], password: meetingPasswords[meeting.id] || ""})
      });
      if (!response.ok) { alert((await response.json()).detail); return; }
      openMeeting(meeting.id);
    });

    const summaryTitle = document.createElement("h3");
    summaryTitle.textContent = "会议总结";
    const summaryNotice = document.createElement("p"); summaryNotice.className = "content-warning";
    summaryNotice.hidden = !meeting.summary || meeting.meta.summary_manual || (!meeting.meta.summary_stale && meeting.summary_audit?.source_quality_policy === 1);
    summaryNotice.textContent = "这份总结尚未按当前原稿核验结果更新，请重新生成后核对；已保存的版本保留。";
    const summaryBox = document.createElement("textarea");
    summaryBox.className = "meeting-summary";
    summaryBox.value = meeting.summary;
    summaryBox.rows = 8;
    const saveSummary = document.createElement("button");
    saveSummary.textContent = "保存总结";
    saveSummary.addEventListener("click", async () => {
      const response = await fetch(`/api/meetings/${encodeURIComponent(meeting.id)}/summary`, {method: "PUT", headers: {"Content-Type": "application/json"}, body: JSON.stringify({text: summaryBox.value, expected_revision: meeting.meta.summary_revision || 0, password: meetingPasswords[meeting.id] || ""})});
      if (!response.ok) { alert((await response.json()).detail); return; }
      meeting.meta.summary_revision = (await response.json()).revision;
      meeting.meta.summary_manual = true;
      alert("总结已保存");
    });
    const regenerate = document.createElement("button");
    regenerate.textContent = "重新生成总结";
    regenerate.addEventListener("click", async () => {
      if (meeting.meta.summary_manual && !confirm("重新生成会创建新版本并保留当前已保存总结，继续吗？")) return;
      const response = await fetch(`/api/meetings/${encodeURIComponent(meeting.id)}/summarize`, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({password: meetingPasswords[meeting.id] || "", expected_revision: meeting.meta.summary_revision || 0, replace_manual: true})});
      if (!response.ok) { alert((await response.json()).detail); return; }
      openMeeting(meeting.id);
    });

    const termsView = createMeetingTerms(meeting, async term => {
      const response = await fetch(`/api/meetings/${encodeURIComponent(meeting.id)}/terms`, {
        method: "PUT", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({terms: [term], password: meetingPasswords[meeting.id] || ""})
      });
      if (!response.ok) throw new Error((await response.json()).detail);
      await openMeeting(meeting.id);
    });
    const qualityPanel = createMeetingQuality(meeting, {
      review: () => fetch(`/api/meetings/${encodeURIComponent(meeting.id)}/review`, {method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({password: meetingPasswords[meeting.id] || ""})}),
      locate: sourceId => openMeeting(meeting.id, sourceId)
    });
    meetingDetail.append(title, location, close, controls, audioList, qualityPanel, termsView, viewTabs, pagination, list, verbatimBox, correctedBox,
                         saveTranscript, addSentence,
                         summaryTitle, summaryNotice, summaryBox, saveSummary, regenerate);
    const rollingBox = document.createElement("section"); rollingBox.className = "history-rolling";
    createRollingMinutes(rollingBox, {password: meetingPasswords[meeting.id] || "", locate: sourceId => openMeeting(meeting.id, sourceId)})
      .render(meeting.id, meeting.rolling_summaries || []);
    meetingDetail.insertBefore(rollingBox, summaryTitle);
    if (meeting.summary_audit) {
      const audit = document.createElement("details");
      const heading = document.createElement("summary");
      heading.textContent = "查看总结语境复核与原句依据";
      audit.append(heading);
      const note = document.createElement("p");
      note.textContent = meeting.summary_audit.note + (meeting.meta.summary_stale ? " 原稿已更新，这份复核需要重新生成。" : "");
      audit.append(note);
      const labels = {supported: "保留", corrected: "纠正", removed: "删除", uncertain: "待回听"};
      for (const record of meeting.summary_audit.records) {
        const row = document.createElement("article");
        const text = document.createElement("p");
        text.textContent = `${labels[record.status]}：${record.content}；依据：${record.reason}`;
        row.append(text);
        for (const evidence of record.evidence) {
          const button = document.createElement("button");
          button.textContent = `原句 ${evidence.seq}：${evidence.text}`;
          button.onclick = () => {
            editView.click();
            sentencePage = Math.floor(meeting.sentences.findIndex(source => source.source_id === evidence.seq) / pageSize);
            renderSentencePage();
            list.querySelector(`[data-source-id="${evidence.seq}"]`)?.scrollIntoView({block: "center"});
          };
          row.append(button);
        }
        audit.append(row);
      }
      meetingDetail.append(audit);
    }
    const diagram = document.createElement("section");
    const diagramView = createMeetingMap(diagram, {
      edit: () => contentWorkspace.open(meeting.id, meetingPasswords[meeting.id] || "", "structure"),
      generate: async ({replaceManual = false} = {}) => {
        const response = await fetch("/api/structure", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({meeting_id: meeting.id, password: meetingPasswords[meeting.id] || "", replace_manual: replaceManual})});
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || "结构图生成失败");
        return result;
      },
      locate: sourceId => {
        editView.click();
        sentencePage = Math.floor(meeting.sentences.findIndex(row => row.source_id === sourceId) / pageSize);
        renderSentencePage();
        const row = list.querySelector(`[data-source-id="${sourceId}"]`);
        if (row) { row.scrollIntoView({block: "center", behavior: "smooth"}); row.querySelector("textarea").focus(); }
      }
    });
    diagramView.render(meeting.structure || rollingStructure(meeting), meeting.meta.structure_stale);
    meetingDetail.append(diagram);
    let focusTarget = title;
    if (sourceId !== null) {
      const index = meeting.sentences.findIndex(row => row.source_id === sourceId);
      if (index >= 0) {
        sentencePage = Math.floor(index / pageSize);
        renderSentencePage();
        const row = list.querySelector(`[data-source-id="${sourceId}"]`);
        row.querySelector("details").open = true;
        focusTarget = row.querySelector("textarea");
      }
    }
    requestAnimationFrame(() => {
      focusTarget.scrollIntoView({block: "center", behavior: "auto"});
      focusTarget.focus({preventScroll: true});
    });
  }

  $("topic-create-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const name = $("new-topic-name").value.trim();
    if (!name) return;
    const response = await fetch("/api/meetings/topics", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({name})});
    if (!response.ok) { alert((await response.json()).detail); return; }
    $("new-topic-name").value = "";
    loadMeetings();
  });

  loadMeetings();
  $("sidebar-new-folder").onclick = () => $("recording-new-folder").click();
  $("recording-new-folder").addEventListener("click", async () => {
    const name = await textPrompt("输入主题或使用者文件夹名称：");
    if (!name?.trim()) return;
    const response = await fetch("/api/meetings/topics", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({name: name.trim()})});
    if (!response.ok) { audioStatus((await response.json()).detail); return; }
    await loadMeetings();
    $("recording-topic").value = (await response.json()).name;
  });

  function onDecision(event) {
    if (!fulltext.owns(event)) return;
    fulltext.update(event);
    const id = event.session_id + ":" + event.seq;
    const version = event.analysis_revision || 0;
    if (displayedDecisionVersions.has(id) && displayedDecisionVersions.get(id) >= version) return;
    displayedDecisionVersions.set(id, version);
    kept.querySelector(`[data-decision-seq="${event.seq}"]`)?.remove();
    decisionLog.querySelector(`[data-decision-seq="${event.seq}"]`)?.remove();
    if (!event.source_ids?.length) {
    const line = document.createElement("div");
    line.className = "line " + event.label;
    const meta = '<span class="meta">#' + event.seq + " " + esc(event.topic) + " " +
      event.density.toFixed(1) + " " + event.latency_ms.toFixed(0) + "ms</span>";
    let extra = "";
    if (event.action_item) extra += '<span class="badge">行动项</span>';
    if (event.label === "filtered") extra += '<span class="reason">' + esc(event.reasons[0] || "") + "</span>";
    line.innerHTML = meta + esc(event.text) + extra;
    transcript.appendChild(line);
    transcriptView.added(line, event);
    }
    if (event.label !== "filtered") {
      if (kept.querySelector(".empty-copy")) kept.replaceChildren();
      const entry = document.createElement("article");
      entry.dataset.decisionSeq = event.seq;
      entry.className = "kept-entry";
      const label = document.createElement("button");
      label.textContent = "原句 " + event.seq;
      label.addEventListener("click", () => transcriptView.locate(event.session_id, event.seq));
      const text = document.createElement("p");
      text.textContent = event.text;
      entry.append(label, text);
      kept.appendChild(entry);
    }

    const row = document.createElement("div");
    row.dataset.decisionSeq = event.seq;
    row.className = "row";
    row.innerHTML =
      '<span class="who">#' + event.seq + "</span> " +
      '<span class="num">' + esc(event.label) + " " + esc(event.topic) + " 密度" + event.density.toFixed(1) +
      " 行动" + event.action_probability.toFixed(2) + " " + event.latency_ms.toFixed(0) + "ms</span> " +
      esc(event.reasons.join("；"));
    decisionLog.prepend(row);
    while (decisionLog.children.length > 120) decisionLog.removeChild(decisionLog.lastChild);

    $("latency").textContent = event.latency_ms.toFixed(0) + " ms";
  }

  let rollingSummaries = [];

  function onSummary(event) {
    if (event.stats) {
      $("reduction").textContent = "输入压缩 " + fmtPct(event.stats.char_reduction);
    }
    // 滚动小结：每次摘要作为带时间戳的一条追加进历史，不整面板替换
    const stamp = new Date().toLocaleTimeString("zh-CN", {hour: "2-digit", minute: "2-digit"});
    const block = document.createElement("details");
    block.className = "rolling-summary";
    const head = document.createElement("summary");
    head.textContent = `小结 ${stamp}（覆盖原句 ${event.covered ? event.covered.length + " 句" : "—"}）`;
    block.appendChild(head);
    const body = document.createElement("div");
    function heading(text) {
      const title = document.createElement("div");
      title.className = "section";
      const label = document.createElement("b");
      label.textContent = text;
      title.appendChild(label);
      body.appendChild(title);
    }
    function entry(text, seqs) {
      const row = document.createElement("div");
      row.className = "section";
      row.textContent = "· " + text;
      row.appendChild(createSourceView(event.session_id, seqs));
      body.appendChild(row);
    }
    if (Array.isArray(event.items)) {
      heading("【要点】");
      for (const item of event.items) {
        entry(item.content, item.source_seqs);
      }
      heading("【行动项】");
      if (!event.actions || !event.actions.length) {
        const empty = document.createElement("div");
        empty.className = "section dim";
        empty.textContent = "无";
        body.appendChild(empty);
      }
      for (const action of event.actions || []) {
        const owner = action.owner || "未说明";
        const deadline = action.deadline || "未说明";
        entry(action.content + "｜负责人 " + owner + "｜期限 " + deadline, action.source_seqs);
      }
    } else if (event.summary) {
      for (const part of event.summary.split(/(?=【)/)) {
        const trimmed = part.trim();
        if (!trimmed) continue;
        const row = document.createElement("div");
        row.className = "section";
        row.textContent = trimmed;
        body.appendChild(row);
      }
    }
    block.appendChild(body);
    rollingSummaries.push(block);
    if (rollingSummaries.length > 30) rollingSummaries.shift();
    summary.replaceChildren(...rollingSummaries);
    const latest = rollingSummaries[rollingSummaries.length - 1];
    latest.open = true;
    // Background summaries must not scroll the page away from the transcript.
  }

  let topicsCache = {};

  function renderTopics() {
    const box = $("topics");
    box.innerHTML = "";
    for (const [name] of Object.entries(topicsCache)) {
      const chip = document.createElement("span");
      chip.textContent = name;
      if (name === currentTopic) chip.classList.add("on");
      box.appendChild(chip);
    }
  }

  function flashTopic(name) {
    currentTopic = name;
    $("current-topic").textContent = name;
    renderTopics();
  }

  // ---------- 初始状态 ----------
  function requirePairing() {
    source.close();
    location.replace("/pair");
  }

  fetch("/api/pairing/status").then((r) => r.json()).then(async (state) => {
    $("pairing-panel").hidden = !state.local;
    $("workspace-phone").hidden = !state.local;
    $("prepare-phone").hidden = !state.local;
    $("audio-input").hidden = !state.local;
    $("btn-file").hidden = !state.local;
    $("file-path").hidden = !state.local;
    $("btn-mic").hidden = !state.local;
    if (state.local) await pairingConnection.refresh();
  });

  fetch("/api/state").then((response) => {
    if (response.status === 401) { requirePairing(); throw new Error("设备配对已失效"); }
    if (!response.ok) throw new Error("无法读取会议状态");
    return response.json();
  }).then((state) => {
    topicsCache = state.topics;
    currentTopic = state.current_topic;
    $("current-topic").textContent = state.current_topic;
    renderTopics();
    $("strength").value = state.strength;
    $("strength-value").textContent = state.strength;
    $("reading-profile").value = state.profile;
    if (!state.summary_ready) {
      summary.textContent = "在线总结未启用。会议保存后可查看本地要点摘录；在线总结可在服务设置中开启。";
    }
  });

  // ---------- 控制 ----------
  $("strength").addEventListener("input", (e) => {
    $("strength-value").textContent = e.target.value;
  });
  $("strength").addEventListener("change", (e) => {
    fetch("/api/strength", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ strength: Number(e.target.value) }),
    });
  });

  $("topic-form").addEventListener("submit", (e) => {
    e.preventDefault();
    fetch("/api/topics", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: $("topic-name").value.trim(),
        description: $("topic-desc").value.trim(),
      }),
    }).then(() => {
      $("topic-name").value = "";
      $("topic-desc").value = "";
    });
  });

  $("btn-file").addEventListener("click", () => {
    const path = $("file-path").value.trim();
    if (!path) { conn.textContent = "请先填写音频路径"; return; }
    window.importAudioPath(path);
  });

  // ---------- 麦克风 ----------
  let micCtx = null;
  let micStream = null;
  let micNode = null;
  let micWs = null;
  let micCaptureId = null;
  let micAttempt = 0;

  $("btn-mic").addEventListener("click", async () => {
    if (micWs) { stopMic(); return; }
    try { await liveLayout.beforeInput(); await applyRecognitionContext(); }
    catch (error) { audioStatus(error.message); return; }
    const attempt = ++micAttempt;
    document.dispatchEvent(new CustomEvent("workspace-input", {detail: {busy: true}}));
    try {
      if (!navigator.mediaDevices?.getUserMedia) throw Error("当前浏览器不支持麦克风，请使用本机 localhost 或支持的安全地址。");
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (attempt !== micAttempt) { stream.getTracks().forEach(track => track.stop()); return; }
      micStream = stream;
      micCtx = new AudioContext({ sampleRate: 16000 });
      const sourceNode = micCtx.createMediaStreamSource(micStream);
      micNode = micCtx.createScriptProcessor(4096, 1, 1);
      const destination = new URLSearchParams({topic: $("recording-topic").value, name: $("meeting-name").value.trim() || "浏览器麦克风"});
      micWs = new WebSocket(location.origin.replace("http", "ws") + "/ws/audio?" + destination);
      micWs.binaryType = "arraybuffer";
      const socket = micWs;
      micNode.onaudioprocess = (e) => {
        if (micWs && micWs.readyState === WebSocket.OPEN) {
          const float32 = e.inputBuffer.getChannelData(0);
          const int16 = new Int16Array(float32.length);
          for (let i = 0; i < float32.length; i++) {
            const s = Math.max(-1, Math.min(1, float32[i]));
            int16[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
          }
          micWs.send(int16.buffer);
        }
      };
      micWs.onopen = () => {
        if (micWs !== socket) return;
        sourceNode.connect(micNode);
        micNode.connect(micCtx.destination);
        $("btn-mic").textContent = "停止麦克风";
        $("btn-mic").classList.add("active");
        conn.textContent = "麦克风采集中";
      };
      micWs.onmessage = event => {
        const status = JSON.parse(event.data);
        if (status.type !== "input_status" || micWs !== socket) return;
        micCaptureId = status.capture_id;
        handle(status);
      };
      micWs.onerror = () => audioStatus("麦克风连接失败，请检查服务连接；已接收的录音仍会保留。");
      micWs.onclose = event => {
        if (micWs !== socket) return;
        const accepted = micCaptureId !== null;
        stopMic(false);
        if (event.code === 1008 || (!accepted && event.code !== 1000)) audioStatus("浏览器麦克风未启动：" + (event.reason || "连接未被服务接受"));
        liveLayout.restore().catch(() => {});
      };
    } catch (error) {
      if (attempt === micAttempt) { stopMic(); audioStatus("浏览器麦克风未启动：" + error.message); }
    }
  });

  document.addEventListener("workspace-capture", event => {
    const capture = event.detail;
    if (micCaptureId && capture?.capture_id === micCaptureId &&
        ["stopping", "processing", "saving", "completed", "error"].includes(capture.state)) stopMic(false);
  });
  document.addEventListener("workspace-cancel-input", () => { stopMic(); audioStatus("已取消麦克风启动。"); });

  function stopMic(sendFinish = true) {
    micAttempt++;
    if (micNode) { micNode.onaudioprocess = null; micNode.disconnect(); micNode = null; }
    if (micCtx) { micCtx.close().catch(() => {}); micCtx = null; }
    if (micStream) { micStream.getTracks().forEach((t) => t.stop()); micStream = null; }
    const socket = micWs; micWs = null; micCaptureId = null;
    if (socket) { if (sendFinish && socket.readyState === WebSocket.OPEN) socket.send("finish"); socket.close(); }
    $("btn-mic").textContent = "开始麦克风";
    $("btn-mic").classList.remove("active");
    conn.textContent = "麦克风已停止";
    document.dispatchEvent(new CustomEvent("workspace-input", {detail: {busy: false}}));
  }
})();
