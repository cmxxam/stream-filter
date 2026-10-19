// 强教学模式渲染器：黑色遮罩挖亮目标，白色线条圈划，幻灯片式步骤引导
import { STEPS } from "./tutorial-steps.js?v=unified-input-5";

const DONE_KEY = "stream-filter.tutorial.done";
const EDGE = 16;
const HOLE_PAD = 7;
const GAP = 18;

export function tutorialDone() {
  return localStorage.getItem(DONE_KEY) === "1";
}

export function createTutorialOverlay() {
  const layer = document.createElement("div");
  layer.className = "tour-layer";
  layer.hidden = true;
  const hole = document.createElement("div");
  hole.className = "tour-hole";
  const leader = document.createElement("div");
  leader.className = "tour-leader";
  const card = document.createElement("section");
  card.className = "tour-card";
  card.setAttribute("role", "dialog");
  card.setAttribute("aria-label", "功能引导");
  const count = document.createElement("span");
  count.className = "tour-card-step";
  const title = document.createElement("h2");
  title.className = "tour-card-title";
  const body = document.createElement("p");
  body.className = "tour-card-body";
  const dots = document.createElement("div");
  dots.className = "tour-dots";
  for (let index = 0; index < STEPS.length; index++) {
    const dot = document.createElement("i");
    dots.appendChild(dot);
  }
  const actions = document.createElement("div");
  actions.className = "tour-card-actions";
  const previous = document.createElement("button");
  previous.type = "button";
  previous.textContent = "上一步";
  const next = document.createElement("button");
  next.type = "button";
  const skip = document.createElement("button");
  skip.type = "button";
  skip.className = "tour-quiet";
  actions.append(previous, next, skip);
  card.append(count, title, body, dots, actions);
  layer.append(hole, leader, card);
  (document.getElementById("tutorial-root") || document.body).appendChild(layer);

  let index = 0;
  let previousFocus = null;
  let raf = null;

  function placeCard(rect, placement) {
    const width = card.offsetWidth;
    const height = card.offsetHeight;
    const limitX = innerWidth - EDGE - width;
    const limitY = innerHeight - EDGE - height;
    const centerX = Math.min(limitX, Math.max(EDGE, rect.left + rect.width / 2 - width / 2));
    const centerY = Math.min(limitY, Math.max(EDGE, rect.top + rect.height / 2 - height / 2));
    const candidates = {
      bottom: {x: centerX, y: rect.bottom + GAP},
      top: {x: centerX, y: rect.top - GAP - height},
      right: {x: rect.right + GAP, y: centerY},
      left: {x: rect.left - GAP - width, y: centerY},
    };
    const order = [placement, "bottom", "top", "right", "left"];
    for (const side of order) {
      const spot = candidates[side];
      if (!spot) continue;
      if (spot.x >= EDGE && spot.x <= limitX && spot.y >= EDGE && spot.y <= limitY) return {...spot, side};
    }
    return {x: Math.max(EDGE, (innerWidth - width) / 2), y: Math.max(EDGE, (innerHeight - height) / 2), side: "center"};
  }

  function drawLeader(rect, spot) {
    if (spot.side === "center") { leader.hidden = true; return; }
    leader.hidden = false;
    if (spot.side === "bottom" || spot.side === "top") {
      const from = spot.side === "bottom" ? rect.bottom : spot.y + card.offsetHeight;
      const to = spot.side === "bottom" ? spot.y : rect.top;
      leader.style.left = rect.left + rect.width / 2 - 1 + "px";
      leader.style.top = Math.min(from, to) + "px";
      leader.style.width = "2px";
      leader.style.height = Math.abs(to - from) + "px";
    } else {
      const from = spot.side === "right" ? rect.right : spot.x + card.offsetWidth;
      const to = spot.side === "right" ? spot.x : rect.left;
      leader.style.left = Math.min(from, to) + "px";
      leader.style.top = rect.top + rect.height / 2 + "px";
      leader.style.width = Math.abs(to - from) + "px";
      leader.style.height = "2px";
    }
  }

  function showStep() {
    const step = STEPS[index];
    document.dispatchEvent(new CustomEvent("workspace-tour-step", {detail: step.reveal || {}}));
    const target = document.querySelector(step.selector);
    if (raf !== null) cancelAnimationFrame(raf);
    if (!target || !target.getClientRects().length) {
      hole.hidden = true;
      leader.hidden = true;
      card.classList.add("tour-center");
      card.style.left = Math.max(EDGE, (innerWidth - card.offsetWidth) / 2) + "px";
      card.style.top = Math.max(EDGE, (innerHeight - card.offsetHeight) / 2) + "px";
    } else {
      card.classList.remove("tour-center");
      target.scrollIntoView({block: "center", behavior: "auto"});
      raf = requestAnimationFrame(() => {
        const rect = target.getBoundingClientRect();
        const padded = {
          left: rect.left - HOLE_PAD, top: rect.top - HOLE_PAD,
          width: rect.width + HOLE_PAD * 2, height: rect.height + HOLE_PAD * 2,
        };
        hole.hidden = false;
        hole.style.left = padded.left + "px";
        hole.style.top = padded.top + "px";
        hole.style.width = padded.width + "px";
        hole.style.height = padded.height + "px";
        const spot = placeCard(rect, step.placement);
        card.style.left = spot.x + "px";
        card.style.top = spot.y + "px";
        drawLeader(rect, spot);
      });
    }
    card.classList.remove("tour-card-in");
    void card.offsetWidth;
    card.classList.add("tour-card-in");
    count.textContent = `步骤 ${index + 1} / ${STEPS.length}`;
    title.textContent = step.title;
    body.textContent = typeof step.body === "function" ? step.body() : step.body;
    previous.disabled = index === 0;
    next.textContent = index === STEPS.length - 1 ? "完成" : "下一步";
    [...dots.children].forEach((dot, dotIndex) => dot.classList.toggle("on", dotIndex === index));
    next.focus();
  }

  function prepare() {
    const guidance = document.getElementById("meeting-guidance");
    if (guidance) guidance.open = true;
    navigateLive();
  }

  function navigateLive() {
    const liveButton = document.querySelector('.workspace-nav [data-page="live"]');
    if (liveButton && document.body.dataset.page !== "live") liveButton.click();
  }

  function open() {
    if (!layer.hidden) return;
    previousFocus = document.activeElement;
    prepare();
    index = 0;
    layer.hidden = false;
    showStep();
  }

  function close() {
    if (raf !== null) cancelAnimationFrame(raf);
    layer.hidden = true;
    document.dispatchEvent(new CustomEvent("workspace-tour-close"));
    localStorage.setItem(DONE_KEY, "1");
    previousFocus?.focus?.();
  }

  previous.addEventListener("click", () => { index = Math.max(0, index - 1); showStep(); });
  next.addEventListener("click", () => {
    if (index === STEPS.length - 1) { close(); return; }
    index += 1;
    showStep();
  });
  skip.textContent = "跳过教程";
  skip.addEventListener("click", close);
  layer.addEventListener("keydown", event => {
    if (event.key === "Escape") { close(); return; }
    if (event.key !== "Tab") return;
    const focusable = [...card.querySelectorAll("button")];
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
  });
  window.addEventListener("resize", () => { if (!layer.hidden) showStep(); });
  return {open};
}
