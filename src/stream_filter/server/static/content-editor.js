const drafts = new Map();
export function textDraft(key, value, revision) {
  const draft = drafts.get(key) || {value, revision, dirty: false};
  if (!draft.dirty) { draft.value = value; draft.revision = revision; }
  drafts.set(key, draft);
  return draft;
}
export const hasContentDrafts = () => [...drafts.values()].some(draft => draft.dirty);
window.addEventListener("beforeunload", event => {
  if ([...drafts.values()].some(draft => draft.dirty)) { event.preventDefault(); event.returnValue = ""; }
});

export function element(tag, text = "", className = "") {
  const node = document.createElement(tag); node.textContent = text;
  if (className) node.className = className;
  return node;
}

export function createTextEditor({key, label, value, revision, save, reload, onInput, rows = 6, maxLength = 12000}) {
  const draft = drafts.get(key) || {value, revision, dirty: false}; drafts.set(key, draft);
  if (!draft.dirty) { draft.value = value; draft.revision = revision; }
  const root = element("section", "", "content-text-editor");
  const field = element("textarea"); field.value = draft.value; field.rows = rows; field.maxLength = maxLength;
  field.setAttribute("aria-label", label);
  const actions = element("div", "", "content-editor-actions");
  const submit = element("button", "保存修改", "primary"), refresh = element("button", "重新读取");
  const status = element("p", draft.dirty ? "草稿尚未保存" : "修改后点击保存，也可按 Ctrl / Command + Enter。", "content-save-status");
  status.setAttribute("role", "status");
  if (draft.dirty && draft.revision !== revision) status.textContent = "原内容已更新，当前草稿保留。请核对最新版本。";
  field.oninput = () => { draft.value = field.value; draft.dirty = true; status.textContent = "草稿尚未保存"; onInput?.(field.value); };
  submit.onclick = async () => {
    const sent = field.value, expected = draft.revision;
    submit.disabled = true; status.textContent = "正在保存…";
    try {
      const result = await save(sent, expected);
      draft.revision = result.revision;
      draft.dirty = field.value !== sent;
      status.textContent = draft.dirty ? "提交内容已保存，继续输入的内容尚未保存。" : "已保存";
    } catch (error) { status.textContent = error.message + " 当前草稿已保留。"; }
    finally { submit.disabled = false; }
  };
  refresh.onclick = async () => {
    if (draft.dirty && !confirm("重新读取会放弃这处尚未保存的草稿，继续吗？")) return;
    drafts.delete(key); await reload();
  };
  field.onkeydown = event => {
    if ((event.ctrlKey || event.metaKey) && event.key === "Enter") { event.preventDefault(); submit.click(); }
  };
  root.addEventListener("click", event => event.stopPropagation());
  root.addEventListener("keydown", event => event.stopPropagation());
  actions.append(submit, refresh); root.append(field, actions, status);
  return {root, field, draft, status};
}

