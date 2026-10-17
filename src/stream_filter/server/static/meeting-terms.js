export function createMeetingTerms(meeting, save) {
  const section = document.createElement("section");
  section.className = "meeting-terms";
  const heading = document.createElement("h3"); heading.textContent = "术语核验";
  const description = document.createElement("p");
  description.textContent = "确认专名与同音错词的正确写法，整场总结和结构图统一使用。ASR原稿保留，可填写核验出处。";
  const list = document.createElement("ul");
  for (const term of meeting.confirmed_terms || []) {
    const item = document.createElement("li");
    item.append(document.createTextNode(`${term.original} → ${term.canonical} · 已确认 · ${term.source_ids.length} 条原句。${term.reason} `));
    if (term.evidence_url) {
      const link = document.createElement("a"); link.textContent = "查看出处";
      link.href = term.evidence_url; link.target = "_blank"; link.rel = "noopener noreferrer";
      item.append(link);
    }
    list.append(item);
  }
  const form = document.createElement("form"); form.className = "terms-form";
  const fields = {};
  for (const [name, label, type] of [["original", "ASR错词", "text"], ["canonical", "正确写法", "text"], ["reason", "确认依据", "text"], ["evidence_url", "出处链接（选填）", "url"]]) {
    const wrapper = document.createElement("label"); wrapper.textContent = label;
    const input = document.createElement("input"); input.type = type; input.required = name !== "evidence_url";
    if (name === "original" || name === "canonical") { input.minLength = 2; input.maxLength = 100; }
    if (name === "reason") input.maxLength = 800;
    input.name = name; wrapper.append(input); form.append(wrapper); fields[name] = input;
  }
  const status = document.createElement("p"); status.setAttribute("role", "status");
  const button = document.createElement("button"); button.type = "submit"; button.textContent = "确认并统一术语";
  fields.original.oninput = () => {
    const count = meeting.sentences.filter(row => !row.deleted && fields.original.value && row.text.includes(fields.original.value)).length;
    status.textContent = `适用于含此错词的 ${count} 条原句。`;
  };
  form.onsubmit = async event => {
    event.preventDefault();
    const term = Object.fromEntries(Object.entries(fields).map(([name, input]) => [name, input.value.trim()]));
    term.evidence_url ||= null;
    term.source_ids = meeting.sentences.filter(row => !row.deleted && row.text.includes(term.original)).map(row => row.source_id);
    if (!term.source_ids.length) { status.textContent = "原稿中没有此错词，请检查填写。"; return; }
    button.disabled = true;
    try { await save(term); }
    catch (error) { status.textContent = error.message; }
    finally { button.disabled = false; }
  };
  form.append(button, status); section.append(heading, description, list, form);
  return section;
}
