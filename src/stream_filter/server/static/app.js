// 主界面：SSE 消费决策/摘要/状态事件，麦克风走 WebSocket 推 PCM
(function () {
  const $ = (id) => document.getElementById(id);
  const transcript = $("transcript");
  const decisionLog = $("decision-log");
  const partial = $("partial");
  const summary = $("summary");
  const conn = $("conn");
  const stats = window.streamFilterStats = { segments: 0, filtered: 0, high_value: 0, char_reduction: null };
  let currentTopic = "";

  function fmtPct(x) { return Math.round(x * 100) + "%"; }

  function esc(text) {
    const div = document.createElement("span");
    div.textContent = text;
    return div.innerHTML;
  }

  // ---------- SSE ----------
  const source = new EventSource("/events");
  source.onopen = () => { conn.textContent = "已连接"; conn.className = "conn ok"; };
  source.onerror = () => { conn.textContent = "连接断开，重试中…"; conn.className = "conn err"; };
  source.onmessage = (msg) => {
    let event;
    try { event = JSON.parse(msg.data); } catch { return; }
    handle(event);
  };

  function handle(event) {
    switch (event.type) {
      case "partial":
        partial.textContent = "… " + event.text;
        break;
      case "decision":
        onDecision(event);
        break;
      case "pet_state":
        window.streamFilterPet && window.streamFilterPet.setState(event.state);
        partial.textContent = "";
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
        break;
    }
  }

  function onDecision(event) {
    const line = document.createElement("div");
    line.className = "line " + event.label;
    const meta = '<span class="meta">#' + event.seq + " " + esc(event.topic) + " " +
      event.density.toFixed(1) + " " + event.latency_ms.toFixed(0) + "ms</span>";
    let extra = "";
    if (event.action_item) extra += '<span class="badge">行动项</span>';
    if (event.label === "filtered") extra += '<span class="reason">' + esc(event.reasons[0] || "") + "</span>";
    line.innerHTML = meta + esc(event.text) + extra;
    transcript.appendChild(line);
    while (transcript.children.length > 300) transcript.removeChild(transcript.firstChild);
    if (event.label === "filtered" && !$("show-filtered").checked) line.style.display = "none";
    line.scrollIntoView({ block: "end" });

    const row = document.createElement("div");
    row.className = "row";
    row.innerHTML =
      '<span class="who">#' + event.seq + "</span> " +
      '<span class="num">' + event.label + " " + event.topic + " 密度" + event.density.toFixed(1) +
      " 行动" + event.action_probability.toFixed(2) + " " + event.latency_ms.toFixed(0) + "ms</span> " +
      esc(event.reasons.join("；"));
    decisionLog.prepend(row);
    while (decisionLog.children.length > 120) decisionLog.removeChild(decisionLog.lastChild);

    $("latency").textContent = event.latency_ms.toFixed(0) + " ms";
    stats.segments++;
    if (event.label === "filtered") stats.filtered++;
    if (event.label === "high_value") stats.high_value++;
  }

  function onSummary(event) {
    if (event.stats) {
      stats.char_reduction = event.stats.char_reduction;
      $("reduction").textContent = "输入压缩 " + fmtPct(event.stats.char_reduction);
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
  fetch("/api/state").then((r) => r.json()).then((state) => {
    topicsCache = state.topics;
    currentTopic = state.current_topic;
    $("current-topic").textContent = state.current_topic;
    renderTopics();
    $("strength").value = state.strength;
    $("strength-value").textContent = state.strength;
    if (!state.summary_ready) {
      summary.innerHTML = '<span class="error">摘要层未配置（缺少 API 凭据或未启用 Ollama），主链路不受影响</span>';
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

  $("show-filtered").addEventListener("change", (e) => {
    for (const line of transcript.querySelectorAll(".line.filtered")) {
      line.style.display = e.target.checked ? "" : "none";
    }
  });

  $("btn-file").addEventListener("click", () => {
    const path = $("file-path").value.trim();
    if (!path) { conn.textContent = "请先填写音频路径"; return; }
    conn.textContent = "文件转写中…";
    fetch("/api/file", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path, realtime: true }),
    }).then((r) => r.json()).then((resp) => {
      if (resp.error) conn.textContent = resp.error;
    });
  });

  $("btn-pet").addEventListener("click", () => {
    window.open("/pet", "_blank", "width=200,height=220");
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
