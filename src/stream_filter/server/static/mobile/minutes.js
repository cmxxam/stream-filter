import {decisionFor} from "./state.js?v=mobile-history-3";
export function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}
export function referenceIds(point, rows) {
  const valid = new Set(rows.map(row => row.source_id));
  const direct = [...(point.source_ids || []), ...(point.evidence || []).map(item => item.source_id)];
  if (direct.length) return [...new Set(direct.filter(id => valid.has(id)))];
  const result = [];
  for (const seq of point.source_seqs || []) {
    const matching = rows.filter(row => (row.decisions || []).some(item => item.seq === seq && (!point.session_id || item.session_id === point.session_id)));
    if (matching.length === 1) result.push(matching[0].source_id);
  }
  return [...new Set(result)];
}
function refs(parent, point, data, locate) {
  const ids = referenceIds(point, data.sentences);
  for (const id of ids) {
    const button = element("button", `原句 ${id}`, "reference");
    button.type = "button"; button.onclick = () => locate(id); parent.append(button);
  }
  if (!ids.length) parent.append(element("p", "没有可定位的原句引用。", "source-note"));
}
function savedText(parent, text) {
  for (const line of String(text || "").split("\n")) {
    if (!line.trim()) continue;
    const heading = /^(#{1,6})\s+(.+)$/.exec(line);
    parent.append(element(heading ? "h3" : "p", heading ? heading[2] : line));
  }
}
export function renderMinutes(parent, data, locate) {
  const heading = title => parent.append(element("h2", title));
  heading("过程小结 · 已保存版本");
  parent.append(element("p","校对更新下方原文；已有小结与总结保留生成时版本，原稿变化后请沿引用核对。","source-note"));
  for (const entry of data.rolling_summaries || []) {
    const box = element("article");
    box.append(element("h3",entry.title || "已有过程小结"),element("p",[entry.origin || "来源未标明",entry.manual ? "人工修订" : "",entry.stale || entry.state === "stale" ? "原稿已变化，请核对" : "请结合原句核对",entry.note].filter(Boolean).join(" · "),"source-note"));
    if (entry.manual_text) savedText(box, entry.manual_text);
    else for (const section of entry.sections || []) {
      box.append(element("h3",section.title === "已记录内容" ? "生成时的原文摘录" : section.title || "生成时的原文摘录"));
      for (const point of section.points || []) {
        box.append(element("p",point.title === point.detail ? point.title : [point.title,point.detail].filter(Boolean).join("：")));
        refs(box, point, data, locate);
      }
    }
    parent.append(box);
  }
  if (!data.rolling_summaries?.length) parent.append(element("p","尚无已保存的小结。","empty"));
  heading("行动项 · 模型判断");
  const actions = data.sentences.filter(row => decisionFor(row)?.action_item);
  for (const row of actions) { const box=element("article"); box.append(element("p",row.revised ?? row.text)); refs(box,{source_ids:[row.source_id]},data,locate); parent.append(box); }
  if (!actions.length) parent.append(element("p","当前版本没有标为行动项的原句。","empty"));
  heading("已有整场总结");
  parent.append(element("p",[data.meta.summary_manual ? "人工修订" : "来源未标明",data.meta.summary_stale ? "原稿已变化，请核对" : "请核对原文"].join(" · "),"source-note"));
  savedText(parent,data.summary || "尚无已保存的整场总结。");
  heading("结构概览");
  if (data.structure) parent.append(element("p",[data.structure.manual ? "人工修订" : data.structure.origin || "来源未标明",data.structure.model,"请结合原句核对"].filter(Boolean).join(" · "),"source-note"));
  if (data.meta.structure_stale) parent.append(element("p","原稿已变化，结构需核对。","source-note"));
  for (const section of data.structure?.sections || []) {
    const box=element("details"); box.open=true; box.append(element("summary",section.title || "主题"));
    for (const point of section.points || []) { box.append(element("h3",point.title || "要点"),element("p",point.detail || "")); refs(box,point,data,locate); }
    parent.append(box);
  }
  if (!data.structure?.sections?.length) parent.append(element("p","尚无已保存的结构。","empty"));
  heading("已有译文");
  for (const item of data.translations || []) {
    const box=element("article"); box.append(element("h3",item.language || "已有译文"),element("p",item.text),element("p",[item.origin || "来源未标明",item.model,item.stale ? "原稿已变化，请核对" : "请核对原文"].filter(Boolean).join(" · "),"source-note")); refs(box,{source_ids:[item.source_id]},data,locate); parent.append(box);
  }
  if (!data.translations?.length) parent.append(element("p","尚无已有译文；查看页面不会触发生成。","empty"));
}
