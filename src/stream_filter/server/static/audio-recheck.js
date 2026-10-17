export function createAudioRecheck(container, {request, select}) {
  const button = document.createElement("button"); button.textContent = "重新识别对应录音";
  const status = document.createElement("p"); status.setAttribute("role", "status");
  const results = document.createElement("div"); results.className = "audio-recheck-results";
  container.append(button, status, results);
  function render(report) {
    results.replaceChildren();
    status.textContent = `已复识别 ${report.start.toFixed(1)}–${report.end.toFixed(1)} 秒。${report.note}`;
    if (report.reused) status.textContent += "已复用相同声音与背景的识别结果。";
    const original = document.createElement("p"); original.textContent = "第一次ASR：" + report.original; results.append(original);
    if (report.candidate_review_state === "error") {
      const warning = document.createElement("p"); warning.className = "content-warning";
      warning.textContent = "本地候选已保存。在线核对失败：" + report.candidate_review_error; results.append(warning);
    }
    if (report.candidate_review) {
      const review = report.candidate_review;
      const advice = document.createElement("p");
      advice.textContent = (review.decision === "candidate" ? "语境建议优先核对：“" + review.text + "”。" : "候选仍需回听确认。") + review.reason + " " + review.note;
      results.append(advice);
    }
    for (const candidate of report.candidates) {
      const section = document.createElement("section");
      const title = document.createElement("h4"); title.textContent = candidate.name + ` · ${(candidate.elapsed_ms / 1000).toFixed(1)}秒`;
      const text = document.createElement("p"); text.textContent = candidate.text;
      section.append(title, text);
      if (candidate.recognition.needs_review) {
        const warning = document.createElement("p"); warning.textContent = candidate.recognition.reason; section.append(warning);
      } else {
        for (const sentence of candidate.sentences) {
          const use = document.createElement("button"); use.textContent = "选作本句校对：" + sentence;
          use.onclick = () => select(sentence, report);
          section.append(use);
        }
      }
      results.append(section);
    }
  }
  button.onclick = async () => {
    button.disabled = true; status.textContent = "正在本机复识别实际录音；已开启在线校对时，还会结合前后文比较候选…";
    try { render(await request()); }
    catch (error) {
      if (error.localResults?.length) render(error.localResults[0]);
      status.textContent = (error.localResults?.length ? "本地候选已保存；在线核对失败：" : "复识别失败：") + error.message;
    }
    finally { button.disabled = false; }
  };
  return {render, clear() { results.replaceChildren(); status.textContent = ""; }};
}
