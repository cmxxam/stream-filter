import { createMeetingMap } from "./meeting-map.js";
import { createRollingMinutes } from "./rolling-minutes.js";

export function createLiveWorkspace({navigate, locate}) {
  const $ = id => document.getElementById(id);
  const sources = new Map();
  let selected = null, compact = false, pinned = true, following = true;
  let danmaku = false, clickThrough = false;
  let activeMeeting = null, latestStructure = null;
  let preview = null;
  let minutes = [];
  const key = source => `${source.session_id}:${source.source_id}`;
  const locateMapSource = sourceId => {
    const source = [...sources.values()].find(row => row.source_id === sourceId);
    if (!source) return;
    selected = source; following = false; renderCurrent();
    if (!compact) { selectPanel("transcript"); locate(source.source_id, source.session_id); }
  };
  const fullMap = createMeetingMap($("live-outline-nodes"), {realtime: true, locate: locateMapSource});
  const compactMap = createMeetingMap($("compact-map"), {realtime: true, locate: locateMapSource});
  const rollingView = createRollingMinutes($("rolling-minutes"), {locate: locateMapSource,
    changed: entries => { minutes = entries; renderOutline(); }});
  const node = (tag, text, className) => {
    const element = document.createElement(tag);
    if (text) element.textContent = text;
    if (className) element.className = className;
    return element;
  };
  function postWindow() {
    window.webkit?.messageHandlers?.meetingWindow?.postMessage(
      {compact, pinned, danmaku, clickThrough});
  }
  function windowMode(enabled) {
    compact = enabled;
    danmaku = false;
    clickThrough = false;
    $("danmaku-click-through").setAttribute("aria-pressed", "false");
    document.body.classList.toggle("compact-mode", compact);
    document.body.classList.remove("danmaku-mode");
    $("compact-reader").hidden = !compact;
    $("danmaku-reader").hidden = true;
    navigate("live");
    postWindow();
    if (compact) { following = true; selected = preview || [...sources.values()].at(-1) || null; renderCurrent(); }
    renderOutline();
  }
  function danmakuMode(enabled) {
    danmaku = enabled;
    compact = enabled;
    clickThrough = false;
    document.body.classList.toggle("danmaku-mode", danmaku);
    document.body.classList.toggle("compact-mode", false);
    $("danmaku-reader").hidden = !danmaku;
    $("compact-reader").hidden = true;
    $("danmaku-click-through").setAttribute("aria-pressed", "false");
    navigate("live");
    postWindow();
    if (danmaku) { following = true; selected = preview || [...sources.values()].at(-1) || null; renderCurrent(); }
    renderOutline();
  }
  $("compact-window").onclick = () => windowMode(true);
  $("compact-return").onclick = () => windowMode(false);
  $("compact-danmaku").onclick = () => danmakuMode(true);
  $("danmaku-expand").onclick = () => windowMode(false);
  $("compact-pin").onclick = () => {
    pinned = !pinned; $("compact-pin").setAttribute("aria-pressed", String(pinned));
    postWindow();
  };
  $("danmaku-click-through").onclick = () => {
    clickThrough = !clickThrough;
    $("danmaku-click-through").setAttribute("aria-pressed", String(clickThrough));
    $("danmaku-click-through").textContent = clickThrough ? "取消穿透" : "鼠标穿透";
    postWindow();
  };
  $("compact-pause").onclick = () => $("pause-listening").click();
  $("compact-resume").onclick = () => $("start-listening").click();
  $("compact-stop").onclick = () => $("stop-listening").click();
  $("danmaku-pause").onclick = () => $("pause-listening").click();
  $("danmaku-resume").onclick = () => $("start-listening").click();
  $("danmaku-stop")?.addEventListener("click", () => $("stop-listening").click());
  $("compact-follow").onclick = () => { following = true; selected = preview || [...sources.values()].at(-1) || null; $("sentence-live").click(); renderCurrent(); };
  $("compact-edit").onclick = () => {
    if (!selected) return;
    if (selected.preview_id && selected.source_id == null) return;
    windowMode(false); selectPanel("inspector"); locate(selected.source_id, selected.session_id);
    $("sentence-correction").focus();
  };
  $("compact-guide").onclick = () => {
    windowMode(false); $("session-setup").hidden = false; $("meeting-guidance").open = true;
    $("toggle-session-setup").setAttribute("aria-expanded", "true");
    $("context-focus").focus();
  };
  $("toggle-session-setup").onclick = () => {
    const hidden = !$("session-setup").hidden; $("session-setup").hidden = hidden;
    $("toggle-session-setup").setAttribute("aria-expanded", String(!hidden));
    $("toggle-session-setup").textContent = hidden ? "录制设置与引导" : "收起录制设置";
  };
  function selectPanel(panel) {
    document.body.dataset.livePanel = panel;
    $("show-live-transcript").setAttribute("aria-pressed", String(panel === "transcript"));
    $("show-live-inspector").setAttribute("aria-pressed", String(panel === "inspector"));
  }
  selectPanel("transcript");
  $("show-live-transcript").onclick = () => selectPanel("transcript");
  $("show-live-inspector").onclick = () => selectPanel("inspector");
  $("outline-expand").onclick = () => {
    const hidden = !$("live-outline-nodes").hidden; $("live-outline-nodes").hidden = hidden;
    $("outline-expand").textContent = hidden ? "展开结构" : "收起结构";
    $("outline-expand").setAttribute("aria-expanded", String(!hidden));
  };
  document.addEventListener("sentence-inspected", event => {
    const source = sources.get(key(event.detail));
    if (source && (!compact || !event.detail.following)) { selected = source; following = event.detail.following; renderCurrent(); }
  });
  document.addEventListener("live-started", () => {
    following = true;
    if (!$("session-setup").hidden) $("toggle-session-setup").click();
  });
  function topic(source) {
    return source.result?.details?.semantic_review?.topic || source.result?.topic || "等待逐句理解";
  }
  function label(source) {
    const speaker = source.speaker ? `说话人${source.speaker} · ` : "";
    const result = source?.result;
    if (!result) return speaker + "原文已记录 · 等待理解";
    return speaker + (result.action_item ? "明确任务" : result.label === "high_value" ? "核心内容" : result.label === "filtered" ? "低相关 / 闲聊" : "一般内容") +
      (result.details?.review_required ? " · 存疑" : "");
  }
  function renderCurrent() {
    if (!selected) return;
    $("compact-text").textContent = selected.revised ?? selected.text;
    // 新句落纸：重触发墨迹写入动画（外观由主题 CSS 定义）
    const written = $("compact-text");
    written.classList.remove("ink-write");
    void written.offsetWidth;
    written.classList.add("ink-write");
    $("compact-label").textContent = label(selected);
    $("compact-label").dataset.kind = selected.result?.label || "pending";
    $("compact-edit").disabled = selected.source_id == null;
    const review = selected.result?.details?.semantic_review;
    $("compact-meaning").textContent = review?.reason || selected.result?.reasons?.join("；") || "正在分析当前句，原始文字已保留。";
    const rows = [...sources.values()];
    if (selected.source_id == null) rows.push(selected);
    const index = rows.indexOf(selected);
    const neighborhood = rows.slice(Math.max(0, index - 2), index + 3);
    $("compact-topic").textContent = `当前小点：${topic(selected)} · ` + (selected.source_id == null ? "当前发言 · 持续更新" : `原句 ${neighborhood[0]?.source_id}–${neighborhood.at(-1)?.source_id}`);
    $("compact-context").replaceChildren(...neighborhood.map(source => {
      const button = node("button", source.revised ?? source.text, source === selected ? "active" : "");
      button.onclick = () => { selected = source; following = false; renderCurrent(); };
      return button;
    }));
    if (danmaku) renderDanmakuCurrent();
  }
  function renderDanmakuCurrent() {
    if (!selected) return;
    $("danmaku-label").textContent = label(selected);
    $("danmaku-label").dataset.kind = selected.result?.label || "pending";
    $("danmaku-text").textContent = selected.revised ?? selected.text;
  }
  let danmakuRow = 0;
  function pushDanmaku(source) {
    const feed = $("danmaku-feed");
    const entry = node("div", null, "danmaku-item " + (source.result?.label || "pending") +
      (source.result?.action_item ? " action" : ""));
    const judgement = node("span", label(source), "danmaku-judgement");
    const text = node("span", (source.revised ?? source.text).slice(0, 60), "danmaku-text");
    entry.append(judgement, text);
    entry.style.setProperty("--row", String(danmakuRow % 4));
    entry.style.setProperty("--dur", 16 + (danmakuRow % 3) * 3 + "s");
    danmakuRow += 1;
    entry.addEventListener("animationend", () => entry.remove());
    feed.appendChild(entry);
    while (feed.children.length > 8) feed.firstChild.remove();
  }
  function groups() {
    const grouped = [];
    for (const source of sources.values()) {
      const title = topic(source);
      let group = grouped.at(-1);
      if (!group || group.title !== title) { group = {title, rows: []}; grouped.push(group); }
      group.rows.push(source);
    }
    return grouped;
  }
  function renderOutline() {
    const grouped = groups();
    $("live-outline-status").textContent = `${sources.size}句原文 · ${grouped.length}个话题段 · 实时草图随逐句理解更新，存疑内容保留标记。`;
    const draft = {title: $("meeting-name").value.trim() || "当前会议", draft: true,
      covered_source_ids: [...sources.values()].map(source => source.source_id),
      sections: grouped.map(group => ({title: group.title, points: group.rows.map(source => ({
        title: (source.revised ?? source.text).slice(0, 28),
        detail: label(source) + "。" + (source.revised ?? source.text),
        kind: source.result?.action_item ? "action" : source.result?.details?.semantic_review?.kind === "question" ? "question" : "context",
        evidence: [{source_id: source.source_id, quote: source.text, reading: source.revised ?? source.text}]
      }))}))};
    const available = minutes.filter(entry => entry.sections && ["complete", "stale"].includes(entry.state));
    if (available.length) {
      const covered = Math.max(...available.flatMap(entry => entry.source_ids));
      const tail = draft.sections.map(section => ({...section, points: section.points.filter(point => point.evidence[0].source_id > covered)})).filter(section => section.points.length);
      draft.sections = [...available.flatMap(entry => entry.manual ? [{title: entry.title + " · 人工编辑", points: [{title: "人工小结", detail: entry.manual_text,
        kind: "context", evidence: entry.context_sources.filter(row => entry.source_ids.includes(row.source_id)).map(row => ({source_id: row.source_id, quote: row.text, reading: row.revised ?? row.text}))}]}] :
        entry.sections.map(section => ({...section, title: section.title + (entry.state === "stale" ? " · 需重新核对" : ""),
          points: section.points.map(point => ({...point, title: point.title + (point.status === "uncertain" ? " · 待核实" : "")}))}))), ...tail];
    }
    const coveredIds = new Set(latestStructure?.covered_source_ids || []);
    const structureStale = !!latestStructure && [...sources.values()].some(source => !coveredIds.has(source.source_id));
    (compact ? compactMap : fullMap).render(latestStructure || (grouped.length ? draft : null), structureStale);
  }
  let outlineFrame = null;
  function changed() {
    renderCurrent();
    if (outlineFrame !== null) return;
    outlineFrame = requestAnimationFrame(() => { outlineFrame = null; renderOutline(); });
  }
  function add(source) {
    if (activeMeeting && source.meeting_id && source.meeting_id !== activeMeeting) {
      sources.clear(); latestStructure = null; selected = null; following = true;
      rollingView.render(source.meeting_id, []);
    }
    if (source.meeting_id) activeMeeting = source.meeting_id;
    const current = sources.get(key(source));
    if (current && (source.revision || 0) < (current.revision || 0)) return;
    const candidate = source.decisions?.at(-1);
    const result = candidate && (candidate.analysis_revision || 0) >= (current?.result?.analysis_revision ?? -1) ? candidate : current?.result;
    sources.set(key(source), {...current, ...source, result});
    if (following || !selected || selected === current) selected = sources.get(key(source));
  }
  function event(value) {
    if (!activeMeeting || (value.id || value.meeting_id) === activeMeeting) rollingView.event(value);
    if (value.type === "transcript") { preview = null; $("compact-partial").textContent = ""; add(value); changed(); }
    if (["partial", "preview_decision"].includes(value.type) && value.preview_id) {
      if (preview?.preview_id === value.preview_id && preview.preview_revision > value.preview_revision) return;
      preview = {...value, result: value.type === "preview_decision" ? value : null};
      if (following) { selected = preview; renderCurrent(); }
      if (danmaku && value.type === "preview_decision") pushDanmaku(preview);
    }
    if (value.type === "decision") {
      for (const id of value.source_ids || []) {
        const source = sources.get(`${value.session_id}:${id}`);
        if (source && (source.result?.analysis_revision ?? -1) < (value.analysis_revision || 0)) source.result = value;
      }
      if (danmaku) {
        for (const id of value.source_ids || []) {
          const source = sources.get(`${value.session_id}:${id}`);
          if (source) pushDanmaku(source);
        }
      }
      changed();
    }
    if (value.type === "transcript_revision") {
      const source = sources.get(key(value)); if (source) Object.assign(source, value);
      for (const entry of minutes) if (entry.context_sources.some(row => row.source_id === value.source_id)) entry.state = "stale";
      if (activeMeeting) rollingView.render(activeMeeting, minutes);
      if (!latestStructure?.manual) latestStructure = null;
      changed();
    }
    if (value.type === "partial") $("compact-partial").textContent = value.text ? "识别中：" + value.text : "";
    if (value.type === "meeting_structure" && activeMeeting && value.id === activeMeeting) { latestStructure = value.structure; renderOutline(); }
    if (value.type === "live_audio") {
      const labels = {idle: "尚未开始", listening: "正在录制", starting: "准备中", reconnecting: "恢复连接中", switching: "切换来源中", stopping: "保存中", stopped: "已暂停或结束", error: "录制出错"};
      $("compact-status").textContent = labels[value.state] + (value.name ? " · " + value.name : "");
      $("compact-pause").disabled = value.state !== "listening";
      $("compact-resume").disabled = value.state !== "stopped";
      $("compact-stop").disabled = ["idle", "stopping"].includes(value.state);
      const budget = Number($("response-budget").value);
      $("compact-delay").textContent = value.error || (value.lag_seconds > budget ? `识别积压 ${value.lag_seconds} 秒，已超过设定等待；音频继续保存。` : value.lag_seconds ? `待识别 ${value.lag_seconds} 秒` : "");
    }
  }
  async function restore() {
    const response = await fetch("/api/transcript"); if (!response.ok) throw Error("读取实时原稿失败");
    const snapshot = await response.json(); for (const source of snapshot.sentences) add(source); changed();
    if (snapshot.current_preview) event(snapshot.current_preview);
    const progress = await fetch("/api/rolling-summaries"); if (!progress.ok) throw Error("读取过程小结失败");
    const state = await progress.json();
    if (state.meeting_id) rollingView.render(state.meeting_id, state.entries);
    rollingView.event({type: "rolling_summary_progress", ...state});
  }
  restore().catch(error => { $("live-outline-status").textContent = error.message; });
  renderOutline();
  return {event: value => {
    if (value.type === "stream_gap") restore().catch(error => { $("live-outline-status").textContent = error.message; });
    event(value);
  }};
}
