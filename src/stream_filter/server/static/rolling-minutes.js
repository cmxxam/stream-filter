import {createTextEditor, element} from "./content-editor.js";

function reading(entry) {
  if (entry.manual_text !== undefined) return entry.manual_text;
  return (entry.sections || []).map(section => section.title + "\n" + section.points.map(point =>
    "• " + point.title + "：" + point.detail + (point.status === "uncertain" ? "（待核实）" : "")).join("\n")).join("\n\n");
}

export function rollingStructure(meeting) {
  const entries = (meeting.rolling_summaries || []).filter(entry => entry.sections && ["complete", "stale"].includes(entry.state));
  if (!entries.length) return null;
  return {title: meeting.meta.name, draft: true,
    covered_source_ids: [...new Set(entries.flatMap(entry => entry.source_ids))],
    sections: entries.flatMap(entry => entry.manual ? [{title: entry.title + " · 人工编辑", points: [{title: "人工小结", detail: entry.manual_text, kind: "context",
      evidence: entry.context_sources.filter(row => entry.source_ids.includes(row.source_id)).map(row => ({source_id: row.source_id, quote: row.text, reading: row.revised ?? row.text}))}]}] : entry.sections.map(section => ({...section,
      title: section.title + (entry.state === "stale" ? " · 需要核对" : ""),
      points: section.points.map(point => ({...point,
        title: point.title + (point.status === "uncertain" ? " · 待核实" : "")}))}))) };
}

export function createRollingMinutes(container, {locate, password = "", changed = () => {}}) {
  const title = element("h2", "过程小结"), status = element("p", "已确认的音频每两分钟形成一份记录，结束时保留尾段。", "rolling-status");
  status.setAttribute("role", "status");
  const list = element("div", "", "rolling-list");
  container.append(title, status, list);
  const entries = new Map(), cards = new Map();
  let meetingId = null;
  const clock = seconds => `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, "0")}`;
  function renderEntry(entry) {
    const old = cards.get(entry.id);
    if (old && old.dataset.revision === String(entry.revision) && old.dataset.state === entry.state) return;
    const root = element("details", "", "rolling-entry"); root.open = old?.open ?? true;
    root.dataset.revision = entry.revision; root.dataset.state = entry.state;
    const heading = element("summary", `${clock(entry.start_s)}–${clock(entry.end_s)} · ${entry.title || "生成中"}`);
    const description = entry.manual ? "人工编辑" : entry.mode === "local_excerpt" ? "本地原文摘录 · 在线总结未开启" : "结合完整语段整理";
    root.append(heading, element("p", description + (entry.state === "stale" ? " · 原稿已变化，请核对" : ""), "rolling-status"));
    if (entry.error) root.append(element("p", entry.error, "content-warning"));
    if (entry.state === "processing") root.append(element("p", "正在连读完整语段并检查原句…"));
    if (entry.manual_text !== undefined) root.append(element("p", entry.manual_text, "rolling-manual"));
    else for (const section of entry.sections || []) {
      root.append(element("h3", section.title));
      for (const point of section.points) {
        const row = element("section", "", "rolling-point");
        row.append(element("strong", point.title + (point.status === "uncertain" ? " · 待核实" : "")), element("p", point.detail));
        for (const source of point.evidence) {
          const jump = element("button", "原句 " + source.source_id); jump.onclick = () => locate(source.source_id); row.append(jump);
        }
        root.append(row);
      }
    }
    for (const check of entry.checks || []) {
      if (check.verdict !== "clear") root.append(element("p", `待核实原句 ${check.source_id}：${check.reason}`, "content-warning"));
    }
    if (["error", "stale", "processing"].includes(entry.state) && !entry.manual) {
      const retry = element("button", "重新生成待处理小结");
      retry.onclick = async () => {
        retry.disabled = true;
        try {
          const response = await fetch(`/api/meetings/${encodeURIComponent(meetingId)}/rolling-summaries/retry`, {
            method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({password})});
          const result = await response.json(); if (!response.ok) throw Error(result.detail || "生成失败");
          render(meetingId, result.rolling_summaries);
        } catch (error) { status.textContent = error.message; }
        finally { retry.disabled = false; }
      };
      root.append(retry);
    }
    if (entry.sections || entry.manual_text !== undefined) {
      const editor = element("details"), toggle = element("summary", "修改这份小结"); editor.append(toggle);
      editor.append(createTextEditor({key: `rolling:${meetingId}:${entry.id}`, label: "过程小结正文", value: reading(entry),
        revision: entry.revision, rows: 8, save: async (text, expected_revision) => {
          const response = await fetch(`/api/meetings/${encodeURIComponent(meetingId)}/rolling-summaries/${entry.id}`, {
            method: "PUT", headers: {"Content-Type": "application/json"}, body: JSON.stringify({text, expected_revision, password})});
          const result = await response.json(); if (!response.ok) throw Error(result.detail || "保存失败");
          entries.set(entry.id, result); changed([...entries.values()]); return result;
        }, reload: async () => {
          const response = await fetch(`/api/meetings/${encodeURIComponent(meetingId)}?` + new URLSearchParams({password}));
          const detail = await response.json(); if (!response.ok) throw Error(detail.detail || "读取失败");
          cards.delete(entry.id); render(meetingId, detail.rolling_summaries);
        }}).root);
      root.append(editor);
    }
    if (old) old.replaceWith(root); else list.append(root);
    cards.set(entry.id, root);
  }
  function render(id, values) {
    if (meetingId !== id) { entries.clear(); cards.clear(); list.replaceChildren(); meetingId = id; }
    for (const entry of values) { entries.set(entry.id, entry); renderEntry(entry); }
    changed([...entries.values()]);
  }
  function event(value) {
    if (value.type === "meeting_rolling_summary") render(value.id, [value.entry]);
    if (value.type === "rolling_summary_progress") {
      if (meetingId && meetingId !== value.meeting_id) render(value.meeting_id, []);
      status.textContent = value.state === "disabled" ? "过程小结已关闭。" : value.state === "processing" ? "正在整理完整语段，已保存的原稿仍可阅读与修改。" : value.error ||
        `已覆盖 ${clock(value.covered_s || 0)} · 原稿确认至 ${clock(value.confirmed_s || 0)} · 下次小结 ${clock(value.next_s || 0)}`;
    }
  }
  return {render, event};
}
