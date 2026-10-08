export function createFulltextView(box, transcriptView) {
  const $ = id => document.getElementById(id);
  const sentences = new Map();
  const decisions = new Set();
  const player = $("recording-player");
  let selected = null;
  let following = true;
  let mediaId = null;
  let seek = null;
  let stopAt = null;
  const key = event => event.session_id + ":" + event.source_id;
  const clock = seconds => seconds == null ? "直播" :
    Math.floor(seconds / 60) + ":" + String(Math.floor(seconds % 60)).padStart(2, "0");
  function inspect(item) {
    if (selected) selected.line.classList.remove("current-sentence");
    selected = item;
    item.line.classList.add("current-sentence");
    $("current-sentence").textContent = item.event.text;
    $("sentence-position").textContent = clock(item.event.start) + " · 原句 " + item.event.source_id;
    $("sentence-play").hidden = !item.event.media_id;
    const result = item.result;
    $("sentence-state").textContent = result ?
      (result.action_item ? "Laya · 学习或工作任务" : result.label === "high_value" ? "Laya · 重点信息" :
        result.label === "filtered" ? "Laya · 低相关内容，原文保留" : "Laya · 一般信息") : "原文已记录 · 等待 Laya 判断";
    $("sentence-topic").textContent = result?.topic || "正在判断";
    $("sentence-density").textContent = result ? result.density.toFixed(1) + " / 10" : "正在判断";
    $("sentence-meter").value = result?.density || 0;
    $("sentence-action").textContent = result ?
      (result.action_item ? "包含任务" : "未检出任务") + " · " + Math.round(result.action_probability * 100) + "%" : "正在判断";
    $("sentence-reason").textContent = result ? result.reasons.join("；") || "话题相关，保留原文。" :
      "全文即时累积，逐句判断完成后更新此处。";
    $("sentence-live").textContent = following ? "正在跟随当前句" : "跟随当前句";
  }
  function media(id) {
    if (!id || id === mediaId) return;
    mediaId = id;
    player.src = "/api/audio/media?media_id=" + encodeURIComponent(id);
    player.hidden = false;
  }
  function add(event) {
    const id = key(event);
    if (sentences.has(id)) return;
    const line = document.createElement("article");
    line.className = "line pending";
    line.tabIndex = 0;
    line.dataset.sourceId = event.source_id;
    const time = document.createElement("span");
    time.className = "sentence-time";
    time.textContent = clock(event.start);
    const text = document.createElement("span");
    text.className = "sentence-text";
    text.textContent = event.text;
    line.append(time, text);
    const item = {event, line, result: null};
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
    for (const decision of event.decisions || []) update(decision, false);
  }
  function update(event, track = true) {
    const id = event.session_id + ":" + event.seq;
    const fresh = !decisions.has(id);
    if (track) decisions.add(id);
    for (const sourceId of event.source_ids || []) {
      const item = sentences.get(event.session_id + ":" + sourceId);
      if (!item) continue;
      item.result = event;
      item.line.classList.remove("pending", "normal", "filtered", "high_value");
      item.line.classList.add(event.label);
      item.line.dataset.seq = event.seq;
      item.line.dataset.action = String(event.action_item);
      item.line.title = event.topic + " · 信息密度 " + event.density.toFixed(1);
      if (selected === item) inspect(item);
    }
    transcriptView.refresh();
    return fresh;
  }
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
    for (const sentence of state.sentences) add(sentence);
    if (state.media_id) media(state.media_id);
    if (state.name) $("audio-name").textContent = state.name;
  }
  return {add, update, restore, media};
}
