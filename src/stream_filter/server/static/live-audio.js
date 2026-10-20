import { applyRecognitionContext } from "./recognition-context.js?v=mobile-controls-3";
import { describeLiveProgress } from "./live-progress.js?v=live-drain-1";

export function selectedAudioRequest(value) {
  if (value === "microphone") return {source: "microphone"};
  if (value === "system:default") return {source: "system"};
  if (/^system:\d+$/.test(value)) return {source: "system", device_index: Number(value.slice(7))};
  return {pid: Number(value)};
}

export function createLiveAudio() {
  const $ = id => document.getElementById(id);
  const source = $("audio-source");
  const start = $("start-listening");
  const pause = $("pause-listening");
  const stop = $("stop-listening");
  let active = false;
  let available = false;
  let systemCapture = false;
  let runId = null;
  let currentState = "idle";
  let pausedMeeting = null;
  let responseDirty = false;
  const responsePresets = {fast: 6, balanced: 12, careful: 30};
  function describeResponse() {
    const preset = $("response-preset").value;
    if (preset !== "custom") $("response-budget").value = responsePresets[preset];
    $("response-description").textContent = `连续发言最长积累${$("response-budget").value}秒后识别；自然停顿可提前确认。较短语段更快，较长语段保留更多上下文。模型处理另计。`;
  }
  $("response-preset").onchange = () => { responseDirty = true; describeResponse(); };
  $("response-budget").oninput = () => { responseDirty = true; $("response-preset").value = "custom"; describeResponse(); };
  $("rolling-summary").onchange = () => { responseDirty = true; };
  describeResponse();
  async function applyResponse() {
    if (!responseDirty) return;
    if (!$("response-budget").reportValidity()) throw Error("语段等待必须为2至45秒");
    const policy = await request("/api/audio/response-policy", {preset: $("response-preset").value, max_wait_s: Number($("response-budget").value), rolling_summary_s: Number($("rolling-summary").value)});
    responseDirty = false;
    if ($("workspace-response-status")) $("workspace-response-status").textContent = "处理与小结设置已生效。";
    const rolling = policy.rolling_summary_s
      ? `滚动小结每 ${policy.rolling_summary_s >= 60 ? policy.rolling_summary_s / 60 + " 分钟" : policy.rolling_summary_s + " 秒"}一次。`
      : "会中不滚动小结，结束后出完整总结。";
    $("response-description").textContent = policy.backend === "zipformer"
      ? `已采用：连续流式识别，当前句持续分析，短暂停顿后确认。${rolling}`
      : `已采用：最长语段${policy.max_wait_s}秒，预览${policy.preview_s}秒，${rolling}` + policy.note;
    return policy;
  }
  const states = {idle: "尚未开始", starting: "正在准备识别模型", listening: "持续监听中", reconnecting: "正在自动恢复声音连接", switching: "正在切换监听范围", stopping: "正在保存末尾发言", stopped: "监听已停止", error: "监听失败"};
  function failure(message) {
    $("live-error").textContent = message;
    $("live-error").hidden = false;
  }
  async function request(path, body) {
    const response = await fetch(path, body === undefined ? {} : {
      method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)
    });
    if (!response.ok) {
      failure((await response.json()).detail);
      throw Error("监听操作失败，具体原因已显示");
    }
    return response.json();
  }
  function buttons() {
    const resumable = pausedMeeting !== null && currentState === "stopped" && lastStatus.ready !== false;
    start.disabled = ["starting", "stopping", "switching"].includes(currentState) || (currentState === "stopped" && lastStatus.ready === false) || !available || source.value === "";
    start.textContent = resumable ? "继续录制（并入原会议）" : active ? "切换录制来源" : "开始实时录制";
    pause.disabled = currentState !== "listening";
    pause.textContent = "暂停（会议保持进行中）";
    stop.disabled = (!active && !resumable) || currentState === "stopping";
    source.disabled = currentState === "stopping";
    $("response-preset").disabled = active;
    $("response-budget").disabled = active;
    $("rolling-summary").disabled = active;
    if ($("workspace-apply-response")) $("workspace-apply-response").disabled = active;
    if ($("workspace-response-status") && active && !responseDirty) {
      $("workspace-response-status").textContent = "录制中不可修改；暂停并等待尾句处理完成后应用。";
    }
    $("refresh-sources").disabled = currentState === "stopping";
    $("recording-quick-controls").hidden = !active && !resumable;
    $("recording-quick-status").textContent = $("live-state").textContent + " · " + $("live-elapsed").textContent;
    $("recording-quick-pause").disabled = pause.disabled;
    $("recording-quick-resume").disabled = !resumable || start.disabled;
    $("recording-quick-stop").disabled = stop.disabled;
    $("compact-pause").disabled = pause.disabled;
    $("compact-resume").disabled = !resumable || start.disabled;
    $("compact-stop").disabled = stop.disabled;
    document.dispatchEvent?.(new CustomEvent("live-ui-state", {detail: {status: lastStatus, paused: resumable}}));
  }
  let lastStatus = {state: "idle", seconds: 0, level: 0};
  async function refresh() {
    const previous = source.value;
    const result = await request("/api/audio/sources");
    available = result.supported;
    systemCapture = result.capabilities?.system === true;
    $("audio-permission").hidden = true;
    source.replaceChildren();
    const placeholder = new Option(available ? "选择声音来源" : "当前系统不支持声音监听", "");
    source.add(placeholder);
    if (available) {
      for (const app of result.applications) source.add(new Option(app.name, String(app.pid)));
      if (systemCapture) {
        const outputs = result.outputs.filter(item => item.available);
        const defaultOutput = outputs.find(item => item.is_default);
        if (defaultOutput) source.add(new Option(`默认输出 · ${defaultOutput.name}`, "system:default"));
        for (const output of outputs) source.add(new Option(`输出设备 · ${output.name}`, `system:${output.index}`));
      }
      if (result.capabilities?.microphone !== false) source.add(new Option("麦克风 · 自己讲话与外界声音", "microphone"));
      if (previous && [...source.options].some(option => option.value === previous)) source.value = previous;
      else source.value = "";
      $("live-error").hidden = true;
    } else {
      failure(result.error || "当前系统不支持声音采集。");
    }
    buttons();
  }
  function update(event) {
    lastStatus = event;
    currentState = event.state;
    active = ["starting", "listening", "reconnecting", "switching", "stopping"].includes(event.state);
    $("live-state").textContent = states[event.state];
    $("live-indicator").dataset.state = event.state;
    $("live-elapsed").textContent = Math.floor(event.seconds / 60).toString().padStart(2, "0") + ":" + Math.floor(event.seconds % 60).toString().padStart(2, "0");
    $("live-level").value = event.level;
    $("live-detail").textContent = event.state === "listening" ?
      event.name + (event.level > 0.001 ? " · 正在接收声音" : systemCapture ? " · 未检测到明显声音，请向所选输出设备播放" : " · 未检测到明显声音，请在所选软件播放") + (event.lag_seconds ? " · 待识别 " + event.lag_seconds + " 秒" : "") :
      event.state === "reconnecting" ? "正在自动开始下一轮声音连接，已保存的音频继续识别。" :
      event.state === "switching" ? "正在切换所选来源，全文继续保留。" :
      event.state === "stopping" ? describeLiveProgress(event) :
      event.state === "stopped" ? "采集已停止，保存结果见上方提示；暂停后可继续同一场会议。" : systemCapture ? "选择默认或指定输出设备；将采集该设备上所有应用的播放声音。" : "选择正在播放的软件或浏览器后开始监听。";
    $("reading-profile").disabled = active;
    document.querySelector(".recording-strip").hidden = active;
    const visibleError = event.error || (event.verify_error ? "云端识别复核失败：" + event.verify_error : "");
    $("live-error").hidden = !visibleError;
    if (visibleError) failure(visibleError);
    if (event.verify_stats) $("live-detail").textContent += ` · 复核 ${event.verify_stats.checked} 句，修订 ${event.verify_stats.corrected} 句，云端 ${event.verify_billed_seconds || 0} 秒`;
    if (event.run_id && event.run_id !== runId && active) {
      runId = event.run_id;
      document.dispatchEvent(new CustomEvent("live-started"));
    }
    buttons();
  }
  source.addEventListener("change", buttons);
  $("recording-quick-pause").onclick = () => pause.click();
  $("recording-quick-resume").onclick = () => start.click();
  $("recording-quick-stop").onclick = () => {
    const sharedStop = $("workspace-stop");
    (sharedStop || stop).click();
  };
  $("refresh-sources").addEventListener("click", refresh);
  $("audio-permission").addEventListener("click", async () => {
    await request("/api/audio/permission", {});
    await refresh();
  });
  start.addEventListener("click", async () => {
    $("live-error").hidden = true;
    start.disabled = true;
    try {
      if (!source.value) { failure(systemCapture ? "请先选择输出设备" : "请先选择具体软件、浏览器或麦克风"); return; }
      await applyRecognitionContext();
      if (!active) await applyResponse();
      const destination = {topic: $("recording-topic").value, name: $("meeting-name").value.trim()};
      update(await request(active ? "/api/audio/scope" : "/api/audio/live", {...destination, ...selectedAudioRequest(source.value)}));
    } finally {
      buttons();
    }
  });
  stop.addEventListener("click", async () => {
    stop.disabled = true;
    try {
      await request("/api/audio/stop", {});
      update(await request("/api/audio/live"));
    } finally {
      buttons();
    }
  });
  pause.addEventListener("click", async () => {
    pause.disabled = true;
    try {
      const result = await request("/api/audio/pause", {});
      pausedMeeting = result.meeting;
      update(await request("/api/audio/live"));
    } finally {
      buttons();
    }
  });
  document.addEventListener("meeting-saved", () => { pausedMeeting = null; buttons(); });
  async function restore() {
    const policy = await request("/api/audio/response-policy");
    if (!responseDirty) {
      $("response-preset").value = policy.preset;
      $("response-budget").value = policy.max_wait_s;
      $("rolling-summary").value = String(policy.rolling_summary_s);
      describeResponse();
    }
    await refresh();
    await syncSettings(await request("/api/mobile/settings"));
  }
  async function syncSettings(settings) {
    if (!responseDirty && settings.response) {
      $("response-preset").value = settings.response.preset;
      $("response-budget").value = settings.response.max_wait_s;
      $("rolling-summary").value = String(settings.response.rolling_summary_s);
      describeResponse();
    }
    pausedMeeting = settings.capabilities?.resume ? settings.meeting_id : null;
    const status = await request("/api/audio/live");
    if (pausedMeeting && !source.value) {
      source.value = status.source === "system" ? `system:${status.device_index}` : status.source === "microphone" ? "microphone" : String(status.pid);
    }
    update(status);
  }
  for (const id of ["response-preset", "response-budget", "rolling-summary"]) {
    $(id).addEventListener("change", () => {
      if ($("workspace-response-status")) $("workspace-response-status").textContent = "已编辑，尚未应用；开始或继续录制时也会应用。";
    });
  }
  return {update, restore, syncSettings, applyResponse};
}
