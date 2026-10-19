export function createTranscriptView(box) {
  const follow = document.getElementById("follow-transcript");
  const latest = document.getElementById("return-latest");
  const actions = document.getElementById("only-actions");
  const filtered = document.getElementById("show-filtered");
  const stats = document.getElementById("stats");
  const empty = document.getElementById("transcript-empty");
  const notice = document.getElementById("reading-notice");
  let following = true;
  let unread = 0;

  function controls() {
    follow.textContent = following ? "暂停跟随" : "继续跟随";
    follow.setAttribute("aria-pressed", String(!following));
    latest.hidden = following;
    latest.textContent = unread ? "回到最新（" + unread + " 个新片段）" : "回到最新";
  }
  function render() {
    const lines = [...box.querySelectorAll(".line:not(.live-preview)")];
    let visible = 0;
    let actionCount = 0;
    for (const line of lines) {
      const action = line.dataset.action === "true";
      if (action) actionCount++;
      line.hidden = (actions.checked && !action) ||
        (!filtered.checked && line.classList.contains("filtered"));
      if (!line.hidden) visible++;
    }
    stats.textContent = "当前视图 " + lines.length + " 个片段 · 行动项 " +
      actionCount + " 个 · 显示 " + visible + " 个";
    empty.hidden = visible > 0;
    empty.textContent = lines.length ? "当前筛选没有匹配片段。调整筛选可查看原文。" :
      "等待会议内容。先选择声音来源并开始录制，或从“其他输入”处理已有材料。";
    if (following) box.scrollTop = box.scrollHeight;
    controls();
  }
  function resume() {
    notice.textContent = "";
    for (const line of box.querySelectorAll(".located")) line.classList.remove("located");
    following = true;
    unread = 0;
    render();
  }
  follow.addEventListener("click", () => {
    if (!following) { resume(); return; }
    following = false;
    controls();
  });
  latest.addEventListener("click", resume);
  box.addEventListener("scroll", () => {
    if (following && box.scrollHeight - box.clientHeight - box.scrollTop > 2) {
      following = false;
      controls();
    }
  }, { passive: true });
  actions.addEventListener("change", render);
  filtered.addEventListener("change", render);
  render();
  return {
    added(line, event) {
      line.dataset.action = String(event.action_item);
      line.dataset.seq = String(event.seq);
      line.dataset.sessionId = event.session_id;
      if (!following) unread++;
      render();
    },
    reset() {
      notice.textContent = "";
      unread = 0;
      render();
    },
    refresh: render,
    locate(sessionId, seq, notify = true) {
      const line = [...box.querySelectorAll(".line")].find((entry) =>
        entry.dataset.sessionId === sessionId && entry.dataset.seq === String(seq));
      if (!line) {
        notice.textContent = "原句 #" + seq + " 不在当前阅读视图中，请在摘要来源中查看。";
        return;
      }
      following = false;
      actions.checked = false;
      filtered.checked = true;
      render();
      for (const entry of box.querySelectorAll(".located")) entry.classList.remove("located");
      line.classList.add("located");
      line.tabIndex = -1;
      line.focus({ preventScroll: true });
      if (notify) box.dispatchEvent(new CustomEvent("sentence-locate", {detail: {sessionId, seq}}));
      const bounds = box.getBoundingClientRect();
      const target = line.getBoundingClientRect();
      box.scrollTop += target.top - bounds.top - (box.clientHeight - target.height) / 2;
      notice.textContent = "已显示全部片段，定位原句 #" + seq + "。";
    },
  };
}
