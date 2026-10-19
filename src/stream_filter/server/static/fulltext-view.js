import { createAudioRecheck } from "./audio-recheck.js";
import { createTextEditor, textDraft } from "./content-editor.js";

export function createFulltextView(box, transcriptView, decisionRestored) {
  const $ = id => document.getElementById(id);
  const sentences = new Map();
  const decisions = new Map();
  const comparisons = new Map();
  const player = $("recording-player");
  let selected = null;
  let meetingId = null;
  let currentPreview = null;
  let recheckSelection = null;
  const recheckBox = document.createElement("details");
  const recheckTitle = document.createElement("summary"); recheckTitle.textContent = "对照实际录音复识别"; recheckBox.append(recheckTitle);
  $("sentence-correction-save").after(recheckBox);
  const audioComparison = createAudioRecheck(recheckBox, {
    request: async () => {
      if (!selected) throw new Error("请先选择原句");
      const source = selected.event;
      const response = await fetch(`/api/transcript/${source.source_id}/audio-recheck`, {method: "POST", headers: {"Content-Type": "application/json"}, body: "{}"});
      const result = await response.json();
      if (!response.ok) { const error = new Error(result.detail || "读取录音失败"); error.localResults = result.local_results; throw error; }
      if (selected.event.source_id !== source.source_id || selected.event.session_id !== source.session_id) throw new Error("已切换原句，请重新核对");
      return result;
    },
    select: (text, report) => {
      if (!selected || selected.event.source_id !== report.source_id || selected.event.session_id !== report.session_id) return;
      $("sentence-correction").value = text; recheckSelection = report.id;
      const draft = correctionDraft(selected); draft.value = text; draft.dirty = true;
    }
  });
  $("sentence-correction").addEventListener("input", () => {
    recheckSelection = null;
    if (selected) {
      following = false;
      const draft = correctionDraft(selected);
      draft.value = $("sentence-correction").value; draft.dirty = true;
      $("sentence-correction-status").textContent = "草稿尚未保存，切换小窗或原句时保留。";
    }
  });
  let following = true;
  let mediaId = null;
  let seek = null;
  let stopAt = null;
  const key = event => event.session_id + ":" + event.source_id;
  const correctionDraft = item => textDraft("live-correction:" + key(item.event), item.event.revised ?? item.event.text, item.event.revision || 0);
  const clock = seconds => seconds == null ? "直播" :
    Math.floor(seconds / 60) + ":" + String(Math.floor(seconds % 60)).padStart(2, "0");
  function setMeeting(id) {
    if (!id || meetingId === id) return;
    meetingId = id;
    sentences.clear(); decisions.clear(); selected = null; currentPreview = null;
    following = true; box.replaceChildren(); audioComparison.clear();
    $("document-count").textContent = "等待本场原文";
    $("current-sentence").textContent = "等待本场发言。";
    $("sentence-correction").value = "";
    $("sentence-correction-save").disabled = true;
    transcriptView.reset();
  }
  function owns(event) {
    if (event.meeting_id && meetingId && event.meeting_id !== meetingId) return false;
    return !event.source_ids?.length || event.source_ids.some(id => sentences.has(event.session_id + ":" + id));
  }
  function inspect(item) {
    if (selected !== item) { recheckSelection = null; audioComparison.clear(); }
    if (selected) selected.line.classList.remove("current-sentence");
    selected = item;
    document.dispatchEvent(new CustomEvent("sentence-inspected", {detail: {...item.event, following}}));
    item.line.classList.add("current-sentence");
    $("current-sentence").textContent = item.event.revised ?? item.event.text;
    if ($("workspace-original-text")) {
      $("workspace-original-text").textContent = item.event.text;
      const context = $("workspace-original-context"); context.replaceChildren();
      const rows = [...sentences.values()].sort((a, b) => a.event.source_id - b.event.source_id);
      const index = rows.indexOf(item);
      for (const neighbor of index < 0 ? [] : rows.slice(Math.max(0, index - 2), index + 3)) {
        const line = document.createElement("p");
        line.textContent = `原句 ${neighbor.event.source_id}${neighbor === item ? "（当前）" : ""}：${neighbor.event.revised ?? neighbor.event.text}`;
        context.append(line);
      }
    }
    const draft = correctionDraft(item);
    $("sentence-correction").value = draft.value;
    if (draft.dirty) $("sentence-correction-status").textContent = "草稿尚未保存" + (draft.revision !== (item.event.revision || 0) ? "；原句已更新，请核对后保存。" : "。");
    const provisional = !!item.event.preview_id && item.event.source_id == null;
    $("sentence-correction-save").disabled = provisional;
    $("sentence-correction").disabled = provisional;
    $("sentence-reanalyze").disabled = provisional;
    recheckBox.hidden = provisional;
    $("sentence-position").textContent = clock(item.event.start) +
      (item.event.speaker ? " · 说话人" + item.event.speaker : "") +
      (provisional ? " · 当前发言 · 持续更新" : " · 原句 " + item.event.source_id);
    $("sentence-play").hidden = !item.event.media_id;
    const result = item.result;
    const engineLabel = result?.details?.decision_engine === "jev" ? "Jev" : result?.details?.decision_engine === "hybrid" ? "混合" : "Laya";
    $("sentence-context").textContent = "收录场景 " + (item.event.context_version || 1) +
      (result ? " · 判断场景 " + (result.context_version || 1) + " · 分析修订 " + (result.analysis_revision || 0) : "");
    $("sentence-state").textContent = result ?
      (engineLabel + (result.action_item ? " · 学习或工作任务" : result.label === "high_value" ? " · 重点信息" :
        result.label === "filtered" ? " · 低相关内容，原文保留" : " · 一般信息")) : "原文已记录 · 等待判断";
    if (provisional && result) $("sentence-state").textContent += " · 初步判断，随发言更新";
    if (result?.details?.review_required) $("sentence-state").textContent += " · 待复核";
    const dimensions = result?.details?.dimensions;
    const review = result?.details?.semantic_review;
    if (review) $("sentence-state").textContent = "语段复核 · " +
      ({knowledge: "知识讲解", decision: "结论", action: "明确任务", question: "问题", chitchat: "闲聊", other: "其他内容"}[review.kind]) +
      (result.label === "filtered" ? " · 已过滤，原稿保留" : " · 已保留");
    $("sentence-topic").textContent = dimensions ? dimensions.relevance.model_choice +
      " · " + Math.round(dimensions.relevance.confidence * 100) + "%" : result?.topic || "正在判断";
    $("sentence-density").textContent = result ? result.density.toFixed(1) + " / 10" : "正在判断";
    $("sentence-meter").value = result?.density || 0;
    $("sentence-action").textContent = result ?
      "明确执行要求 " + Math.round(result.action_probability * 100) + "%" : "正在判断";
    $("sentence-uncertainty").textContent = dimensions ?
      (dimensions.uncertainty.review_required ? "需要复核" : "未触发复核规则") +
      (!dimensions.relevance.scope_explicit ? " · 尚未设置明确范围" : "") : "正在判断";
    if (review) {
      $("sentence-topic").textContent = review.topic + " · " + ({related: "相关", unrelated: "偏离范围", uncertain: "需要确认"}[review.relevance]);
      $("sentence-action").textContent = result.action_item ? "复核确认有执行要求" : "复核未确认执行要求";
      $("sentence-uncertainty").textContent = result.details.text_quality && ["unchecked", "suspect", "incomplete"].includes(result.details.text_quality.verdict)
        ? "文字仍有疑点：" + result.details.text_quality.reason
        : review.relevance === "uncertain" ? "需要人工确认" : "已完成上下文复核，仍可对照录音核实";
    }
    $("sentence-reason").textContent = result ? "程序处理依据：" + (result.reasons.join("；") || "保留原句。") :
      "全文即时累积，逐句判断完成后更新此处。";
    $("sentence-evidence").textContent = result ? JSON.stringify({
      场景: result.details.scene_input, 用户规则: result.details.applied_rules,
      模型输出: dimensions, 程序规则: result.details.program_policy,
      语段复核: review, 原始Laya结果: result.details.laya_result,
      提示用量: result.details.prompt_usage, 处理时间: result.timing
    }, null, 2) : "等待分析";
    const timing = result?.timing;
    $("sentence-timing").textContent = timing ? (timing.kind === "initial"
      ? "等待分析 " + timing.queue_wait_ms.toFixed(0) + "ms · " + engineLabel + " " + timing.model_ms.toFixed(0) +
        "ms · 确认到发布 " + timing.confirmation_to_publish_ms.toFixed(0) + "ms" +
        (timing.asr_batch_ms == null ? "" : " · 最近识别批次 " + timing.asr_batch_ms.toFixed(0) + "ms")
      : (timing.kind === "semantic_review" ? "API语段复核 " : "重新分析 ") + timing.model_ms.toFixed(0) + "ms · 请求到发布 " + timing.request_to_publish_ms.toFixed(0) + "ms")
      : "等待处理时间";
    $("sentence-live").textContent = following ? "正在跟随当前句" : "跟随当前句";
    const comparison = comparisons.get(key(item.event));
    if (comparison && comparison.source_revision === (item.event.revision || 0)) audioComparison.render(comparison);
  }
  function media(id) {
    if (!id) return;
    player.hidden = false;
    if (id === mediaId) return;
    mediaId = id;
    player.src = "/api/audio/media?media_id=" + encodeURIComponent(id);
    player.hidden = false;
  }
  function add(event) {
    if (meetingId && event.meeting_id && event.meeting_id !== meetingId) return;
    if (currentPreview && (!event.preview_id || event.preview_id === currentPreview.event.preview_id)) {
      currentPreview.line.remove();
      currentPreview = null;
    }
    const id = key(event);
    if (sentences.has(id)) {
      revise(event);
      for (const decision of event.decisions || []) update(decision);
      return;
    }
    const line = document.createElement("article");
    line.className = "line pending";
    line.tabIndex = 0;
    line.dataset.sourceId = event.source_id;
    const time = document.createElement("span");
    time.className = "sentence-time";
    time.textContent = clock(event.start);
    const text = document.createElement("span");
    text.className = "sentence-text";
    text.textContent = event.revised ?? event.text;
    line.append(time, text);
    const item = {event, line, result: null};
    const edit = document.createElement("button"); edit.textContent = "编辑这句";
    edit.className = "sentence-edit-action"; edit.setAttribute("aria-label", "编辑原句 " + event.source_id);
    const editorHost = document.createElement("div"); editorHost.className = "sentence-inline-editor"; editorHost.hidden = true;
    const openEditor = () => {
      following = false; inspect(item);
      const editor = createTextEditor({key: "original:" + event.meeting_id + ":" + event.source_id,
        label: "编辑原文 " + event.source_id, value: item.event.revised ?? item.event.text,
        revision: item.event.revision || 0, maxLength: 4000,
        reload: async () => { await restore(); openEditor(); },
        save: async (value, revision) => {
          const response = await fetch("/api/meetings/" + encodeURIComponent(event.meeting_id) + "/transcript", {method: "PUT", headers: {"Content-Type": "application/json"},
            body: JSON.stringify({sentences: [{source_id: event.source_id, text: value, expected_revision: revision}]})});
          const saved = await response.json(); if (!response.ok) throw new Error(saved.detail || "保存失败");
          const result = {revised: value, revision: revision + 1};
          revise({...event, revised: result.revised, revision: result.revision}); return result;
        }});
      editorHost.replaceChildren(editor.root); editorHost.hidden = false; editor.field.focus();
    };
    edit.onclick = click => { click.stopPropagation(); openEditor(); };
    text.ondblclick = click => { click.stopPropagation(); openEditor(); };
    line.append(edit, editorHost);
    sentences.set(id, item);
    function choose() {
      following = false;
      inspect(item);
      transcriptView.locate(item.event.session_id, item.line.dataset.seq, false);
    }
    line.addEventListener("click", choose);
    line.addEventListener("keydown", event => {
      if (event.key === "Enter" || event.key === " ") { event.preventDefault(); choose(); }
    });
    box.appendChild(line);
    transcriptView.added(line, {...event, seq: event.source_id, action_item: false});
    $("document-count").textContent = sentences.size + " 句 · " +
      [...sentences.values()].reduce((sum, entry) => sum + entry.event.text.length, 0) + " 字";
    if (following && player.paused) inspect(item);
    for (const decision of event.decisions || []) update(decision);
  }
  function update(event) {
    const id = event.session_id + ":" + event.seq;
    const version = event.analysis_revision || 0;
    if (decisions.has(id) && decisions.get(id) >= version) return false;
    decisions.set(id, version);
    for (const sourceId of event.source_ids || []) {
      const item = sentences.get(event.session_id + ":" + sourceId);
      if (!item) continue;
      item.result = event;
      item.line.classList.remove("pending", "normal", "filtered", "high_value");
      item.line.classList.add(event.label);
      item.line.dataset.seq = event.seq;
      item.line.dataset.action = String(event.action_item);
      item.line.title = event.topic + " · 信息密度 " + event.density.toFixed(1);
      if (event.details?.review_required) item.line.title += " · 待复核";
      if (selected === item) inspect(item);
    }
    transcriptView.refresh();
    return true;
  }
  function preview(event) {
    if (meetingId && event.meeting_id && event.meeting_id !== meetingId) return;
    if (!currentPreview || currentPreview.event.preview_id !== event.preview_id) {
      currentPreview?.line.remove();
      const line = document.createElement("article");
      line.className = "line live-preview pending";
      line.dataset.previewId = event.preview_id;
      const text = document.createElement("span"); text.className = "sentence-text";
      const status = document.createElement("span"); status.className = "preview-judgement";
      line.append(text, status);
      currentPreview = {event, line, result: null};
      line.onclick = () => { following = true; inspect(currentPreview); };
      box.append(line);
    }
    const currentRevision = currentPreview.event.preview_revision || 0;
    const eventRevision = event.preview_revision || 0;
    const isDecision = event.type === "preview_decision";
    // 旧 partial 不回退主文字；分析事件不参与文字守卫——它对应定格版本，
    // 迟到时也必须显示，并在判定文案里标注「判断对应」的文字
    if (!isDecision && eventRevision < currentRevision) return;
    if (!isDecision) {
      currentPreview.event = event;
      currentPreview.line.querySelector(".sentence-text").textContent = event.text;
    } else {
      currentPreview.result = event;
    }
    currentPreview.line.className = "line live-preview " + (isDecision ? event.label : "pending");
    const basis = isDecision && eventRevision < currentRevision
      ? " · 判断对应：「" + event.text + "」" : "";
    currentPreview.line.querySelector(".preview-judgement").textContent = isDecision
      ? "Laya · " + (event.action_item ? "明确任务" : event.label === "high_value" ? "核心内容" : event.label === "filtered" ? "低相关 / 闲聊" : "一般内容") +
        " · " + event.topic + " · 信息密度 " + event.density.toFixed(1) + "/10 · 持续更新" + basis
      : "当前发言 · 正在更新分析";
    if (following && player.paused) inspect(currentPreview);
    transcriptView.refresh();
  }
  function revise(event) {
    const item = sentences.get(key(event));
    if (!item || (item.event.revision || 0) >= event.revision) return;
    item.event.revised = event.revised;
    item.event.revision = event.revision;
    comparisons.delete(key(event));
    if (selected === item) { recheckSelection = null; audioComparison.clear(); }
    item.line.querySelector(".sentence-text").textContent = event.revised;
    if (selected === item) inspect(item);
  }
  $("sentence-correction-save").addEventListener("click", async () => {
    if (!selected) return;
    const item = selected;
    const draft = correctionDraft(item), sent = $("sentence-correction").value;
    $("sentence-correction-save").disabled = true;
    const response = await fetch("/api/transcript/" + item.event.source_id, {
      method: "PUT", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({session_id: item.event.session_id,
        text: sent, expected_revision: draft.revision, audio_recheck_id: recheckSelection || ""})
    });
    const result = await response.json();
    if (response.ok) { draft.dirty = draft.value !== sent; draft.revision = result.revision ?? draft.revision + 1; }
    $("sentence-correction-status").textContent = response.ok
      ? "校对已保存，逐句判断与后续总结使用修订内容。" : result.detail;
    $("sentence-correction-save").disabled = false;
  });
  async function reanalyze(sourceIds) {
    const stateResponse = await fetch("/api/state");
    if (!stateResponse.ok) throw Error(await stateResponse.text());
    const state = await stateResponse.json();
    const response = await fetch("/api/context/reanalyze", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({source_ids: sourceIds, context_version: state.context_version})
    });
    const result = await response.json();
    $("sentence-correction-status").textContent = response.ok
      ? "已提交 " + result.queued + " 条判断，按场景 " + result.context_version + " 在后台更新。" : result.detail;
  }
  $("sentence-reanalyze").addEventListener("click", async () => {
    if (selected) await reanalyze([selected.event.source_id]);
  });
  $("context-reanalyze").addEventListener("click", async () => {
    const ids = [...sentences.values()].slice(-20).map(item => item.event.source_id);
    if (ids.length) await reanalyze(ids);
  });
  player.addEventListener("loadedmetadata", () => {
    if (seek != null) { player.currentTime = seek; seek = null; }
  });
  player.addEventListener("timeupdate", () => {
    if (stopAt != null && player.currentTime >= stopAt) { player.pause(); stopAt = null; }
    if (!following) return;
    const matching = [...sentences.values()].find(item => item.event.media_id === mediaId &&
      item.event.start <= player.currentTime && item.event.end > player.currentTime);
    if (matching && matching !== selected) {
      inspect(matching);
      transcriptView.locate(matching.event.session_id, matching.line.dataset.seq, false);
      $("playback-status").textContent = "播放到 " + clock(player.currentTime) + " · 当前句已在全文中标记";
    }
  });
  $("sentence-play").addEventListener("click", async () => {
    if (!selected?.event.media_id) return;
    following = false;
    const event = selected.event;
    media(event.media_id);
    stopAt = event.end;
    if (player.readyState) player.currentTime = event.start;
    else seek = event.start;
    await player.play();
  });
  $("sentence-live").addEventListener("click", () => {
    following = true;
    stopAt = null;
    const latest = [...sentences.values()].at(-1);
    if (latest && player.paused) inspect(latest);
  });
  box.addEventListener("sentence-locate", event => {
    const item = [...sentences.values()].find(entry =>
      entry.event.session_id === event.detail.sessionId && entry.line.dataset.seq === String(event.detail.seq));
    if (item) { following = false; inspect(item); }
  });
  async function restore() {
    const response = await fetch("/api/transcript");
    if (!response.ok) throw Error(await response.text());
    const state = await response.json();
    setMeeting(state.meeting_id);
    box.replaceChildren(...[...sentences.values()].map(item => item.line));
    for (const sentence of state.sentences.filter(row => !state.meeting_id || row.meeting_id === state.meeting_id)) {
      add(sentence);
      for (const decision of sentence.decisions || []) decisionRestored?.(decision);
    }
    if (state.current_preview) preview(state.current_preview);
    transcriptView.refresh();
    if (state.media_id) media(state.media_id);
    if (state.name) $("audio-name").textContent = state.name;
  }
  function live() {
    player.pause();
    player.hidden = true;
    following = true;
    stopAt = null;
    $("playback-status").textContent = "正在跟随当前声音来源 · 点击原句查看对应分析";
  }
  function comparison(report) {
    comparisons.set(key(report), report);
    if (selected && key(selected.event) === key(report) && (selected.event.revision || 0) === report.source_revision) audioComparison.render(report);
  }
  function locateSource(sourceId, sessionId) {
    const item = sentences.get(sessionId + ":" + sourceId);
    if (!item) return;
    following = false;
    inspect(item);
    const bounds = box.getBoundingClientRect(), target = item.line.getBoundingClientRect();
    box.scrollTop += target.top - bounds.top - (box.clientHeight - target.height) / 2;
    recheckBox.open = true;
  }
  return {add, update, restore, media, live, revise, comparison, locateSource, preview, setMeeting, owns};
}
