export async function applyRecognitionContext() {
  const response = await fetch("/api/context", {
    method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({focus: document.getElementById("context-focus").value,
      terminology: document.getElementById("context-terms").value})
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.detail);
  document.getElementById("context-status").textContent = "场景 " + result.context_version + " 已应用。" +
    (result.note || "本次背景与术语将供识别、分类和校对使用。");
  return result;
}
