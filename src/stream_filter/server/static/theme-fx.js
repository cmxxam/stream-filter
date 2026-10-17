// 主题点击效果：在按下的位置生成墨滴涟漪与飞溅墨点并自动回收；外观与动画完全由当前主题的 CSS 定义
const MAX_LIFETIME_MS = 2500;
const SPLASH_COUNT = 3;

export function initThemeFx() {
  const root = document.getElementById("theme-fx-root");
  if (!root) return;
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  document.addEventListener("pointerdown", event => {
    if (event.button !== 0) return;
    const ripple = document.createElement("span");
    ripple.className = "theme-fx-ripple";
    ripple.style.left = event.clientX + "px";
    ripple.style.top = event.clientY + "px";
    for (let index = 0; index < SPLASH_COUNT; index++) {
      const splash = document.createElement("span");
      splash.className = "theme-fx-splash";
      const angle = Math.random() * Math.PI * 2;
      const distance = 14 + Math.random() * 18;
      splash.style.setProperty("--sx", Math.round(Math.cos(angle) * distance) + "px");
      splash.style.setProperty("--sy", Math.round(Math.sin(angle) * distance) + "px");
      splash.style.setProperty("--sd", Math.round(index * 60 + Math.random() * 60) + "ms");
      splash.style.setProperty("--ss", (0.5 + Math.random() * 0.5).toFixed(2));
      ripple.appendChild(splash);
    }
    root.appendChild(ripple);
    ripple.addEventListener("animationend", () => ripple.remove(), {once: true});
    setTimeout(() => ripple.remove(), MAX_LIFETIME_MS);
  }, true);
}
