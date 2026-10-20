export function connectionPresentation(info) {
  if (!info) return {title: "无法确认访问模式", detail: "请刷新连接状态；当前不生成配对二维码。", enabled: false};
  if (info.mode === "loopback") return {title: "仅本机访问 · 手机暂时无法连接", detail: "填写电脑地址不会开启局域网。请展开教程，先结束并保存会议，再按原启动方式开启。", enabled: false};
  if (info.mode === "unknown") return {title: "访问模式未确认", detail: "当前启动入口未报告监听模式，不能确认手机可访问。旧入口配对规则保留；请先核对平台说明和原启动方式。", enabled: Boolean(info.can_generate)};
  if (!info.candidates?.length) return {title: "局域网监听 · 未检测到可用电脑地址", detail: "请连接网络或开启电脑热点，然后刷新。", enabled: false};
  return {title: "局域网监听已开启", detail: "请选择与手机同网络的电脑地址。该状态不代表防火墙或手机侧已连通。", enabled: Boolean(info.can_generate)};
}

export function connectionGuide(markdown, info) {
  const chapter = markdown.split(/^## 连接手机副屏\s*$/m)[1]?.split(/^## /m)[0];
  if (!chapter) throw Error("未找到手机连接教程，请在使用教程中搜索“手机”。");
  const platform = info?.server_platform;
  return chapter.split(/(?=^### )/m).filter(part => {
    if (part.startsWith("### Windows")) return platform === "windows";
    if (part.startsWith("### Mac")) return platform === "macos";
    return true;
  }).join("").replace(/\b(?:8301|8787)\b/g, String(info?.port || 8301));
}

export function createPairingConnection({openHelp}) {
  const $ = id => document.getElementById(id);
  let info = null, busy = false, timer = null, guideText = null;
  function clearInvitation() {
    $("pairing-qr").replaceChildren(); $("pairing-link").hidden = true;
    $("pairing-link").removeAttribute("href"); clearTimeout(timer);
  }
  function eligible() {
    const value = $("pairing-address").value.trim().replace(/\/$/, "");
    return connectionPresentation(info).enabled && Boolean(value) &&
      (!info.guarded || info.candidates.some(item => item.url === value));
  }
  function buttons() {
    $("pairing-generate").disabled = busy || !eligible();
    $("pairing-refresh").disabled = busy;
    $("pairing-address").disabled = busy; $("pairing-mobile").disabled = busy; $("pairing-revoke").disabled = busy;
    for (const button of $("pairing-choices").children) button.disabled = busy;
  }
  async function loadGuide() {
    if (!$("pairing-help").open) return;
    try {
      if (guideText === null) {
        const response = await fetch("/api/help/guide", {cache: "no-store"});
        if (!response.ok) throw Error("连接教程暂时无法读取，请稍后重试。");
        guideText = await response.text();
      }
      const renderer = new window.marked.Renderer(); renderer.html = () => "";
      $("pairing-help-content").innerHTML = window.marked.parse(connectionGuide(guideText, info), {renderer});
      for (const link of $("pairing-help-content").querySelectorAll("a")) link.removeAttribute("href");
    } catch (error) { $("pairing-help-content").textContent = error.message; }
  }
  async function refresh({clear = true} = {}) {
    if (clear) clearInvitation();
    const previousChoice = info?.candidates.find(item => item.url === $("pairing-address").value.trim());
    try {
      const response = await fetch("/api/pairing/connection", {cache: "no-store"});
      if (!response.ok) throw Error("无法读取连接状态，请检查电脑服务并重试。");
      info = await response.json();
      const view = connectionPresentation(info);
      $("pairing-mode").textContent = view.title;
      $("pairing-mode-detail").textContent = view.detail;
      $("pairing-port").textContent = `当前服务端口：${info.port}`;
      $("pairing-platform-note").textContent = info.server_platform === "macos" ?
        info.mode === "lan" ? "Mac局域网连接已开启，手机连接同一网络后扫码配对。" :
        "Mac桌面包以 --lan 参数启动可开启手机配对；当前仅限本机访问。" :
        info.entry === "unreported" ? "请核对原启动入口，页面不能代替它修改监听。" :
        "开启方法见下方教程；本页面不会重启服务。";
      const options = $("pairing-addresses"), choices = $("pairing-choices"); options.replaceChildren(); choices.replaceChildren();
      for (const item of info.candidates) {
        const option = document.createElement("option"); option.value = item.url; option.label = item.interface; options.append(option);
        const button = document.createElement("button"); button.type = "button"; button.className = "pairing-address-choice";
        button.textContent = `${item.interface} · ${item.url}`;
        button.onclick = () => {clearInvitation(); $("pairing-address").value = item.url; buttons();}; choices.append(button);
      }
      const input = $("pairing-address"); input.placeholder = `http://电脑IP:${info.port}`;
      if (info.guarded && !info.candidates.some(item => item.url === input.value.trim())) {
        const sameInterface = previousChoice ? info.candidates.filter(item => item.interface === previousChoice.interface) : [];
        input.value = sameInterface.length === 1 ? sameInterface[0].url : "";
      }
      if (!input.value && info.candidates.length === 1) input.value = info.candidates[0].url;
      $("pairing-status").textContent = view.enabled ? "选择地址后生成邀请；手机需连接同一可互通网络。" : view.detail;
      buttons(); await loadGuide(); return true;
    } catch (error) {
      info = null; clearInvitation(); const view = connectionPresentation(null);
      $("pairing-mode").textContent = view.title; $("pairing-mode-detail").textContent = error.message;
      $("pairing-port").textContent = ""; $("pairing-platform-note").textContent = "";
      $("pairing-choices").replaceChildren(); $("pairing-addresses").replaceChildren();
      $("pairing-status").textContent = error.message; buttons(); return false;
    }
  }
  async function generateCurrentInvitation() {
    if (busy) return; busy = true; buttons(); clearInvitation();
    try {
      if (!await refresh({clear: false}) || !eligible()) return;
      const response = await fetch("/api/pairing/token", {method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({base_url: $("pairing-address").value.trim(), ...($("pairing-mobile").checked ? {target: "mobile"} : {})})});
      const result = await response.json(); if (!response.ok) throw Error(result.detail || "无法生成邀请，请刷新状态后重试。");
      $("pairing-qr").innerHTML = result.qr_svg;
      $("pairing-link").href = result.url; $("pairing-link").hidden = false;
      $("pairing-status").textContent = "邀请五分钟内有效且只能使用一次；请用同网络手机扫码，实际进入后才算连接成功。";
      timer = setTimeout(() => {clearInvitation(); $("pairing-status").textContent = "配对链接已过期，请重新生成。";}, result.expires_in * 1000);
    } catch (error) {clearInvitation(); $("pairing-status").textContent = error.message;}
    finally {busy = false; buttons();}
  }
  $("pairing-form").addEventListener("submit", event => {
    event.preventDefault(); return generateCurrentInvitation();
  });
  $("pairing-address").addEventListener("input", () => {clearInvitation(); buttons();});
  $("pairing-mobile").addEventListener("change", clearInvitation);
  $("pairing-refresh").onclick = generateCurrentInvitation;
  $("pairing-help").addEventListener("toggle", loadGuide);
  $("pairing-help-full").onclick = openHelp;
  $("pairing-revoke").onclick = async () => {
    try {
      const response = await fetch("/api/pairing/revoke", {method: "POST", headers: {"Content-Type": "application/json"}, body: "{}"});
      if (!response.ok) throw Error("撤销配对失败，请重试。");
      clearInvitation(); $("pairing-status").textContent = "全部手机配对已撤销。局域网监听未因此关闭。";
    } catch (error) {$("pairing-status").textContent = error.message;}
  };
  return {refresh};
}
