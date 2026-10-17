export function createMeetingQuality(meeting, {review, locate}) {
  const panel = document.createElement("section");
  panel.className = "meeting-quality";
  panel.dataset.meetingId = meeting.id;
  panel.setAttribute("aria-label", "原稿核验状态");
  const rows = meeting.quality || meeting.sentences.filter(row => !row.deleted).map(row => ({source_id: row.source_id, verdict: "unchecked"}));
  const counts = verdict => rows.filter(row => row.verdict === verdict).length;
  const heading = document.createElement("h3"); heading.textContent = "原稿核验";
  const status = document.createElement("p"); status.className = "quality-coverage";
  status.textContent = `共 ${rows.length} 句，未检查 ${counts("unchecked")} 句，存在疑点 ${counts("suspect") + counts("incomplete")} 句，人工修订 ${counts("manual")} 句`;
  const note = document.createElement("p"); note.className = "quality-explanation";
  note.textContent = "分类相关不代表文字正确。未发现文本异常也不能保证逐字准确；疑点保留原文，需结合录音核实。";
  const button = document.createElement("button"); button.textContent = "检查整场原稿";
  const progress = document.createElement("p"); progress.className = "quality-progress"; progress.setAttribute("role", "status");
  button.onclick = async () => {
    button.disabled = true;
    progress.textContent = "正在逐句检查，已完成的结果会保存；原稿与录音保留。";
    const response = await review();
    if (!response.ok) {
      const error = await response.json();
      progress.textContent = "检查未完成：" + (error.detail || `请求失败（${response.status}）`);
      button.disabled = false;
      return;
    }
    await locate(null);
  };
  panel.append(heading, status, note, button, progress);
  const issues = document.createElement("div"); issues.className = "quality-issues";
  for (const row of rows.filter(row => ["suspect", "incomplete"].includes(row.verdict))) {
    const item = document.createElement("button"); item.className = "quality-issue";
    const words = (row.issues || []).map(issue => issue.original).join("、");
    item.textContent = `原句 ${row.source_id}${words ? " · " + words : " · 语意不完整"}：${row.reason}`;
    item.onclick = () => locate(row.source_id);
    issues.append(item);
  }
  panel.append(issues);
  return panel;
}
