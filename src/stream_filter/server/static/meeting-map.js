import { diagramStyle } from "./diagram-style.js";
const ns = "http://www.w3.org/2000/svg";
const kinds = {knowledge: "知识", decision: "结论", action: "任务", question: "问题", context: "背景"};
function svgElement(tag, attrs = {}, text) {
  const node = document.createElementNS(ns, tag);
  for (const [name, value] of Object.entries(attrs)) node.setAttribute(name, value);
  if (text !== undefined) node.textContent = text;
  return node;
}
function wrap(text, width) {
  const lines = []; let line = "", count = 0;
  for (const character of text) {
    const size = /[\x00-\x7f]/.test(character) ? 0.55 : 1;
    if (count + size > width) { lines.push(line); line = ""; count = 0; }
    line += character; count += size;
  }
  if (line) lines.push(line);
  return lines;
}

export function createMeetingMap(container, {generate, locate, edit, realtime = false}) {
  container.classList.add("meeting-map");
  if (realtime) container.dataset.realtime = "true";
  // 结构图初始明暗跟随页面主题；未注册的主题回退到系统深浅偏好
  const darkPageThemes = [];
  const pageTheme = localStorage.getItem("stream-filter.theme");
  let theme = pageTheme
    ? (darkPageThemes.includes(pageTheme) ? "dark" : "light")
    : matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  const markerId = "map-arrow-" + crypto.randomUUID();
  const element = (tag, text, className) => {
    const node = document.createElement(tag);
    if (text) node.textContent = text;
    if (className) node.className = className;
    return node;
  };
  const heading = element("div", "", "map-heading");
  const intro = element("div");
  intro.append(element("h2", "会议内容结构"), element("p", "浏览主题概览，展开要点并核对原句。"));
  const update = element("button", "生成或更新结构图", "primary"), editButton = element("button", "编辑结构图");
  editButton.hidden = !edit; editButton.onclick = edit; heading.append(intro, editButton, update);
  update.hidden = !generate;
  const status = element("p", "会议结束后自动生成，也可以在记录过程中更新。"); status.setAttribute("role", "status");
  const toolbar = element("div", "", "map-toolbar");
  const overview = element("button", "主题概览"), all = element("button", "全部要点");
  const fit = element("button", "适合窗口"), minus = element("button", "缩小"), plus = element("button", "放大");
  const download = element("button", "导出SVG结构图"); download.disabled = true;
  const themeButton = element("button", theme === "dark" ? "浅色图" : "深色图");
  toolbar.append(overview, all, fit, minus, plus, themeButton, download);
  const searchLabel = element("label", "搜索主题或要点", "map-search");
  const search = element("input"); search.type = "search"; search.placeholder = "查找概念、任务或原句…";
  search.setAttribute("aria-label", "搜索主题或要点"); searchLabel.append(search);
  const topicIndex = element("div", "", "map-topic-index"); topicIndex.setAttribute("aria-label", "主题目录");
  const canvas = element("div", "", "map-canvas"); canvas.tabIndex = 0;
  canvas.setAttribute("aria-label", "会议结构图，可滚动浏览全部节点");
  const details = element("section", "", "map-details"); details.hidden = true;
  const auditPanel = element("details", "", "map-audit"); auditPanel.hidden = true;
  const auditSummary = element("summary", "查看整场复核与待回听内容");
  const auditList = element("div", "", "map-audit-list"); auditPanel.append(auditSummary, auditList);
  container.append(heading, status, auditPanel, toolbar, searchLabel, topicIndex, canvas, details);
  let data = null, svg = null, scale = 1, height = 0, mode = "full", activeSection = null, stale = false;
  let autoFit = true;
  let drawingWidth = 960;
  let viewChosen = false;
  themeButton.onclick = () => { theme = theme === "light" ? "dark" : "light"; themeButton.textContent = theme === "dark" ? "浅色图" : "深色图"; if (svg) svg.dataset.theme = theme; };
  const reveal = () => details.scrollIntoView({block: "nearest", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth"});
  function showPoint(point, append = false) {
    if (!append) details.replaceChildren();
    details.hidden = false;
    details.append(element("h3", kinds[point.kind] + " · " + point.title), element("p", point.detail));
    for (const record of data.audit?.records || []) {
      if (point.audit_point_ids?.includes(record.point_id)) details.append(element("p", "整场复核：" + record.reason, "map-review-reason"));
    }
    for (const evidence of point.evidence) {
      const jump = element("button", "查看原句 " + evidence.source_id); jump.onclick = () => locate(evidence.source_id);
      if (evidence.reading && evidence.reading !== evidence.quote) {
        details.append(element("p", "校订阅读：" + evidence.reading), element("p", "ASR原始记录："));
      }
      details.append(element("blockquote", evidence.quote), jump);
    }
    if (!append) reveal();
  }
  function showSection(section) {
    viewChosen = true;
    activeSection = section; mode = "full"; draw();
    details.replaceChildren(); details.hidden = false;
    for (const point of section.points) showPoint(point, true);
    canvas.scrollTop = 0;
  }
  function buildSvg(sections, view, interactive) {
    const narrow = interactive && canvas.clientWidth > 0 && canvas.clientWidth < 560;
    const width = narrow ? Math.max(280, canvas.clientWidth - 2) : 960;
    const layout = [];
    if (!narrow && view === "full") {
      for (const section of sections.filter(section => section.points.length)) {
        const rows = Math.ceil(section.points.length / 2);
        const laneHeight = 64 + rows * 92 + (rows - 1) * 18 + 18;
        layout.push({section, rows, laneHeight});
      }
    }
    const totalHeight = narrow ? 140 + sections.reduce((sum, section) => sum + 116 + (view === "overview" ? 0 : section.points.length * 116), 0)
      : view === "overview" ? Math.max(300, 200 + Math.ceil(sections.length / 3) * 124)
      : layout.length ? 170 + layout.reduce((sum, lane) => sum + lane.laneHeight + 26, 0) : 300;
    const drawing = svgElement("svg", {viewBox: `0 0 ${width} ${totalHeight}`, width, height: totalHeight, xmlns: ns, role: "img", "data-theme": theme, "aria-label": data.title + "内容结构图"});
    const defs = svgElement("defs"); defs.append(svgElement("style", {}, diagramStyle));
    const marker = svgElement("marker", {id: markerId, viewBox: "0 0 10 10", refX: 8, refY: 5, markerWidth: 5, markerHeight: 5, orient: "auto-start-reverse"});
    marker.append(svgElement("path", {d: "M 0 0 L 10 5 L 0 10 z", class: "diagram-arrow"})); defs.append(marker);
    const lanesLayer = svgElement("g"), arrows = svgElement("g"), cards = svgElement("g");
    drawing.append(defs, svgElement("rect", {width, height: totalHeight, class: "map-surface"}), lanesLayer, arrows, cards);
    function connect(x1, y1, x2, y2, vertical = false) {
      const path = vertical ? `M${x1} ${y1} C${x1} ${(y1+y2)/2},${x2} ${(y1+y2)/2},${x2} ${y2}`
        : `M${x1} ${y1} C${(x1+x2)/2} ${y1},${(x1+x2)/2} ${y2},${x2} ${y2}`;
      arrows.append(svgElement("path", {d: path, class: "diagram-flow", "marker-end": `url(#${markerId})`}));
    }
    function card(x, cy, width, label, subtitle, kind, action, description = "", badgeCount = 0) {
      const group = svgElement("g", {transform: `translate(${x} ${cy - 46})`, class: "diagram-node " + kind});
      group.append(svgElement("title", {}, label + (description ? "：" + description : "")));
      group.append(svgElement("rect", {width, height: 92, rx: 8, class: "c-mask"}), svgElement("rect", {width, height: 92, rx: 8, class: "c-frame"}));
      group.append(svgElement("rect", {x: 0, y: 13, width: 4, height: 66, rx: 2, class: "c-accent"}));
      const lines = wrap(label, width / 14 - (badgeCount > 0 ? 3.5 : 2));
      lines.slice(0, 3).forEach((line, index) => group.append(svgElement("text", {x: 16, y: 25 + index * 19, class: "t-primary", "font-size": 13, "font-weight": 600}, line + (index === 2 && lines.length > 3 ? "…" : ""))));
      group.append(svgElement("text", {x: 16, y: 80, class: "t-muted", "font-size": 11}, subtitle));
      if (badgeCount > 0) {
        const badge = svgElement("g", {class: "diagram-badge" + (kind === "action" ? " action" : ""), transform: `translate(${width - 14} 14)`});
        badge.append(svgElement("circle", {r: 10}), svgElement("text", {y: 3.5, "text-anchor": "middle"}, String(badgeCount)));
        if (interactive && action) {
          badge.setAttribute("tabindex", "0"); badge.setAttribute("role", "button");
          badge.setAttribute("aria-label", label + "：查看 " + badgeCount + " 条引用");
          badge.addEventListener("click", event => { event.stopPropagation(); action(); });
          badge.addEventListener("keydown", event => { if (["Enter", " "].includes(event.key)) { event.preventDefault(); action(); } });
        }
        group.append(badge);
      }
      if (interactive && action) {
        group.setAttribute("tabindex", "0"); group.setAttribute("role", "button"); group.setAttribute("aria-label", label);
        group.addEventListener("click", action);
        group.addEventListener("keydown", event => { if (["Enter", " "].includes(event.key)) { event.preventDefault(); action(); } });
      }
      cards.append(group);
    }
    if (narrow) {
      card(16, 70, width - 32, data.title, "全文 · " + data.covered_source_ids.length + " 条原句", "root");
      let y = 186, previousY = 116, previousX = width / 2;
      for (const section of sections) {
        connect(realtime ? previousX : width / 2, previousY, width / 2, y - 46, true);
        card(16, y, width - 32, section.title, "主题 · " + section.points.length + " 个要点", "topic", () => showSection(section));
        previousY = y + 46; previousX = width / 2; y += 116;
        if (view !== "overview") for (const point of section.points) {
          connect(realtime ? previousX : 28, previousY, realtime ? width / 2 + 6 : 28, y - 46, true);
          card(28, y, width - 44, point.title, kinds[point.kind] + " · " + point.evidence.length + " 条引用",
            point.kind === "action" ? "action" : "point", () => showPoint(point), point.detail, point.evidence.length);
          previousY = y + 46; previousX = width / 2 + 6; y += 116;
        }
      }
    } else if (view === "overview") {
      sections.forEach((section, index) => connect(480, 116, 160 + index % 3 * 320, 154 + Math.floor(index / 3) * 124, true));
      card(350, 70, 260, data.title, "主题概览 · " + sections.length + " 个主题", "root");
      sections.forEach((section, index) => card(24 + index % 3 * 320, 200 + Math.floor(index / 3) * 124, 272, section.title, "展开 " + section.points.length + " 个要点", "topic", () => showSection(section)));
    } else {
      const laneX = 24, laneWidth = 912;
      const lanes = [];
      let laneY = 170;
      for (const lane of layout) {
        const points = lane.section.points.map((point, index) => ({
          point,
          x: laneX + 24 + (index % 2) * 454,
          cy: laneY + 64 + Math.floor(index / 2) * 110 + 46,
        }));
        lanes.push({...lane, laneY, middle: laneY + lane.laneHeight / 2, points});
        laneY += lane.laneHeight + 26;
      }
      if (realtime && lanes.length) {
        arrows.append(svgElement("path", {d: `M134 116 V140 H12 V${lanes.at(-1).laneY + 34}`, class: "diagram-flow"}));
        for (const lane of lanes) arrows.append(svgElement("path", {
          d: `M12 ${lane.laneY + 34} H${laneX}`,
          class: "diagram-flow", "marker-end": `url(#${markerId})`,
        }));
      } else {
        for (const lane of lanes) connect(134, 116, laneX + 4, lane.middle);
      }
      for (const lane of lanes) {
        lanesLayer.append(svgElement("rect", {x: laneX, y: lane.laneY, width: laneWidth, height: lane.laneHeight, rx: 14, class: "diagram-lane"}));
        if (interactive) {
          const hit = svgElement("rect", {x: laneX + 8, y: lane.laneY + 10, width: 620, height: 46, rx: 8, class: "diagram-lane-hit", tabindex: "0", role: "button", "aria-label": "查看主题：" + lane.section.title});
          hit.addEventListener("click", () => showSection(lane.section));
          hit.addEventListener("keydown", event => { if (["Enter", " "].includes(event.key)) { event.preventDefault(); showSection(lane.section); } });
          lanesLayer.append(hit);
        }
        lanesLayer.append(svgElement("text", {x: laneX + 20, y: lane.laneY + 36, class: "t-primary", "font-size": 15, "font-weight": 650}, lane.section.title));
        lanesLayer.append(svgElement("text", {x: laneX + 20, y: lane.laneY + 54, class: "t-muted", "font-size": 11}, "主题 · " + lane.section.points.length + " 个要点" + (interactive ? " · 点击标题聚焦" : "")));
        for (const {point, x, cy} of lane.points) {
          card(x, cy, 430, point.title, kinds[point.kind] + " · " + point.evidence.length + " 条引用",
            point.kind === "action" ? "action" : "point", () => showPoint(point), point.detail, point.evidence.length);
        }
      }
      card(24, 70, 220, data.title, "全文 · " + data.covered_source_ids.length + " 条原句", "root");
    }
    return {drawing, totalHeight, width};
  }
  function resize() { if (svg) { svg.setAttribute("width", drawingWidth * scale); svg.setAttribute("height", height * scale); } }
  function draw() {
    canvas.replaceChildren(); topicIndex.replaceChildren(); details.hidden = true;
    if (!data) { svg = null; status.textContent = "尚未生成结构图。"; return; }
    const query = search.value.trim().toLocaleLowerCase();
    const sections = (activeSection ? [activeSection] : data.sections).map(section => {
      if (!query || section.title.toLocaleLowerCase().includes(query)) return section;
      return {...section, points: section.points.filter(point => [point.title, point.detail, ...point.evidence.map(item => item.quote)].join(" ").toLocaleLowerCase().includes(query))};
    }).filter(section => section.points.length);
    overview.setAttribute("aria-pressed", String(mode === "overview")); all.setAttribute("aria-pressed", String(mode === "full"));
    for (const section of sections) {
      const jump = element("button", section.title + "（" + section.points.length + "）");
      jump.setAttribute("aria-label", "查看主题：" + section.title); jump.onclick = () => showSection(section); topicIndex.append(jump);
    }
    if (!sections.length) { status.textContent = query ? "没有找到相关主题或要点。" : "尚无可确认要点，请查看整场复核中的待回听内容。"; svg = null; return; }
    const built = buildSvg(sections, mode, true); svg = built.drawing; height = built.totalHeight; drawingWidth = built.width;
    canvas.append(svg); if (autoFit && canvas.clientWidth) scale = Math.min(1, Math.max(0.15, canvas.clientWidth / drawingWidth)); resize();
    status.textContent = (data.draft ? "实时整理 · 待整场核验 · " : stale ? "原稿已更新，请核对引用。" : "已保存 · ") + sections.length + " 个主题 · " + sections.reduce((sum, section) => sum + section.points.length, 0) + " 个要点" + (data.manual ? " · 人工编辑" : "");
  }
  overview.onclick = () => { viewChosen = true; mode = "overview"; activeSection = null; draw(); canvas.scrollTop = 0; };
  all.onclick = () => { viewChosen = true; mode = "full"; activeSection = null; draw(); canvas.scrollTop = 0; };
  search.oninput = () => { activeSection = null; draw(); canvas.scrollTop = 0; };
  fit.onclick = () => { autoFit = true; scale = Math.min(1, Math.max(0.15, canvas.clientWidth / drawingWidth)); resize(); };
  plus.onclick = () => { autoFit = false; scale = Math.min(2, scale * 1.2); resize(); };
  minus.onclick = () => { autoFit = false; scale = Math.max(0.15, scale / 1.2); resize(); };
  new ResizeObserver(() => {
    if (!autoFit || !canvas.clientWidth) return;
    const width = canvas.clientWidth < 560 ? Math.max(280, canvas.clientWidth - 2) : 960;
    if (svg && width !== drawingWidth) { draw(); return; }
    scale = Math.min(1, Math.max(0.15, canvas.clientWidth / drawingWidth)); resize();
  }).observe(canvas);
  update.onclick = async () => {
    if (data?.manual && !confirm("重新生成会创建新版本并保留已保存的人工结构图，继续吗？")) return;
    update.disabled = true; status.textContent = "正在分析完整原稿并整理整场主题…";
    try { const result = await generate({replaceManual: !!data?.manual}); if (result) render(result); }
    catch (error) { status.textContent = error.message; }
    finally { update.disabled = false; }
  };
  download.onclick = () => {
    const exported = buildSvg(data.sections, "full", false).drawing;
    const content = new XMLSerializer().serializeToString(exported);
    if (window.webkit?.messageHandlers?.exportStructure) { window.webkit.messageHandlers.exportStructure.postMessage({svg: content}); return; }
    const url = URL.createObjectURL(new Blob([content], {type: "image/svg+xml;charset=utf-8"}));
    const link = element("a"); link.href = url; link.download = (data.title || "会议") + "-结构图.svg"; link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  function render(structure, isStale = false) {
    const first = !data, selectedTitle = activeSection?.title;
    const scroll = {left: canvas.scrollLeft, top: canvas.scrollTop};
    data = structure; stale = isStale;
    activeSection = selectedTitle ? data?.sections.find(section => section.title === selectedTitle) || null : null;
    auditList.replaceChildren(); auditPanel.hidden = !data?.audit;
    if (data?.audit) {
      const records = data.audit.records || [];
      const uncertain = records.filter(record => record.status === "uncertain").length;
      const removed = records.filter(record => record.status === "removed").length;
      auditSummary.textContent = `整场复核 · ${uncertain} 项待回听 · ${removed} 项已剔除`;
      const labels = {supported: "保留", corrected: "已修正", uncertain: "待回听", removed: "已剔除"};
      for (const record of records) {
        const entry = element("details", "", "map-audit-entry");
        entry.append(element("summary", labels[record.status] + " · " + record.title), element("p", record.reason));
        if (record.draft) entry.append(element("p", "原草稿：" + record.draft.title + "。" + record.draft.detail));
        entry.append(element("p", "复核内容：" + record.detail));
        for (const evidence of record.evidence) {
          const jump = element("button", "查看原句 " + evidence.source_id); jump.onclick = () => locate(evidence.source_id);
          entry.append(element("blockquote", evidence.quote), jump);
        }
        auditList.append(entry);
      }
    }
    if (first || (realtime && !viewChosen)) mode = data && data.sections.reduce((sum, section) => sum + section.points.length, 0) > 12 ? "overview" : "full";
    download.disabled = !data; draw();
    canvas.scrollLeft = scroll.left; canvas.scrollTop = scroll.top;
  }
  return {render, progress(event) {
    status.textContent = event.error ? "结构图生成失败：" + event.error : event.phase === "organizing" ? "正在整理已复核主题与重复要点…" : event.phase === "reviewing" ? "正在核对整场原稿、后续纠正与存疑内容…" : `正在分析全文 · 步骤 ${event.completed + 1} / ${event.total}`;
  }};
}
