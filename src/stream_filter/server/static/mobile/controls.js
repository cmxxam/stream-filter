export function createControls({state, refresh, requirePairing}) {
  const $ = id => document.getElementById(id);
  let settings = null, busy = false, current = null, confirmation = null, reading = false, dirtyTarget = null;
  const dirty = new Set(), drafts = new Map();
  const message = (id, text) => { $(id).textContent = text; };
  const target = () => ({session_id: state.session, meeting_id: state.meeting?.id});
  const matches = value => value && value.session_id === state.session && value.meeting_id === state.meeting?.id;
  async function request(path, method, body) {
    const response = await fetch(path, {method, headers:{"Content-Type":"application/json"}, body:JSON.stringify(body), signal:AbortSignal.timeout(180000)});
    if (response.status === 401) { requirePairing(); throw Error("配对已失效"); }
    const result = await response.json();
    if (!response.ok) throw Error(typeof result.detail === "string" ? result.detail : "输入不符合要求，请核对；原输入已保留。");
    return result;
  }
  function fill() {
    if (!settings || !matches(settings)) return;
    const group = (name, fn) => { if (!dirty.has(name)) fn(); };
    group("strength", () => { $("meeting-strength").value = settings.strength; });
    group("context", () => { $("meeting-focus").value = settings.focus ?? ""; $("meeting-terms").value = settings.terminology ?? ""; });
    group("profile", () => { $("meeting-profile").value = settings.profile; });
    group("response", () => {
      const value = settings.response;
      if (!value) return;
      $("meeting-preset").value = value.preset; $("meeting-wait").value = value.max_wait_s;
      const select = $("meeting-rolling"), text = String(value.rolling_summary_s);
      if (![...select.options].some(item => item.value === text)) select.add(new Option(`当前：${text}秒`, text));
      select.value = text;
    });
  }
  function render() {
    const caps = state.capabilities || {}, valid = settings && matches(settings);
    for (const action of ["pause","resume","stop"]) $("meeting-"+action).disabled = busy || !caps[action];
    for (const name of ["strength","context","profile","response"]) {
      const allowed = ["profile","response"].includes(name) ? caps.restricted_settings : caps.settings;
      $("setting-"+name).querySelector("button").disabled = busy || !valid || !allowed || (dirty.size > 0 && !matches(dirtyTarget));
    }
    if (confirmation && !matches(confirmation)) { confirmation = null; $("stop-confirm").hidden = true; }
    $("save-correction").disabled = busy || !caps.revise || !current || !matches(current);
    if (!busy) message("control-status", caps.reason || (state.meeting?.paused ? "会议已暂停，可调整后继续。" : ""));
  }
  async function readSettings() {
    if (reading) return;
    reading = true;
    try {
      const response = await fetch("/api/mobile/settings", {cache:"no-store"});
      if (response.status === 401) { requirePairing(); return; }
      if (!response.ok) throw Error("无法读取电脑设置");
      const result = await response.json();
      settings = result;
      if (matches(result)) { state.capabilities = result.capabilities; fill(); }
      if (dirty.size) message("settings-status", "保留了未应用的输入；请核对电脑实际值后再应用。" + actual(result));
      render();
    } catch (error) { message("settings-status", error.message); }
    finally { reading = false; }
  }
  function actual(result) {
    return ` 当前电脑：强度 ${result.strength}，${result.profile === "learning" ? "课堂学习" : "会议讨论"}，最长等待 ${result.response?.max_wait_s ?? "—"}秒。`;
  }
  async function perform(action, value) {
    if (busy || !matches(value)) return;
    busy = true; render(); message("control-status", "正在处理，请等待实际状态确认…");
    try {
      const result = await request("/api/mobile/control", "POST", {...value, action});
      settings = result; fill();
      message("control-status", "请求已处理，正在读取保存与会议状态。");
    } catch (error) { message("control-status", error.message + " 操作结果请核对，恢复连接不会自动重发。"); }
    finally { busy = false; await refresh(); await readSettings(); }
  }
  for (const action of ["pause","resume"]) $("meeting-"+action).onclick = () => perform(action, {...target(),run_id:state.live.run_id});
  $("meeting-stop").onclick = () => {
    confirmation = {...target(),run_id:state.live.run_id};
    $("stop-confirm-name").textContent = `结束并保存“${state.meeting?.name}”？${drafts.size ? " 还有未保存校对，结束后请进入本场记录继续保存。" : ""}`;
    $("stop-confirm").hidden = false;
  };
  $("cancel-stop").onclick = () => { confirmation = null; $("stop-confirm").hidden = true; };
  $("confirm-stop").onclick = () => { const value = confirmation; confirmation = null; $("stop-confirm").hidden = true; perform("stop",value); };
  const values = {
    strength: () => ({strength:Number($("meeting-strength").value)}),
    context: () => ({focus:$("meeting-focus").value,terminology:$("meeting-terms").value}),
    profile: () => ({profile:$("meeting-profile").value}),
    response: () => ({preset:$("meeting-preset").value,max_wait_s:Number($("meeting-wait").value),rolling_summary_s:Number($("meeting-rolling").value)}),
  };
  for (const name of Object.keys(values)) {
    const form = $("setting-"+name);
    form.addEventListener("input", () => { if (!dirty.size) dirtyTarget = target(); dirty.add(name); });
    form.addEventListener("change", () => { if (!dirty.size) dirtyTarget = target(); dirty.add(name); });
    form.onsubmit = async event => {
      event.preventDefault(); if (busy || !settings || !matches(settings) || (dirty.size > 0 && !matches(dirtyTarget))) return;
      busy = true; render();
      try {
        settings = await request("/api/mobile/settings", "POST", {...target(),group:name,value:values[name]()});
        dirty.delete(name); fill(); message("settings-status", "已应用。"+actual(settings)+(name === "context" ? " 背景与术语供后续识别和判断使用，已有原稿保持。" : ""));
      } catch (error) { message("settings-status", error.message+" 输入已保留，请重新读取后核对。"); }
      finally { busy = false; await refresh(); render(); }
    };
  }
  $("reload-settings").onclick = () => { dirty.clear(); dirtyTarget = null; message("settings-status", "已丢弃设置草稿，重新读取电脑实际值。"); readSettings(); };
  $("meeting-settings").addEventListener("toggle", () => { if ($("meeting-settings").open) readSettings(); });
  function inspect(row) {
    const next = row ? {...target(),source_id:row.source_id,revision:row.revision || 0} : null;
    const key = next ? `${next.session_id}/${next.meeting_id}/${next.source_id}` : null;
    if (key !== current?.key) {
      current = next ? {...next,key} : null;
      if (current) {
        const draft = drafts.get(key);
        if (draft) { current.revision = draft.revision; $("correction-text").value = draft.text; }
        else $("correction-text").value = row.revised ?? row.text;
        message("correction-status", draft ? "未保存输入已保留，请核对当前版本。" : "");
      }
    }
    render();
  }
  $("correction-text").oninput = () => {
    if (current) drafts.set(current.key, {text:$("correction-text").value, revision:current.revision});
  };
  $("reload-correction").onclick = () => {
    if (!current || !matches(current)) return;
    const row = state.rows.get(current.source_id);
    if (!row) return;
    // Keep a typed draft; rebase its expected version only after explicit user action.
    if (!drafts.has(current.key)) $("correction-text").value = row.revised ?? row.text;
    current.revision = row.revision || 0;
    if (drafts.has(current.key)) drafts.set(current.key,{text:$("correction-text").value,revision:current.revision});
    message("correction-status", "已载入最新版本依据；输入保留，请对照上方原句核对后保存。");
  };
  $("sentence-edit").onsubmit = async event => {
    event.preventDefault(); if (busy || !current || !matches(current)) return;
    const editing = {...current}, text = $("correction-text").value;
    drafts.set(editing.key, {text, revision:editing.revision}); busy = true; render();
    try {
      const result = await request(`/api/mobile/transcript/${editing.source_id}`, "PUT", {...target(),text,expected_revision:editing.revision});
      drafts.delete(editing.key); if (current?.key === editing.key) current.revision = result.revision;
      message("correction-status", "已保存校对，判断更新中；原始识别保留。");
    } catch (error) { message("correction-status",error.message+" 草稿已保留，请载入最新版本后核对。"); }
    finally { busy = false; await refresh(); render(); }
  };
  return {render, inspect, refresh:readSettings,
    hasDrafts: () => drafts.size > 0 || dirty.size > 0,
    clear: () => {drafts.clear();dirty.clear();$("correction-text").value="";},
    draftFor: (meetingId, sourceId) => [...drafts.entries()].find(([key]) => key.endsWith(`/${meetingId}/${sourceId}`))?.[1],
    clearDraft: (meetingId, sourceId) => { for (const key of drafts.keys()) if (key.endsWith(`/${meetingId}/${sourceId}`)) drafts.delete(key); }
  };
}
