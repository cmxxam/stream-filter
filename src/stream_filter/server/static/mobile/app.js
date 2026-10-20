import {createHistory} from "./history.js?v=mobile-history-3";
import {createControls} from "./controls.js?v=mobile-history-3";
import {CompanionState, decisionFor} from "./state.js?v=mobile-history-3";
import {describeLiveProgress} from "../live-progress.js?v=live-drain-1";

const $ = id => document.getElementById(id);
const state = new CompanionState();
let stream, loading = false, buffered = [], refreshAgain = false, leaving = false;
let following = true, selected = null, renderedMeeting = null;
const nodes = new Map();
const controls = createControls({state,refresh,requirePairing});
const archive = createHistory({state,controls,onLive:render,requirePairing});
let restoredView = false;
const states = {idle:"等待电脑开始录制",starting:"正在准备识别模型",listening:"正在录制",reconnecting:"电脑正在恢复声音连接",switching:"正在切换声音来源",stopping:"正在处理末尾发言",stopped:"录制已停止",error:"录制异常"};
function node(tag, text, className) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (className) element.className = className;
  return element;
}
function duration(seconds) {
  if (!Number.isFinite(seconds)) return "";
  return Math.floor(seconds / 60)+":"+String(Math.floor(seconds % 60)).padStart(2,"0");
}
function describe(decision) {
  if (!decision) return "等待分析";
  const parts = [decision.topic, Number.isFinite(decision.density) ? `信息价值 ${decision.density.toFixed(1)}/10` : "", decision.action_item ? "行动项" : ""];
  if (decision.review_required || decision.details?.review_required) parts.push("待核对");
  return parts.filter(Boolean).join(" · ");
}
function showError(message) { $("error").hidden = !message; $("error").textContent = message || ""; $("retry").hidden = !message; }
function followButton() { $("follow").textContent = following ? "停止跟随" : "返回最新"; $("follow").setAttribute("aria-pressed", String(following)); }
function renderStatus() {
  controls.render();
  archive.snapshot();
  const meeting = state.meeting;
  if (archive.isLive()) $("meeting-title").textContent = meeting?.name || (meeting?.readable === false ? "会议暂不可读" : "等待会议");
  if (!archive.isLive()) {
    archive.snapshot();
  } else if (meeting?.readable === false) {
    $("meeting-state").textContent = "请在电脑检查会议或文件夹的锁定与访问状态。";
  } else if (!meeting) {
    $("meeting-state").textContent = "等待电脑开始会议，手机将自动显示本场内容。";
  } else {
    const label = meeting.paused && state.capabilities?.restricted_settings ? "会议已暂停" : meeting.ended_at && !meeting.in_progress ? "最近结束的会议" : states[state.live.state] || "会议状态待更新";
    const timing = duration(meeting.in_progress ? state.live.seconds : state.live.duration_s);
    $("meeting-state").textContent = [label, describeLiveProgress(state.live), meeting.topic, timing ? `${meeting.in_progress ? "本段采集" : "已归档音频"} ${timing}` : ""].filter(Boolean).join(" · ");
  }
  const rows = state.sentences();
  const actions = rows.filter(row => decisionFor(row)?.action_item).length;
  const backlog = state.live.analysis_backlog;
  $("stats").textContent = `${rows.length} 句原文 · ${actions} 个行动项` + (backlog?.pending ? ` · 等待分析 ${backlog.pending}` : "") + (backlog?.processing ? " · 正在分析" : "");
  const saved = state.saved;
  $("saved").textContent = saved?.error ? "保存失败："+saved.error : saved?.at ? `已保存 ${saved.sentences ?? 0} 句 · ${saved.at.replace("T"," ")}${saved.ended ? " · 会议已归档" : ""}` : "等待保存信息";
  if (state.live.error || backlog?.error) showError(state.live.error || backlog.error);
}
function renderInspector() {
  const row = state.rows.get(selected);
  controls.inspect(row);
  $("inspector").hidden = !row;
  if (!row) return;
  const decision = decisionFor(row);
  $("selected-source").textContent = `原句 ${row.source_id} · ${duration(row.start)}${row.revision ? " · 已校订" : ""}`;
  $("selected-text").textContent = row.revised ?? row.text;
  const facts = $("selected-facts"); facts.replaceChildren();
  for (const [name, value] of [["所属话题",decision?.topic],["信息价值",Number.isFinite(decision?.density)?decision.density.toFixed(1)+" / 10":null],["行动项",decision ? decision.action_item ? "是" : "未标为行动项" : null]]) facts.append(node("dt",name),node("dd",value || "等待分析"));
  $("selected-reasons").textContent = decision?.reasons?.join("；") || "尚无本句当前版本的判断。";
  $("original-text").textContent = "原始识别："+row.text;
  const rows=state.sentences(), index=rows.findIndex(item=>item.source_id===selected);
  const before=rows[index-1], after=rows[index+1];
  $("previous-text").textContent = before ? "前一句："+(before.revised??before.text) : "已是本场第一句";
  $("next-text").textContent = after ? "后一句："+(after.revised??after.text) : "暂无后一句";
}
function renderMinutes() {
  const element=$("minutes"), minutes=state.minutes;
  element.replaceChildren();
  $("minutes-state").textContent = minutes ? minutes.state === "stale" || minutes.stale ? "原稿已变化，请核对" : "已有保存结果" : "";
  if (!minutes) { element.append(node("p","尚无已保存的小结。","empty")); return; }
  element.append(node("h3",minutes.title || "最近过程小结"));
  element.append(node("p",minutes.note || (minutes.origin === "local" ? "本地原文摘录 · 请核对来源" : "请结合原文核对"),"muted"));
  if (minutes.manual_text) element.append(node("p",minutes.manual_text));
  else for (const section of minutes.sections || []) {
    element.append(node("h3",section.title || "已记录内容"));
    for (const point of section.points || []) {
      const content = point.title === point.detail ? point.title : [point.title, point.detail].filter(Boolean).join("：");
      element.append(node("p",content + (point.status === "uncertain" ? " · 待核对" : "")));
    }
  }
}
function render() {
  const meetingId=state.meeting?.id || null;
  if (meetingId !== renderedMeeting) { nodes.clear(); selected=null; renderedMeeting=meetingId; following=true; $("transcript").replaceChildren(); }
  renderStatus();
  const rows=state.sentences(), latest=rows.at(-1), preview=state.preview;
  $("current-text").textContent = preview?.text || (latest ? latest.revised??latest.text : state.meeting?.readable === false ? "此记录受访问限制。" : "等待电脑开始录制。");
  $("preview-state").textContent = preview ? "识别中 · 正在更新" : latest ? "已确认原句" : "等待发言";
  $("current-decision").textContent = describe(preview?.label ? preview : latest ? decisionFor(latest) : null);
  const feed=$("transcript"), scrollBefore=feed.scrollTop;
  const fragment=document.createDocumentFragment(), filter=$("reading-filter").value;
  for (const row of rows) {
    const decision=decisionFor(row);
    if (decision && filter === "actions" && !decision.action_item) continue;
    if (decision && filter === "important" && decision.label !== "high_value" && !decision.action_item) continue;
    let button=nodes.get(row.source_id);
    if (!button) {
      button=node("button",undefined,"sentence"); button.type="button";
      button.append(node("span","","sentence-meta"),node("span","","sentence-text"));
      button.onclick=()=>{selected=row.source_id;following=false;render();};
      nodes.set(row.source_id,button);
    }
    button.setAttribute("aria-label",`查看原句 ${row.source_id}`);
    button.setAttribute("aria-pressed",String(selected===row.source_id));
    button.children[0].textContent=`${duration(row.start)} · 原句 ${row.source_id} · ${describe(decision)}`;
    button.children[1].textContent=row.revised??row.text;
    fragment.append(button);
  }
  if (!fragment.childNodes.length) fragment.append(node("p",rows.length?"当前筛选下暂无内容，可切回完整原文。":"等待本场原文。","empty"));
  feed.replaceChildren(fragment);
  feed.scrollTop=following ? feed.scrollHeight : scrollBefore;
  followButton(); renderInspector(); renderMinutes();
}
function requirePairing() {
  if (leaving) return;
  leaving=true; archive.clear(); controls.clear(); stream?.close(); buffered=[]; state.load({sentences:[]}); render();
  location.replace("/pair?target=mobile");
}
function consume(event) {
  archive.event(event);
  const action=state.apply(event);
  if (action==="snapshot") { render(); refresh(); }
  else if (action==="render") render();
  else if (action==="status") renderStatus();
}
async function refresh() {
  if (leaving) return;
  if (loading) { refreshAgain=true; return; }
  loading=true;
  try {
    const response=await fetch("/api/mobile/snapshot",{cache:"no-store"});
    if (response.status===401) { requirePairing(); return; }
    if (!response.ok) throw new Error("无法读取会议，请重试或检查电脑服务。");
    const snapshot=await response.json();
    if (leaving) return;
    state.load(snapshot); showError(""); render(); controls.refresh();
    const pending=buffered; buffered=[];
    for (const event of pending) if (state.apply(event)==="snapshot") refreshAgain=true;
    render();
    if (!restoredView) {restoredView=true;archive.restore();}
  } catch (error) { if (!leaving) showError(error.message); }
  finally {
    loading=false;
    if (refreshAgain && !leaving) { refreshAgain=false; refresh(); }
  }
}
function connect() {
  stream=new EventSource("/events");
  stream.onopen=()=>{ $("connection").textContent="已连接电脑"; refresh(); };
  stream.onerror=()=>{ if(!leaving) $("connection").textContent="连接中断，正在重连…"; };
  stream.onmessage=message=>{
    let event;
    try { event=JSON.parse(message.data); } catch { showError("收到的内容无法读取，请重新连接。"); return; }
    if (event.type==="pairing_required") { requirePairing(); return; }
    if (loading || !state.cursor) buffered.push(event); else consume(event);
  };
}
$("retry").onclick=()=>refresh();
$("follow").onclick=()=>{following=!following; if(following) selected=null; render();};
$("close-inspector").onclick=()=>{selected=null; render();};
$("reading-filter").onchange=()=>render();
$("font-size").oninput=()=>{document.documentElement.style.setProperty("--reading-size",$("font-size").value+"px");$("font-value").textContent=$("font-size").value;};
$("transcript").addEventListener("scroll",()=>{ const feed=$("transcript"); if(following && feed.scrollHeight-feed.clientHeight-feed.scrollTop>60) {following=false;followButton();} });
$("logout").onclick=async()=>{
  try {
    const response=await fetch("/api/pairing/logout",{method:"POST",headers:{"Content-Type":"application/json"},body:"{}"});
    if (response.ok || response.status===401) requirePairing(); else showError("退出配对失败，请重试。");
  } catch { showError("无法连接电脑，退出配对尚未确认。"); }
};
document.addEventListener("visibilitychange",()=>{if(!document.hidden) refresh();});
window.addEventListener("online",()=>refresh());
window.addEventListener("beforeunload", event => {if(!leaving && (controls.hasDrafts() || archive.hasDrafts())) {event.preventDefault();event.returnValue="";}});
connect();