async function request(url, body, method = "PUT") {
  const response = await fetch(url, {method, headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
  const result = await response.json();
  if (!response.ok) throw new Error(result.detail || "保存失败，请重试");
  return result;
}

export function createContentWorkspace(container, {navigate, changed}) {
  let meeting = null, password = "", tab = "original", selected = null, language = "英语";
  const heading = element("div", "", "content-heading"), title = element("h1", "编辑会议内容");
  const description = element("p", "录制可以继续。修改保留原始记录，保存后显示结果。");
  const refresh = element("button", "刷新已保存内容"); heading.append(title, refresh);
  const tabs = element("div", "", "reading-tabs"), body = element("div", "", "content-edit-body");
  const status = element("p", "请开始记录或打开一场会议。"); status.setAttribute("role", "status");
  const buttons = new Map();
  for (const [name, label] of [["original", "原文"], ["translation", "译文"], ["summary", "总结"], ["structure", "结构图"]]) {
    const button = element("button", label); button.onclick = () => { tab = name; render(); }; buttons.set(name, button); tabs.append(button);
  }
  container.append(heading, description, tabs, status, body);
  async function read(id) {
    const url = id ? "/api/meetings/" + encodeURIComponent(id) + (password ? "?password=" + encodeURIComponent(password) : "") : "/api/meeting-content";
    const response = await fetch(url); const result = await response.json();
    if (!response.ok) throw new Error(result.detail || "读取会议失败");
    return id ? result : result.meeting;
  }
  async function load(id = meeting?.id) {
    status.textContent = "正在读取…";
    try { meeting = await read(id); render(); }
    catch (error) { status.textContent = error.message; }
  }
  refresh.onclick = () => load();
  function sourcePicker() {
    const label = element("label", "选择原句"), select = element("select"); select.setAttribute("aria-label", "选择编辑的原句");
    const sources = meeting.sentences.filter(row => !row.deleted);
    if (!sources.some(row => row.source_id === selected)) selected = sources.at(-1)?.source_id ?? null;
    for (const source of sources) {
      const option = element("option", "原句 " + source.source_id + "：" + (source.revised ?? source.text).slice(0, 70));
      option.value = source.source_id; select.append(option);
    }
    select.value = selected ?? ""; select.onchange = () => { selected = Number(select.value); render(); };
    label.append(select); body.append(label);
    return sources.find(row => row.source_id === selected);
  }
  function render() {
    body.replaceChildren(); for (const [name, button] of buttons) button.setAttribute("aria-pressed", String(name === tab));
    if (!meeting) { status.textContent = "开始记录后可以编辑原文；也可以从会议文件夹打开已有会议。"; return; }
    const current = meeting, secret = password, currentLanguage = language;
    const route = suffix => "/api/meetings/" + encodeURIComponent(current.id) + suffix;
    title.textContent = meeting.meta.name; status.textContent = "编辑" + ({original: "原文", translation: "译文", summary: "总结", structure: "结构图"}[tab]) + " · 原始记录保留";
    if (tab === "structure") { renderStructure(); return; }
    if (tab === "summary") {
      const editor = createTextEditor({key: "summary:" + meeting.id, label: "编辑会议总结", value: meeting.summary,
        revision: meeting.meta.summary_revision || 0, rows: 16, maxLength: 20000, reload: () => load(),
        save: async (text, expected) => {
          const result = await request(route("/summary"), {text, expected_revision: expected, password: secret});
          current.summary = text; current.meta.summary_revision = result.revision; current.meta.summary_manual = true;
          current.meta.summary_stale = false; current.meta.structure_stale = true;
          changed?.(current.id); return result;
        }});
      const generate = element("button", "重新生成总结");
      generate.onclick = async () => {
        if ((editor.draft.dirty || meeting.meta.summary_manual) && !confirm("将生成新的总结版本，保留已保存的旧版本。尚未保存的草稿继续保留，继续吗？")) return;
        generate.disabled = true; editor.status.textContent = "正在生成总结…";
        try { await request(route("/summarize"), {password: secret, replace_manual: true, expected_revision: current.meta.summary_revision || 0}, "POST"); if (meeting.id === current.id) await load(); }
        catch (error) { editor.status.textContent = error.message; }
        finally { generate.disabled = false; }
      };
      body.append(editor.root, generate); return;
    }
    const source = sourcePicker();
    if (!source) { body.append(element("p", "还没有已确认的原句。")); return; }
    if (tab === "original") {
      const editor = createTextEditor({key: "original:" + meeting.id + ":" + source.source_id, label: "编辑原文 " + source.source_id,
        value: source.revised ?? source.text, revision: source.revision || 0, maxLength: 4000, reload: () => load(),
        save: async (text, expected) => {
          await request(route("/transcript"), {password: secret, sentences: [{source_id: source.source_id, text, expected_revision: expected}]});
          source.revised = text; source.revision = expected + 1;
          current.meta.summary_stale = true; current.meta.structure_stale = true;
          for (const translation of current.translations) if (translation.source_id === source.source_id) translation.stale = true;
          changed?.(current.id); return {revision: source.revision};
        }});
      const raw = element("details"), summary = element("summary", "查看第一次识别文字"); raw.append(summary, element("p", source.text));
      body.append(editor.root, raw); return;
    }
    body.append(element("p", "原文：" + (source.revised ?? source.text)));
    const label = element("label", "译文语言"), languages = element("select"); languages.setAttribute("aria-label", "译文语言");
    for (const name of ["英语", "中文", "日语", "韩语", "法语", "德语", "西班牙语"]) {
      const option = element("option", name); option.value = name; languages.append(option);
    }
    languages.value = language; languages.onchange = () => { language = languages.value; render(); }; label.append(languages); body.append(label);
    const previous = meeting.translations.find(row => row.source_id === source.source_id && row.language === language);
    if (previous?.stale) body.append(element("p", "原文已修改，这份译文需要重新核对。", "content-warning"));
    const editor = createTextEditor({key: "translation:" + meeting.id + ":" + source.source_id + ":" + language,
      label: "编辑译文", value: previous?.text || "", revision: previous?.revision || 0, reload: () => load(),
      save: async (text, expected) => {
        const result = await request(route("/translations"), {password: secret, translations: [{source_id: source.source_id,
          language: currentLanguage, text, expected_revision: expected, source_revision: source.revision || 0}]});
        current.translations = result.translations; changed?.(current.id);
        return result.translations.find(row => row.source_id === source.source_id && row.language === currentLanguage);
      }});
    const generate = element("button", "生成本句译文");
    generate.onclick = async () => {
      if ((editor.draft.dirty || previous?.origin === "manual") && !confirm("生成会创建新的译文版本，保留已保存的旧版本和当前草稿，继续吗？")) return;
      generate.disabled = true; editor.status.textContent = "正在翻译…";
      try {
        const result = await request(route("/translate"), {password: secret, language: currentLanguage, source_ids: [source.source_id],
          expected_revisions: {[source.source_id]: source.revision || 0}}, "POST");
        current.translations = result.translations; if (meeting.id === current.id) render();
      } catch (error) { editor.status.textContent = error.message; }
      finally { generate.disabled = false; }
    };
    body.append(editor.root, generate, element("p", "可以直接填写译文。生成译文会将对应文字发送到已配置的在线服务。"));
  }
  function renderStructure() {
    const current = meeting, secret = password;
    const route = suffix => "/api/meetings/" + encodeURIComponent(current.id) + suffix;
    const key = "structure:" + meeting.id;
    const saved = meeting.structure;
    if (meeting.meta.structure_stale) body.append(element("p", "依据内容已经更新，请核对要点及引用后保存。", "content-warning"));
    if (drafts.has(key) && !drafts.get(key).dirty && drafts.get(key).revision !== (saved?.revision || 0)) drafts.delete(key);
    const draft = drafts.get(key) || {revision: saved?.revision || 0, dirty: false, value: {
      title: saved?.title || meeting.meta.name,
      sections: (saved?.sections || []).map(section => ({title: section.title, points: section.points.map(point => ({title: point.title,
        detail: point.detail, kind: point.kind, source_ids: point.evidence.map(row => row.source_id)}))})),
      source_revisions: Object.fromEntries(meeting.sentences.map(row => [row.source_id, row.revision || 0]))}};
    drafts.set(key, draft);
    const panel = element("div", "", "structure-editor");
    const editStatus = element("p", draft.dirty ? "结构图草稿尚未保存" : "修改标题、主题和要点后保存。"); editStatus.setAttribute("role", "status");
    const touch = () => { draft.dirty = true; editStatus.textContent = "结构图草稿尚未保存"; };
    function input(owner, name, caption, multiline = false) {
      const label = element("label", caption), field = element(multiline ? "textarea" : "input");
      field.value = owner[name]; field.setAttribute("aria-label", caption); if (multiline) field.rows = 4;
      field.oninput = () => { owner[name] = field.value; touch(); }; label.append(field); return label;
    }
    panel.append(input(draft.value, "title", "结构图标题"));
    draft.value.sections.forEach((section, sectionIndex) => {
      const group = element("section", "", "structure-edit-group"); group.append(input(section, "title", "主题名称 " + (sectionIndex + 1)));
      section.points.forEach((point, pointIndex) => {
        const item = element("article", "", "structure-edit-point");
        item.append(input(point, "title", "要点标题 " + (sectionIndex + 1) + "." + (pointIndex + 1)), input(point, "detail", "要点内容 " + (sectionIndex + 1) + "." + (pointIndex + 1), true));
        const kind = element("select"); kind.setAttribute("aria-label", "要点类型 " + (sectionIndex + 1) + "." + (pointIndex + 1));
        for (const [value, label] of [["knowledge", "知识"], ["decision", "结论"], ["action", "任务"], ["question", "问题"], ["context", "背景"]]) {
          const option = element("option", label); option.value = value; kind.append(option);
        }
        kind.value = point.kind; kind.onchange = () => { point.kind = kind.value; touch(); };
        const references = element("select"); references.multiple = true; references.setAttribute("aria-label", "引用原句 " + (sectionIndex + 1) + "." + (pointIndex + 1));
        for (const source of meeting.sentences.filter(row => !row.deleted)) {
          const option = element("option", "原句 " + source.source_id + "：" + (source.revised ?? source.text).slice(0, 55));
          option.value = source.source_id; option.selected = point.source_ids.includes(source.source_id); references.append(option);
        }
        references.onchange = () => {
          point.source_ids = [...references.selectedOptions].map(option => Number(option.value));
          for (const id of point.source_ids) draft.value.source_revisions[id] = meeting.sentences.find(row => row.source_id === id).revision || 0;
          touch();
        };
        const remove = element("button", "删除要点"); remove.onclick = () => { section.points.splice(pointIndex, 1); touch(); render(); };
        item.append(kind, element("label", "引用原句（可多选；个人补充可以不引用）"), references, remove); group.append(item);
      });
      const add = element("button", "添加要点"); add.onclick = () => { section.points.push({title: "新要点", detail: "", kind: "context", source_ids: []}); touch(); render(); };
      const remove = element("button", "删除主题"); remove.onclick = () => { draft.value.sections.splice(sectionIndex, 1); touch(); render(); };
      group.append(add, remove); panel.append(group);
    });
    const add = element("button", "添加主题"); add.onclick = () => { draft.value.sections.push({title: "新主题", points: []}); touch(); render(); };
    const save = element("button", "保存结构图", "primary"), reload = element("button", "重新读取结构图");
    save.onclick = async () => {
      save.disabled = true; const sent = JSON.stringify(draft.value); editStatus.textContent = "正在保存结构图…";
      try {
        const result = await request(route("/structure"), {...JSON.parse(sent), password: secret, expected_revision: draft.revision});
        draft.revision = result.revision; draft.dirty = JSON.stringify(draft.value) !== sent; current.structure = result;
        current.meta.structure_stale = false;
        editStatus.textContent = draft.dirty ? "提交内容已保存，继续输入的内容尚未保存。" : "结构图已保存";
        changed?.(current.id, result);
      } catch (error) { editStatus.textContent = error.message + " 当前草稿已保留。"; }
      finally { save.disabled = false; }
    };
    reload.onclick = async () => { if (draft.dirty && !confirm("放弃这份尚未保存的结构图草稿并重新读取吗？")) return; drafts.delete(key); await load(); };
    panel.append(add, save, reload, editStatus); body.append(panel);
  }
  return {current: () => meeting ? {id: meeting.id, password, name: meeting.meta.name} : null,
    open: async (id = null, secret = "", selectedTab = "original") => {
    password = secret; tab = selectedTab; selected = null; navigate("content"); await load(id);
  }};
}
