export function createSourceView(sessionId, seqs) {
  if (typeof sessionId !== "string" || !sessionId.trim() ||
      !Array.isArray(seqs) || !seqs.length || seqs.length > 100 ||
      seqs.some((seq) => !Number.isSafeInteger(seq) || seq < 1) ||
      new Set(seqs).size !== seqs.length) {
    throw new Error("摘要来源编号无效");
  }
  const details = document.createElement("details");
  details.className = "source-view";
  const toggle = document.createElement("summary");
  toggle.textContent = "查看原句 " + seqs.map((seq) => "#" + seq).join("、");
  const content = document.createElement("div");
  content.setAttribute("role", "status");
  details.append(toggle, content);
  let loaded = false;
  let loading = false;
  details.addEventListener("toggle", async () => {
    if (!details.open || loaded || loading) return;
    loading = true;
    content.classList.remove("error");
    content.textContent = "正在读取原句…";
    content.setAttribute("aria-busy", "true");
    let completed = false;
    try {
      const query = new URLSearchParams();
      for (const seq of seqs) query.append("seq", String(seq));
      const response = await fetch(
        "/api/sessions/" + encodeURIComponent(sessionId) + "/segments?" + query,
        { cache: "no-store", signal: AbortSignal.timeout(10000) }
      );
      if (response.status === 401) {
        content.classList.add("error");
        content.textContent = "设备配对已失效，请重新配对。";
        const link = document.createElement("a");
        link.href = "/pair";
        link.textContent = "重新配对";
        content.append(" ", link);
      } else if (!response.ok) {
        const error = await response.json();
        content.textContent = error.detail;
        content.classList.add("error");
      } else {
        const result = await response.json();
        if (result.session_id !== sessionId || result.segments.length !== seqs.length ||
            result.segments.some((segment, index) =>
              segment.seq !== seqs[index] || typeof segment.text !== "string")) {
          throw new Error("来源查询响应与摘要编号不一致");
        }
        const list = document.createElement("ol");
        for (const segment of result.segments) {
          const line = document.createElement("li");
          line.value = segment.seq;
          const text = document.createElement("p");
          text.className = "source-text";
          text.textContent = segment.text;
          const locate = document.createElement("button");
          locate.type = "button";
          locate.textContent = "在原文中定位 #" + segment.seq;
          locate.addEventListener("click", () => {
            details.dispatchEvent(new CustomEvent("source-locate", {
              bubbles: true,
              detail: { sessionId, seq: segment.seq },
            }));
          });
          line.append(text, locate);
          list.appendChild(line);
        }
        content.replaceChildren(list);
      }
      loaded = true;
      completed = true;
    } finally {
      loading = false;
      content.removeAttribute("aria-busy");
      if (!completed) {
        content.textContent = "原句读取失败，请检查连接后重新展开。";
        content.classList.add("error");
      }
    }
  });
  return details;
}
