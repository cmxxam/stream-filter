export function createOnlineServices() {
  const $ = id => document.getElementById(id);
  const form = $("online-services-form");
  const fields = ["asr_provider", "asr_hybrid_provider", "asr_hybrid_mode", "decision_provider", "fun_asr_model", "fun_asr_base_url", "region", "workspace_id", "groq_model", "groq_base_url", "timeout_s"];
  const keys = ["fun_asr_key", "groq_key"];
  function visibility() {
    const hybrid = form.elements.asr_provider.value === "hybrid";
    const provider = hybrid ? form.elements.asr_hybrid_provider.value : form.elements.asr_provider.value;
    $("asr-hybrid-fields").hidden = !hybrid;
    $("fun-asr-fields").hidden = provider !== "fun-asr";
    $("groq-fields").hidden = provider !== "groq";
    $("hybrid-fields").hidden = form.elements.decision_provider.value !== "hybrid";
  }
  function render(state) {
    for (const name of fields) if (state[name] !== undefined) form.elements[name].value = state[name];
    for (const name of keys) form.elements[name].value = "";
    const names = {"fun-asr": "实时语音识别", groq: "分段语音识别"};
    $("online-services-status").textContent = Object.entries(state.configured).filter(([name]) => names[name]).map(([name, ready]) => names[name] + (ready ? "：已保存密钥" : "：未配置")).join("；");
    visibility();
  }
  form.elements.asr_provider.onchange = visibility;
  form.elements.asr_hybrid_provider.onchange = visibility;
  form.elements.decision_provider.onchange = visibility;
  form.onsubmit = async event => {
    event.preventDefault();
    const values = Object.fromEntries([...fields, ...keys].map(name => [name, form.elements[name].value]));
    values.timeout_s = Number(values.timeout_s);
    $("save-online-services").disabled = true;
    try {
      const response = await fetch("/api/online-services", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(values)});
      const result = await response.json(); if (!response.ok) throw Error(typeof result.detail === "string" ? result.detail : "请检查服务设置中的参数");
      render(result); $("online-services-status").textContent += "。设置已保存，下一次录制使用所选服务。";
    } catch (error) { $("online-services-status").textContent = error.message; }
    finally { $("save-online-services").disabled = false; }
  };
  for (const button of form.querySelectorAll("[data-test-service]")) button.onclick = async () => {
    button.disabled = true; $("online-services-status").textContent = "正在检查已保存配置；未发送会议或声音…";
    try {
      const response = await fetch("/api/online-services/test", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({provider: button.dataset.testService})});
      const result = await response.json(); if (!response.ok) throw Error(result.detail);
      $("online-services-status").textContent = result.detail + ` 往返 ${result.elapsed_ms}ms。`;
    } catch (error) { $("online-services-status").textContent = error.message; }
    finally { button.disabled = false; }
  };
  fetch("/api/online-services").then(response => { if (!response.ok) throw Error("读取在线识别与分类设置失败"); return response.json(); }).then(render)
    .catch(error => { $("online-services-status").textContent = error.message; });
}
