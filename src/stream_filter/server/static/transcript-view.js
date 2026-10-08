export function createTranscriptView(box) {
  const follow = document.getElementById("follow-transcript");
  const latest = document.getElementById("return-latest");
  const actions = document.getElementById("only-actions");
  const filtered = document.getElementById("show-filtered");
  const stats = document.getElementById("stats");
  const empty = document.getElementById("transcript-empty");
  let following = true;
  let unread = 0;

  function controls() {
    follow.textContent = following ? "暂停跟随" : "继续跟随";
    follow.setAttribute("aria-pressed", String(!following));
    latest.hidden = following;
    latest.textContent = unread ? "回到最新（" + unread + " 个新片段）" : "回到最新";
  }
  function render() {
    const lines = [...box.querySelectorAll(".line")];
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
      "等待会议内容。展开音频输入，选择麦克风或音频文件开始。";
    if (following) box.scrollTop = box.scrollHeight;
    controls();
  }
  function resume() {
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
      if (!following) unread++;
      render();
    },
    reset() {
      unread = 0;
      render();
    },
  };
}
