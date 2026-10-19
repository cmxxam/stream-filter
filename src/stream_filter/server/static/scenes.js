export function createSceneControls({onError}) {
  const $ = id => document.getElementById(id);
  const select = $("reading-profile"), dialog = $("scene-dialog"), form = $("scene-form");
  let records = [], active = "meeting", snapshot = null, editing = null, busy = false;
  function selected() { return records.find(row => `custom:${row.scene_id}` === select.value); }
  function buttons() {
    $("scene-edit").disabled = busy || !selected();
    $("scene-delete").disabled = busy || !selected();
    $("scene-new").disabled = busy;
    $("scene-apply").disabled = busy || select.disabled;
  }
  function render(value = active) {
    select.querySelectorAll("optgroup[data-custom]").forEach(node => node.remove());
    const group = document.createElement("optgroup");
    group.dataset.custom = "true"; group.label = "自定义场景";
    const choices = [...records];
    if (snapshot && !choices.some(row => row.scene_id === snapshot.scene_id)) choices.push(snapshot);
    for (const row of choices) {
      const option = document.createElement("option");
      option.value = `custom:${row.scene_id}`;
      option.textContent = row.name + (records.some(item => item.scene_id === row.scene_id) ? "" : "（本场快照，库中已删除）");
      group.append(option);
    }
    if (choices.length) select.append(group);
    select.value = value;
    buttons();
  }
  async function request(path, method = "GET", body) {
    const response = await fetch(path, {method, cache: "no-store", ...(body === undefined ? {} :
      {headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)})});
    const result = await response.json();
    if (!response.ok) throw Error(typeof result.detail === "string" ? result.detail : "场景输入无效，请检查名称与用途长度。");
    return result;
  }
  async function refresh(value = null) {
    records = (await request("/api/scenes")).scenes;
    render(value ?? active);
  }
  function update(state) {
    if (!state.profile) return;
    active = state.profile === "custom" ? `custom:${state.custom_scene_id}` : state.profile;
    snapshot = state.scene_snapshot || null;
    render();
  }
  function openEditor(record = null) {
    editing = record;
    $("scene-dialog-title").textContent = record ? "编辑场景" : "新建场景";
    $("scene-name").value = record?.name || "";
    $("scene-description").value = record?.description || "";
    $("scene-mode").value = record?.mode || "meeting";
    $("scene-form-error").textContent = "";
    dialog.showModal(); $("scene-name").focus();
  }
  $("scene-new").onclick = () => openEditor();
  $("scene-edit").onclick = () => openEditor(selected());
  $("scene-cancel").onclick = () => dialog.close();
  select.addEventListener("change", buttons);
  $("scene-apply").onclick = async () => {
    if (busy) return;
    busy = true; buttons();
    try {
      const value = select.value;
      const body = value.startsWith("custom:") ? {profile: "custom", scene_id: value.slice(7)} : {profile: value};
      update(await request("/api/profile", "POST", body));
      $("scene-status").textContent = "场景已应用并保存，后续内容采用此场景；已有会议保留原快照。";
    } catch (error) { render(); onError(error.message); }
    finally { busy = false; buttons(); }
  };
  form.addEventListener("submit", async event => {
    event.preventDefault(); if (busy || !form.reportValidity()) return;
    busy = true; $("scene-save").disabled = true;
    try {
      const body = {name: $("scene-name").value, description: $("scene-description").value, mode: $("scene-mode").value};
      const result = await request(editing ? `/api/scenes/${encodeURIComponent(editing.scene_id)}` : "/api/scenes", editing ? "PATCH" : "POST", body);
      await refresh(`custom:${result.scene_id}`);
      dialog.close();
      $("scene-status").textContent = "场景已保存到记录。点击“应用场景”用于后续内容，当前及历史快照保持原值。";
    } catch (error) { $("scene-form-error").textContent = error.message; }
    finally { busy = false; $("scene-save").disabled = false; buttons(); }
  });
  $("scene-delete").onclick = async () => {
    const record = selected();
    if (!record || !confirm(`删除场景“${record.name}”？已有会议和本场快照仍会保留。`)) return;
    busy = true; buttons();
    try {
      await request(`/api/scenes/${encodeURIComponent(record.scene_id)}`, "DELETE", {});
      await refresh(); $("scene-status").textContent = "场景库记录已删除，已应用的快照及历史会议仍保留。";
    } catch (error) { onError(error.message); }
    finally { busy = false; buttons(); }
  };
  new MutationObserver(buttons).observe(select, {attributes: true, attributeFilter: ["disabled"]});
  refresh().catch(error => onError(error.message));
  return {update};
}
