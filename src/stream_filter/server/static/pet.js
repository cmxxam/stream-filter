// 桌宠：SSE 驱动状态机，单击弹统计气泡，双击回主界面（独立窗口时）
(function () {
  const STATE_LABEL = {
    idle: "空闲",
    listening: "监听中",
    filtering: "过滤中",
    detected: "高价值检出",
    noise: "噪声已滤",
  };

  const dock = document.getElementById("pet-dock");
  if (!dock) return;

  dock.innerHTML =
    '<div id="pet" class="s-idle">' +
    '  <svg viewBox="0 0 120 120">' +
    '    <circle class="pet-ring" cx="60" cy="60" r="54" stroke-dasharray="42 60"/>' +
    '    <ellipse class="pet-body" cx="60" cy="66" rx="40" ry="36"/>' +
    '    <polygon class="pet-body" points="30,48 38,22 52,42" />' +
    '    <polygon class="pet-body" points="90,48 82,22 68,42" />' +
    '    <rect class="eye" x="42" y="56" width="10" height="14" rx="5"/>' +
    '    <rect class="eye" x="68" y="56" width="10" height="14" rx="5"/>' +
    '    <path d="M52 84 Q60 90 68 84" stroke="#d7deeb" stroke-width="2.5" fill="none" stroke-linecap="round"/>' +
    '  </svg>' +
    '  <div class="bubble"></div>' +
    "</div>";

  const pet = dock.querySelector("#pet");
  const bubble = dock.querySelector(".bubble");
  let bubbleTimer = null;

  function setState(state) {
    if (!STATE_LABEL[state]) return;
    pet.className = "s-" + state;
    show(STATE_LABEL[state], 1600);
  }

  function show(text, ms) {
    bubble.textContent = text;
    bubble.classList.add("show");
    clearTimeout(bubbleTimer);
    bubbleTimer = setTimeout(() => bubble.classList.remove("show"), ms);
  }

  pet.addEventListener("click", () => {
    const stats = window.streamFilterStats || {};
    show(
      "片段 " + (stats.segments ?? "-") +
      "  滤除 " + (stats.filtered ?? "-") +
      "  高价值 " + (stats.high_value ?? "-") +
      "\n压缩 " + (stats.char_reduction != null ? Math.round(stats.char_reduction * 100) + "%" : "-"),
      3000
    );
  });

  pet.addEventListener("dblclick", () => {
    if (document.documentElement.classList.contains("pet-only")) {
      window.open("/", "_blank");
    }
  });

  window.streamFilterPet = { setState };
})();
