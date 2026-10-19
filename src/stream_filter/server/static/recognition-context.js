let contextDirty = false;
for (const id of typeof document === "undefined" ? [] : ["context-focus", "context-terms"]) {
  document.getElementById(id)?.addEventListener("input", () => { contextDirty = true; });
}
export function syncRecognitionContext(settings) {
  if (contextDirty) {
    document.getElementById("context-status").textContent = "电脑有未应用的编辑；服务设置已更新，请核对后应用。";
    return;
  }
  if (settings.focus !== undefined) document.getElementById("context-focus").value = settings.focus;
  if (settings.terminology !== undefined) document.getElementById("context-terms").value = settings.terminology;
}
export async function applyRecognitionContext() {
  const latest = await fetch("/api/mobile/settings", {cache:"no-store"});
  if (latest.ok) syncRecognitionContext(await latest.json());
  const response = await fetch("/api/context", {
    method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({focus: document.getElementById("context-focus").value,
      terminology: document.getElementById("context-terms").value})
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.detail);
  document.getElementById("context-status").textContent = "场景 " + result.context_version + " 已应用。" +
    (result.note || "本次背景与术语将供识别、分类和校对使用。");
  contextDirty = false;
  return result;
}
