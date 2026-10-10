// 主界面：SSE 消费决策/摘要/状态事件，麦克风走 WebSocket 推 PCM
import { createSourceView } from "./summary-sources.js";
import { createTranscriptView } from "./transcript-view.js";
import { createFulltextView } from "./fulltext-view.js";
(function () {
  const $ = (id) => document.getElementById(id);
  const transcript = $("transcript");
  const transcriptView = createTranscriptView(transcript);
  const fulltext = createFulltextView(transcript, transcriptView);
  const decisionLog = $("decision-log");
  const partial = $("partial");
  const summary = $("summary");
  summary.addEventListener("source-locate", (event) => {
    transcriptView.locate(event.detail.sessionId, event.detail.seq);
  });
  const conn = $("conn");
  let currentTopic = "";
  const kept = $("kept");
  function audioStatus(text) { $("audio-status").textContent = text; }
  function timeLabel(seconds) {
    return Math.floor(seconds / 60) + ":" + String(Math.floor(seconds % 60)).padStart(2, "0");
  }
  $("choose-audio").hidden = !window.webkit?.messageHandlers?.openAudio;
  $("choose-audio").addEventListener("click", () => window.webkit.messageHandlers.openAudio.postMessage({}));
  $("export-notes").addEventListener("click", () => {
    if (window.webkit?.messageHandlers?.exportNotes) {
      window.webkit.messageHandlers.exportNotes.postMessage({});
    } else {
      const link = document.createElement("a");
      link.href = "/api/export";
      link.download = "stream-filter.md";
      link.click();
    }
  });
  $("stop-audio").addEventListener("click", async () => {
    audioStatus("正在停止，等待当前识别完成…");
    const response = await fetch("/api/audio/stop", {method: "POST", headers: {"Content-Type": "application/json"}, body: "{}"});
    if (!response.ok) throw Error(await response.text());
    audioStatus("已停止，可导入其他录音");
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
    switch (event.type) {
      case "pairing_required":
        requirePairing();
        break;
      case "stream_gap":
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
        break;
      case "partial":
        partial.textContent = "… " + event.text;
        break;
      case "decision":
        onDecision(event);
        break;
      case "summary":
        onSummary(event);
        break;
      case "summary_error":
        summary.innerHTML = '<span class="error">摘要不可用：' + esc(event.error) + "</span>";
        break;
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
    }
  }

  function onDecision(event) {
    if (!fulltext.update(event)) return;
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

  function onSummary(event) {
    if (event.stats) {
      $("reduction").textContent = "输入压缩 " + fmtPct(event.stats.char_reduction);
    }
    if (Array.isArray(event.items)) {
      summary.replaceChildren();
      function heading(text) {
        const title = document.createElement("div");
        title.className = "section";
        const label = document.createElement("b");
        label.textContent = text;
        title.appendChild(label);
        summary.appendChild(title);
      }
      function entry(text, seqs) {
        const row = document.createElement("div");
        row.className = "section";
        row.textContent = "· " + text;
        row.appendChild(createSourceView(event.session_id, seqs));
        summary.appendChild(row);
      }
      heading("【要点】");
      for (const item of event.items) {
        entry(item.content, item.source_seqs);
      }
      heading("【行动项】");
      if (!event.actions || !event.actions.length) {
        const empty = document.createElement("div");
        empty.className = "section dim";
        empty.textContent = "无";
        summary.appendChild(empty);
      }
      for (const action of event.actions || []) {
        const owner = action.owner || "未说明";
        const deadline = action.deadline || "未说明";
        entry(action.content + "｜负责人 " + owner + "｜期限 " + deadline, action.source_seqs);
      }
      return;
    }
    let html = "";
    for (const block of event.summary.split(/(?=【)/)) {
      const trimmed = block.trim();
      if (!trimmed) continue;
      if (trimmed.startsWith("【")) {
        html += '<div class="section"><b>' + esc(trimmed) + "</b></div>";
      } else {
        html += '<div class="section">' + esc(trimmed) + "</div>";
      }
    }
    summary.innerHTML = html || '<span class="dim">（空摘要）</span>';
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
    $("audio-input").hidden = !state.local;
    $("btn-file").hidden = !state.local;
    $("file-path").hidden = !state.local;
    $("btn-mic").hidden = !state.local;
    if (state.local) {
      const response = await fetch("/api/pairing/addresses");
      if (!response.ok) throw new Error("无法读取电脑的局域网地址");
      const result = await response.json();
      for (const address of result.addresses) {
        const option = document.createElement("option");
        option.value = address;
        $("pairing-addresses").appendChild(option);
      }
      if (result.addresses.length === 1) $("pairing-address").value = result.addresses[0];
      if (result.addresses.length === 0) {
        $("pairing-status").textContent = "未检测到局域网地址，请检查电脑网络连接。";
      }
    }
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
    $("reading-profile").value = Object.hasOwn(state.topics, "课程内容") ? "learning" : "meeting";
    if (!state.summary_ready) {
      summary.textContent = "摘要未启用。可以在应用启动设置中选择摘要服务。";
    }
  });

  let pairingTimer = null;
  function clearInvitation() {
    $("pairing-qr").replaceChildren();
    $("pairing-link").hidden = true;
    $("pairing-link").removeAttribute("href");
    clearTimeout(pairingTimer);
  }
  $("pairing-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    clearInvitation();
    const response = await fetch("/api/pairing/token", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ base_url: $("pairing-address").value.trim() }),
    });
    const result = await response.json();
    if (!response.ok) { $("pairing-status").textContent = result.detail; return; }
    $("pairing-qr").innerHTML = result.qr_svg;
    $("pairing-link").href = result.url;
    $("pairing-link").hidden = false;
    $("pairing-status").textContent = "链接只能使用一次，五分钟内有效。";
    pairingTimer = setTimeout(() => {
      clearInvitation();
      $("pairing-status").textContent = "配对链接已过期，请重新生成。";
    }, result.expires_in * 1000);
  });
  $("pairing-revoke").addEventListener("click", async () => {
    const response = await fetch("/api/pairing/revoke", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: "{}",
    });
    if (!response.ok) throw new Error("撤销配对失败");
    clearInvitation();
    $("pairing-status").textContent = "全部手机配对已撤销。";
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
    conn.textContent = "文件转写中…";
    fetch("/api/file", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path, realtime: false }),
    }).then(async (response) => {
      if (!response.ok) audioStatus((await response.json()).detail);
    });
  });

  // ---------- 麦克风 ----------
  let micCtx = null;
  let micStream = null;
  let micNode = null;
  let micWs = null;

  $("btn-mic").addEventListener("click", async () => {
    if (micWs) { stopMic(); return; }
    micStream = await navigator.mediaDevices.getUserMedia({ audio: true });
    micCtx = new AudioContext({ sampleRate: 16000 });
    const sourceNode = micCtx.createMediaStreamSource(micStream);
    micNode = micCtx.createScriptProcessor(4096, 1, 1);
    micWs = new WebSocket(location.origin.replace("http", "ws") + "/ws/audio");
    micWs.binaryType = "arraybuffer";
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
      sourceNode.connect(micNode);
      micNode.connect(micCtx.destination);
      $("btn-mic").textContent = "停止麦克风";
      $("btn-mic").classList.add("active");
      conn.textContent = "麦克风采集中";
    };
    micWs.onclose = () => stopMic();
  });

  function stopMic() {
    if (micNode) micNode.disconnect();
    if (micCtx) { micCtx.close(); micCtx = null; }
    if (micStream) { micStream.getTracks().forEach((t) => t.stop()); micStream = null; }
    if (micWs) { micWs.close(); micWs = null; }
    $("btn-mic").textContent = "开始麦克风";
    $("btn-mic").classList.remove("active");
    conn.textContent = "麦克风已停止";
  }
})();
