// 主题切换：读取 /api/themes 列出主题文件，卡片选择并记忆，动态替换主题样式表
const STORAGE_KEY = "stream-filter.theme";
// 内置主题的展示信息，主题目录以服务端响应为准。
const BUILTIN = [
  {id: "default", name: "墨韵", description: "宣纸为底，浓墨为文；山水只作极淡底纹", swatch: ["#f5f1e6", "#fffdf7", "#26211a"]},
];
const SAFE_ID = /^[a-z0-9][a-z0-9-]*$/;

function builtin(id) {
  return BUILTIN.find(theme => theme.id === id);
}

export function applyTheme(id) {
  if (!SAFE_ID.test(id)) return;
  document.getElementById("theme-link").href = "/static/themes/" + id + ".css";
  localStorage.setItem(STORAGE_KEY, id);
}

export function currentTheme() {
  return localStorage.getItem(STORAGE_KEY) || "default";
}

export function initThemeLink() {
  applyTheme(currentTheme());
}

export function createThemePicker(container, status) {
  let themes = [];
  function render() {
    container.replaceChildren();
    for (const theme of themes) {
      const card = document.createElement("button");
      card.type = "button";
      card.className = "theme-card";
      card.setAttribute("aria-pressed", String(theme.id === currentTheme()));
      const preview = document.createElement("span");
      preview.className = "theme-swatch";
      const colors = theme.swatch || builtin(theme.id)?.swatch || ["var(--panel-2)", "var(--panel)", "var(--accent)"];
      for (const color of colors.slice(0, 3)) {
        const chip = document.createElement("i");
        chip.style.background = color;
        preview.appendChild(chip);
      }
      const name = document.createElement("strong");
      name.textContent = theme.name || theme.id;
      const description = document.createElement("span");
      description.textContent = theme.description || "";
      description.className = "theme-description";
      card.append(preview, name, description);
      card.addEventListener("click", () => {
        applyTheme(theme.id);
        render();
        if (status) status.textContent = "外观已切换为「" + (theme.name || theme.id) + "」。";
      });
      container.appendChild(card);
    }
  }
  async function load() {
    const response = await fetch("/api/themes");
    if (!response.ok) throw Error(`读取主题列表失败：HTTP ${response.status}`);
    const data = await response.json();
    const listed = Array.isArray(data) ? data : data.themes;
    if (!Array.isArray(listed) || !listed.every(theme => theme && SAFE_ID.test(theme.id))) {
      throw Error("主题列表格式错误");
    }
    if (!listed.some(theme => theme.id === "default")) throw Error("主题列表缺少默认主题");
    themes = listed;
    render();
  }
  window.addEventListener("storage", event => {
    if (event.key === STORAGE_KEY) render();
  });
  load().catch(error => {
    if (status) status.textContent = error.message;
    throw error;
  });
  render();
}
