import {element as el, renderMinutes} from "./minutes.js?v=mobile-history-3";
import {decisionFor} from "./state.js?v=mobile-history-3";

export function filteredTopics(topics, {name="",date="",topic=""}={}) {
  return topics.filter(item => !topic || item.name === topic).map(item => ({...item,meetings:item.meetings.filter(meeting => (!name || meeting.name.toLowerCase().includes(name.toLowerCase())) && (!date || (meeting.started_at || "").startsWith(date)))}));
}
export function createHistory({state, controls, onLive, requirePairing}) {
  const $=id=>document.getElementById(id), root=$("review-root");
  let tab="live", viewed=null, data=null, topics=[], loading=false, again=false, selected=null, busy=false, serial=0;
  let audio=null, safeRun=null, referenceReturn=null;
  const drafts=new Map(), positions=new Map(), savedNotices=new Set();
  const route=(id,suffix)=>`/api/mobile/history/${encodeURIComponent(id)}${suffix}`;
  const key=(id,source)=>`${id}/${source}`;
  function stopAudio() { if(audio) { audio.pause(); audio.removeAttribute("src"); audio.load(); audio=null; } }
  function setHash() { history.replaceState(null,"",viewed && tab!=="live" ? `#${tab === "minutes" ? "minutes" : "record"}=${encodeURIComponent(viewed)}` : location.pathname); }
  async function request(url, method="GET", body) {
    const response=await fetch(url,{method,cache:"no-store",...(body===undefined?{}:{headers:{"Content-Type":"application/json"},body:JSON.stringify(body)})});
    if(response.status===401) { clear();requirePairing();throw Error("配对已失效"); }
    return response;
  }
  async function json(url,method="GET",body) {
    const response=await request(url,method,body), value=await response.json();
    if(!response.ok) { const error=Error(typeof value.detail==="string"?value.detail:"输入不符合要求");error.status=response.status;throw error; }
    return value;
  }
  function clear() { tab="live";$("meeting-title").textContent="连接已结束"; stopAudio(); serial++; viewed=null;data=null;drafts.clear();topics=[];root.replaceChildren();$("history-list").replaceChildren(); }
  function note(text) { let node=$("history-message");if(!node) {node=el("p","","source-note");node.id="history-message";root.append(node);}node.textContent=text; }
  function layout() {
    $("live-root").hidden=tab!=="live";
    $("history-root").hidden=tab!=="history" || Boolean(viewed);
    root.hidden=tab==="live" || !viewed;
    $("return-current").hidden=tab==="live";
    for(const name of ["live","minutes","history"]) $("tab-"+name).setAttribute("aria-pressed",String(tab===name));
    $("viewed-label").textContent=tab==="live"?"当前会议 · 操作同步电脑":viewed?"正在查看指定会议 · 浏览不会切换电脑录制目标":"历史会议列表";
    if(tab!=="live") {$("meeting-title").textContent=data?.meta.name || "会议记录";$("meeting-state").textContent=data ? (data.in_progress?"这场会议仍在进行":"已保存的会议记录") : "选择记录或输入密码查看。";}
  }
  function live() {
    if(viewed) positions.set(viewed,window.scrollY);
    stopAudio();tab="live";viewed=null;data=null;root.replaceChildren();setHash();layout();onLive();
    request("/api/mobile/history/forget","POST",{}).catch(()=>{});
  }
  async function list() {
    try {
      topics=(await json("/api/mobile/history")).topics;
      const select=$("history-topic"), previous=select.value;select.replaceChildren(new Option("全部文件夹",""));
      for(const topic of topics) select.add(new Option(topic.name,topic.name));select.value=previous;
      renderList();
    } catch(error) {$("history-list").replaceChildren(el("p",error.message));}
  }
  function passwordForm(parent, label, submit) {
    const form=el("form",undefined,"history-password"), input=el("input"), button=el("button","验证密码并查看"), message=el("p","","source-note");
    input.type="password";input.autocomplete="off";input.required=true;input.setAttribute("aria-label",label);
    form.append(el("label",label),input,button,message);parent.append(form);
    form.onsubmit=async event=>{event.preventDefault();button.disabled=true;try{await submit(input.value);input.value="";}catch(error){message.textContent=error.message;}finally{button.disabled=false;}};
  }
  function renderList() {
    const box=$("history-list");box.replaceChildren();
    const shown=filteredTopics(topics,{name:$("history-search").value,date:$("history-date").value,topic:$("history-topic").value});
    for(const topic of shown) {
      const group=el("div");group.append(el("h3",topic.name+(topic.locked?" · 已锁定":"")));
      if(topic.locked && !topic.meetings.length) passwordForm(group,`文件夹“${topic.name}”密码`,async password=>{await json(`/api/mobile/history/topics/${encodeURIComponent(topic.name)}/access`,"POST",{password});await list();});
      for(const meeting of topic.meetings) {
        const button=el("button",undefined,"history-item");button.append(el("span",meeting.name),el("span",`${(meeting.started_at||"").replace("T"," ")} · ${meeting.sentence_count}句${meeting.locked?" · 已锁定":""}`,"history-meta"));
        button.onclick=()=>open(meeting.id,"history");group.append(button);
      }
      box.append(group);
    }
    if(!shown.some(topic=>topic.meetings.length||topic.locked)) box.append(el("p","暂无符合筛选的会议。","empty"));
  }
  async function open(id, nextTab="history", source=null) {
    if(viewed) positions.set(viewed,window.scrollY);
    stopAudio();tab=nextTab;viewed=id;data=null;selected=source;referenceReturn=null;serial++;setHash();layout();
    root.replaceChildren(el("p","正在读取所选会议……","source-note"));
    if(tab==="history") list();
    await load();
  }
  async function load(password="") {
    if(!viewed || tab==="live") return;
    if(loading) {again=true;return;}
    const id=viewed, token=serial;loading=true;
    try {
      const value=await json(route(id,"/read"),"POST",{password});
      if(token!==serial || id!==viewed) {again=true;return;}
      data=value;
      for(const row of data.sentences) {
        const inherited=controls.draftFor(id,row.source_id);
        if(inherited && !drafts.has(key(id,row.source_id))) drafts.set(key(id,row.source_id),{...inherited});
      }
      if(selected===null) selected=data.sentences.find(row=>drafts.has(key(id,row.source_id)))?.source_id ?? null;
      render();
    } catch(error) {
      if(token!==serial) return;
      stopAudio();data=null;root.replaceChildren(el("p",error.message));
      if(error.status===403) passwordForm(root,"会议密码",secret=>loadPassword(secret));
    } finally {loading=false;if(again) {again=false;load();}}
  }
  async function loadPassword(secret) {
    // Called after the previous read completed; errors remain in the password form.
    const id=viewed, token=serial;
    const value=await json(route(id,"/read"),"POST",{password:secret});
    if(id!==viewed || token!==serial) return;
    data=value;render();
  }
  function locate(sourceId) {
    referenceReturn=window.scrollY;selected=sourceId;render();
    document.getElementById(`history-source-${sourceId}`)?.scrollIntoView({block:"start"});
  }
  function renderAudio(parent) {
    const box=el("details");box.append(el("summary","整段录音回听"));
    if(!data.audio.length) {box.append(el("p","没有可播放的归档录音。"));parent.append(box);return;}
    const select=el("select"), player=el("audio"), warning=el("p","","source-note"), confirm=el("button","我已确认回听不会被再次录入");
    select.setAttribute("aria-label","录音分段");data.audio.forEach((item,i)=>select.add(new Option(`第${i+1}段 · ${item.name}`,item.url)));
    player.controls=true;player.preload="none";player.src=select.value;audio=player;
    confirm.hidden=true;confirm.type="button";
    player.addEventListener("play",()=>{
      if(state.meeting?.in_progress && safeRun!==state.live.run_id) {player.pause();warning.textContent="电脑仍在采集，请先暂停/结束，或确认声音路径不会把回听录入。";confirm.hidden=false;}
    });
    confirm.onclick=()=>{safeRun=state.live.run_id;confirm.hidden=true;player.play().catch(error=>{warning.textContent=error.message;});};
    select.onchange=()=>{player.pause();player.src=select.value;warning.textContent="已切换录音段，需手动播放。";};
    box.append(select,player,warning,confirm);parent.append(box);
  }
  async function download() {
    const id=viewed;
    try {
      const response=await request(route(id,"/export"),"POST",{});
      if(!response.ok) {const error=await response.json();throw Error(error.detail || "导出失败");}
      const blob=await response.blob(), url=URL.createObjectURL(blob), link=el("a");
      link.href=url;link.download=(data?.id===id?data.meta.name:id).replace(/[\\/:*?"<>|]/g,"_")+".md";link.hidden=true;document.body.append(link);link.click();link.remove();
      setTimeout(()=>URL.revokeObjectURL(url),60000);note("已交给浏览器下载，请在下载列表核对文件及内容。导出的是已保存版本。");
    } catch(error) {note(error.message);}
  }
  function editor(parent,row) {
    const id=data.id, draftKey=key(id,row.source_id), draft=drafts.get(draftKey), form=el("form"), input=el("textarea"), save=el("button","保存历史校对"), reload=el("button","载入最新版本依据"), status=el("p","","source-note");
    let revision=draft?.revision ?? row.revision;
    input.value=draft?.text ?? row.revised ?? row.text;input.maxLength=4000;input.required=true;input.setAttribute("aria-label",`校对原句 ${row.source_id}`);
    save.disabled=busy || !data.editable;reload.type="button";
    status.textContent=data.editable ? savedNotices.has(draftKey)?"已保存校对，原始识别保留；请核对判断和总结状态。":draft?"未保存草稿已保留；请核对后保存。":"保留原始识别，保存后重新分析。" : "会议仍在进行或尚未归档，请返回实时校对。";
    input.oninput=()=>{savedNotices.delete(draftKey);drafts.set(draftKey,{text:input.value,revision});};
    reload.onclick=async()=>{try{
      const latest=await json(route(id,"/read"),"POST",{}), current=latest.sentences.find(item=>item.source_id===row.source_id);
      if(!current) throw Error("原句已不在此会议");revision=current.revision;drafts.set(draftKey,{text:input.value,revision});
      status.textContent=`最新原句：${current.revised ?? current.text}。输入已保留，请核对后保存。`;
    }catch(error){status.textContent=error.message;}};
    form.onsubmit=async event=>{event.preventDefault();if(busy)return;busy=true;save.disabled=true;let success=false;drafts.set(draftKey,{text:input.value,revision});
      try {
        await json(route(id,`/transcript/${row.source_id}`),"PUT",{text:input.value,expected_revision:revision});
        drafts.delete(draftKey);controls.clearDraft(id,row.source_id);savedNotices.add(draftKey);success=true;
      }catch(error){status.textContent=error.message+" 草稿已保留，请载入最新版本依据后核对。";}
      finally{busy=false;if(success && id===viewed)await load();else save.disabled=!data?.editable;}
    };
    form.append(el("label",`校对原句 ${row.source_id}`),input,save,reload,status);parent.append(form);
  }
  function render() {
    if(!data) return;
    const oldScroll=window.scrollY;stopAudio();root.replaceChildren();layout();
    root.append(el("h2",data.meta.name),el("p",`${data.sentences.length}句 · ${data.in_progress?"正在进行":"已保存"} · ${data.meta.started_at || ""}`,"source-note"));
    const toolbar=el("div",undefined,"review-toolbar"), exportButton=el("button","导出本会议 Markdown"), refreshButton=el("button","重新读取本场记录");
    exportButton.onclick=download;refreshButton.onclick=()=>load();const back=el("button","返回历史列表");back.onclick=()=>$("tab-history").click();toolbar.append(back,exportButton,refreshButton);root.append(toolbar);
    if(referenceReturn!==null) {const back=el("button","返回引用处");back.onclick=()=>window.scrollTo({top:referenceReturn});root.append(back);}
    renderAudio(root);
    const minutes=el("div");renderMinutes(minutes,data,locate);root.append(minutes,el("h2","原文与校对"));
    for(const row of data.sentences) {
      const box=el("article",undefined,"review-source"+(selected===row.source_id?" selected":""));box.id=`history-source-${row.source_id}`;
      const decision=decisionFor(row);
      box.append(el("h3",`原句 ${row.source_id}${row.revision?` · 已校订 v${row.revision}`:""}`),el("p",row.revised ?? row.text),el("p",decision ? `${decision.topic || ""} · 信息价值 ${decision.density ?? "—"} · ${decision.action_item?"行动项（模型判断）":"未标为行动项"}${decision.review_required?" · 待核对":""}` : "当前修订尚无适用判断，请核对。","source-note"));
      const context=el("details");context.append(el("summary","原始识别与上下文"),el("p",`原始识别：${row.text}`));
      const index=data.sentences.indexOf(row);for(const other of [data.sentences[index-1],data.sentences[index+1]].filter(Boolean)) context.append(el("p",`原句${other.source_id}：${other.revised ?? other.text}`,"source-note"));box.append(context);
      const button=el("button",`编辑历史原句 ${row.source_id}`);button.onclick=()=>{selected=row.source_id;render();document.getElementById(`history-source-${row.source_id}`)?.scrollIntoView({block:"start"});};box.append(button);
      if(selected===row.source_id) editor(box,row);root.append(box);
    }
    window.scrollTo({top:positions.get(viewed) ?? oldScroll});
  }
  function event(value) {
    if(tab==="live" || !viewed) return;
    const id=value.meeting_id || value.id;
    const related=id===viewed || (!id && state.meeting?.id===viewed && ["transcript_revision","decision"].includes(value.type));
    if(!related || !["meeting_saved","meeting_summary","meeting_rolling_summary","meeting_content","transcript_revision","decision","summary_invalidated"].includes(value.type)) return;
    if([...drafts.keys()].some(item=>item.startsWith(viewed+"/"))) note("记录有更新；未保存输入已保留，保存前可载入最新版本核对。");
    else if(!busy) load();
  }
  function snapshot() {
    $("review-saved").hidden=!state.saved?.ended;
    if(tab==="live") return;
    layout();
  }
  $("tab-live").onclick=live;$("return-current").onclick=live;
  $("tab-history").onclick=()=>{if(viewed)positions.set(viewed,window.scrollY);stopAudio();tab="history";viewed=null;data=null;serial++;setHash();layout();list();};
  $("tab-minutes").onclick=()=>{const id=viewed || state.meeting?.id;if(id)open(id,"minutes");else{tab="minutes";layout();root.hidden=false;root.replaceChildren(el("p","尚无会议内容。"));}};
  $("review-saved").onclick=()=>state.meeting?.id && open(state.meeting.id,"history");
  for(const id of ["history-search","history-date","history-topic"]) $(id).addEventListener("input",renderList);
  $("history-filter").onsubmit=event=>event.preventDefault();$("refresh-history").onclick=list;
  const restore=()=>{const match=/^#(record|minutes)=(.+)$/.exec(location.hash);if(match){try{open(decodeURIComponent(match[2]),match[1]==="minutes"?"minutes":"history");}catch{live();}}};
  document.addEventListener("visibilitychange",()=>{if(!document.hidden && tab!=="live") load();});
  window.addEventListener("online",()=>{if(tab!=="live")load();});
  return {isLive:()=>tab==="live",snapshot,event,clear,restore,hasDrafts:()=>drafts.size>0};
}
