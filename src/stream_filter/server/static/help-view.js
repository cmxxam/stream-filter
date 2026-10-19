export function createHelpView() {
  const $ = id => document.getElementById(id);
  let loaded = false;
  let sections = [];
  async function load(document = "guide") {
    $("help-status").textContent = "正在读取教程…";
    const response = await fetch("/api/help/" + document);
    if (!response.ok) throw Error(await response.text());
    const renderer = new window.marked.Renderer();
    renderer.html = () => "";
    const article = $("help-article");
    article.innerHTML = window.marked.parse(await response.text(), {renderer});
    for (const anchor of article.querySelectorAll("a")) {
      const href = anchor.getAttribute("href");
      if (/^https?:/.test(href)) {
        anchor.target = "_blank"; anchor.rel = "noopener noreferrer";
      } else {
        anchor.removeAttribute("href");
      }
    }
    const nodes = [...article.children];
    article.replaceChildren();
    sections = [];
    let section = null;
    for (const node of nodes) {
      if (!section || node.tagName === "H2") {
        section = documentElement("section", "help-section");
        section.id = "help-section-" + sections.length;
        sections.push(section); article.append(section);
      }
      section.append(node);
    }
    $("help-toc").replaceChildren();
    for (const section of sections) {
      const title = section.querySelector("h1,h2");
      if (!title) continue;
      const button = documentElement("button", "help-toc-item");
      button.textContent = title.textContent;
      button.onclick = () => section.scrollIntoView({behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth"});
      $("help-toc").append(button);
      section._tocButton = button;
    }
    $("help-search").value = "";
    loaded = true; search();
  }
  function documentElement(tag, className) {
    const element = document.createElement(tag); element.className = className; return element;
  }
  function search() {
    const words = $("help-search").value.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean);
    let matches = 0;
    for (const section of sections) {
      section.hidden = !words.every(word => section.textContent.toLocaleLowerCase().includes(word));
      if (section._tocButton) section._tocButton.hidden = section.hidden;
      if (!section.hidden) matches += 1;
    }
    $("help-status").textContent = words.length ? (matches ? "找到 " + matches + " 个相关章节" : "没有找到相关章节，试试“录制”“校对”或“文件夹”。") : "教程保存在软件内，随时可以查看。";
  }
  $("help-search").addEventListener("input", search);
  $("help-home").onclick = () => load();
  $("help-components").onclick = () => load("components");
  $("help-changes").onclick = () => load("changes");
  return {open: async (query = "") => {
    if (!loaded) await load();
    if (query) { $("help-search").value = query; search(); }
  }};
}
