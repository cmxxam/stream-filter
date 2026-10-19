import assert from "node:assert/strict";
import test from "node:test";
import {CompanionState, decisionFor} from "../../src/stream_filter/server/static/mobile/state.js";

const snapshot = (id="current") => ({session_id:"session",cursor:"stream:10",meeting:{id,readable:true},live:{run_id:"run",state:"listening"},sentences:[{source_id:2,text:"original",revision:0,decisions:[]} ]});
test("snapshot floor, meeting scope and replay do not duplicate or overwrite newer revisions", () => {
  const state=new CompanionState(); state.load(snapshot());
  state.apply({type:"transcript",event_id:"stream:9",meeting_id:"current",source_id:2,text:"stale"});
  assert.equal(state.rows.get(2).text,"original");
  state.apply({type:"transcript",event_id:"stream:11",meeting_id:"old",source_id:1,text:"old"});
  assert.equal(state.rows.size,1);
  state.apply({type:"transcript_revision",event_id:"stream:12",session_id:"session",source_id:2,revised:"corrected",revision:1});
  state.apply({type:"transcript_revision",event_id:"stream:13",session_id:"session",source_id:2,revised:"stale",revision:0});
  assert.equal(state.rows.get(2).revised,"corrected");
  state.apply({type:"decision",event_id:"stream:14",session_id:"session",seq:99,source_ids:[2],source_revisions:{2:0},label:"high_value"});
  assert.equal(decisionFor(state.rows.get(2)),undefined);
  state.apply({type:"decision",event_id:"stream:15",session_id:"session",seq:100,source_ids:[2],source_revisions:{2:1},label:"normal"});
  assert.equal(decisionFor(state.rows.get(2)).seq,100);
  state.apply({type:"decision",event_id:"stream:15",session_id:"session",seq:100,source_ids:[2],source_revisions:{2:1},label:"normal"});
  assert.equal(state.rows.get(2).decisions.length,2);
});
test("new capture preserves reading until snapshot; locked content stays empty", () => {
  const state=new CompanionState(); state.load(snapshot());
  assert.equal(state.apply({type:"live_audio",event_id:"stream:11",run_id:"new"}),"snapshot");
  assert.equal(state.rows.size,1); assert.equal(state.meeting.id,"current");
  state.load({...snapshot(),live:{run_id:"new",state:"listening"}});
  assert.equal(state.rows.size,1);
  state.load(snapshot("next")); assert.equal(state.meeting.id,"next");
  state.load({...snapshot(),meeting:{id:"current",readable:false},sentences:[]});
  state.apply({type:"transcript",event_id:"stream:11",meeting_id:"current",source_id:3,text:"secret"});
  assert.equal(state.rows.size,0);
  assert.equal(state.apply({type:"stream_gap"}),"snapshot");
  assert.equal(state.apply({type:"partial",event_id:"restart:1"}),"snapshot");
});
test("a late preview result cannot restore speech already confirmed in the snapshot", () => {
  const state=new CompanionState();
  const value=snapshot(); value.sentences[0].preview_id="confirmed"; state.load(value);
  state.apply({type:"preview_decision",event_id:"stream:11",meeting_id:"current",preview_id:"confirmed",text:"outdated"});
  assert.equal(state.preview,undefined);
});

test("ready-to-listen and completed analysis refresh action availability", () => {
  const state = new CompanionState();
  state.load({...snapshot(),live:{run_id:"run",state:"starting"}});
  assert.equal(state.apply({type:"live_audio",event_id:"stream:11",run_id:"run",state:"listening"}),"snapshot");
  state.load({...snapshot(),live:{run_id:"run",state:"stopped",analysis_backlog:{pending:1}}});
  assert.equal(state.apply({type:"analysis_backlog",event_id:"stream:12",pending:0,processing:false}),"snapshot");
});
