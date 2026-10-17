export function renderVerbatim(box, sentences, {revised = false, onSelect} = {}) {
  box.replaceChildren();
  for (const sentence of sentences) {
    if (!revised && sentence.manual) continue;
    if (revised && sentence.deleted) continue;
    const decision = (revised && sentence.revision_decisions?.length ? sentence.revision_decisions : sentence.decisions)?.at(-1);
    const segment = document.createElement("span");
    segment.className = "verbatim-sentence";
    const text = document.createElement("span");
    text.className = "verbatim-text";
    text.textContent = revised ? sentence.revised ?? sentence.term_reading ?? sentence.text : sentence.text;
    segment.append(text);
    const density = document.createElement("button");
    density.className = "verbatim-density";
    density.textContent = decision ? `密度 ${Number(decision.density).toFixed(1)}` : "分析中";
    density.title = decision ? `${decision.topic}；${decision.reasons?.join("；") || ""}` : "等待逐句分析";
    density.setAttribute("aria-label", `查看第${sentence.source_id}句分析`);
    density.disabled = !onSelect;
    if (onSelect) density.addEventListener("click", () => onSelect(sentence, decision));
    segment.append(density);
    box.append(segment);
  }
}
