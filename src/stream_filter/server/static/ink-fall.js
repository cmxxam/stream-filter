// 墨瀑：会议小窗的透明底流水层。滑杆调节清晰度（--ink-fall 0~1），视觉完全由主题 CSS 定义
const STORAGE_KEY = "stream-filter.ink-fall";

function apply(value) {
  document.documentElement.style.setProperty("--ink-fall", String(value));
}

export function initInkFall() {
  const saved = localStorage.getItem(STORAGE_KEY);
  const clarity = saved === null ? 0.5 : Math.min(1, Math.max(0, Number(saved)));
  apply(clarity);
  for (const slider of document.querySelectorAll("[data-ink-fall]")) {
    slider.value = String(Math.round(clarity * 100));
    slider.addEventListener("input", () => {
      const value = Number(slider.value) / 100;
      apply(value);
      localStorage.setItem(STORAGE_KEY, String(value));
    });
  }
}
