export function createTutorialMedia() {
  const image = document.getElementById("tutorial-preview");
  const button = document.getElementById("tutorial-play");
  function pause() {
    image.src = "/static/tutorial/prepare.png";
    button.textContent = "播放演示"; button.setAttribute("aria-pressed", "false");
  }
  button.onclick = () => {
    if (button.getAttribute("aria-pressed") === "true") { pause(); return; }
    image.src = "/static/tutorial/tutorial-guide.gif";
    button.textContent = "暂停演示"; button.setAttribute("aria-pressed", "true");
  };
  document.getElementById("tutorial-media").addEventListener("toggle", event => {
    if (!event.target.open) pause();
  });
  document.addEventListener("workspace-navigate", event => { if (event.detail !== "help") pause(); });
}
