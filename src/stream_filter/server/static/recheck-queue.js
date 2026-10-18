export function createRecheckQueue(container, {comparison, locate}) {
  const count = container.querySelector("summary span");
  const toggle = container.querySelector("input");
  const status = container.querySelector("[role=status]");
  const list = container.querySelector(".recheck-queue-list");
  const recover = container.querySelector("#recover-rechecks");
  const labels = {queued: "待复查", waiting: "等待", running: "复识别中", completed: "待人工核对", stale: "已取消", error: "失败", cancelled: "已停止"};
  function render(state) {
    toggle.checked = state.enabled;
    const jobs = state.jobs;
    const pending = jobs.filter(job => ["queued", "waiting"].includes(job.state)).length;
    const running = jobs.filter(job => job.state === "running").length;
    const completed = jobs.filter(job => job.state === "completed").length;
    const errors = jobs.filter(job => job.state === "error").length;
    count.textContent = `等待 ${pending} · 处理中 ${running} · 已复查 ${completed}` + (errors ? ` · 失败 ${errors}` : "");
    status.textContent = state.enabled ? "疑似错词自动排队。录音暂停或转写完成后使用本地模型复查；候选须核对后采纳。" : "自动复识别已暂停，现有任务与结果保留；正在执行的语段会完成。";
    if (state.error) status.textContent = "自动复查已停止：" + state.error;
    if (state.recovering) status.textContent = "正在从本地会议文件夹恢复未完成复查…";
    if (state.skipped_locked) status.textContent += ` 已跳过 ${state.skipped_locked} 个上锁目录，解锁后可点击“恢复未完成复查”。`;
    if (state.recovery_errors?.length) status.textContent += " " + state.recovery_errors.map(error => error.meeting_id + "：" + error.message).join("；");
    recover.disabled = Boolean(state.recovering);
    list.replaceChildren();
    for (const job of jobs) for (const report of job.results) comparison(report);
    for (const job of jobs.slice(-12).reverse()) {
      const row = document.createElement("article"); row.className = "recheck-queue-item";
      const title = document.createElement("strong");
      title.textContent = `${labels[job.state]} · ${job.start.toFixed(1)}–${job.end.toFixed(1)}秒 · ${job.source_ids.length}句` + (job.restored ? " · " + job.meeting_name : "");
      const message = document.createElement("p"); message.textContent = job.message;
      const reason = document.createElement("p"); reason.textContent = "触发依据：" + job.annotations.map(note => note.original + " → " + (note.candidates.join(" / ") || "待确认")).join("；");
      row.append(title, message, reason);
      for (const sourceId of job.source_ids) {
        const button = document.createElement("button"); button.textContent = "查看原句 " + sourceId;
        button.onclick = () => locate(sourceId, job.session_id, job);
        row.append(button);
      }
      list.append(row);
    }
  }
  toggle.onchange = async () => {
    toggle.disabled = true;
    try {
      const response = await fetch("/api/audio-recheck/queue", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({enabled: toggle.checked})});
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || "保存复查设置失败");
      render(result);
    } catch (error) { status.textContent = error.message; }
    finally { toggle.disabled = false; }
  };
  recover.onclick = async () => {
    recover.disabled = true;
    try {
      const response = await fetch("/api/audio-recheck/queue/recover", {method: "POST", headers: {"Content-Type": "application/json"}, body: "{}"});
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || "恢复复查失败");
      render(result);
    } catch (error) { status.textContent = error.message; }
    finally { recover.disabled = false; }
  };
  async function restore() {
    try {
      const response = await fetch("/api/audio-recheck/queue");
      if (!response.ok) throw new Error("读取自动复查队列失败");
      render(await response.json());
    } catch (error) { status.textContent = error.message; }
  }
  return {render, restore};
}
