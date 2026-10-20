import assert from "node:assert/strict";
import test from "node:test";
import {createLiveAudio} from "../../src/stream_filter/server/static/live-audio.js";
import {textPrompt} from "../../src/stream_filter/server/static/text-prompt.js";

test("restoring and starting preserves the service policy until the user edits it", async () => {
  const originals = Object.fromEntries(["document", "fetch", "Option"].map(k => [k, globalThis[k]]));
  const elements = new Map();
  const element = id => {
    if (!elements.has(id)) elements.set(id, {
      value: "", options: [], dataset: {}, listeners: {},
      addEventListener(name, fn) { this.listeners[name] = fn; },
      replaceChildren() { this.options = []; },
      add(option) { this.options.push(option); },
      reportValidity() { return true; }
    });
    return elements.get(id);
  };
  const calls = [];
  const policy = {preset: "custom", max_wait_s: 30, rolling_summary_s: 120};
  try {
    globalThis.document = {getElementById: element, addEventListener() {}, querySelector: () => element("strip")};
    globalThis.Option = class { constructor(text, value) { this.text = text; this.value = value; } };
    globalThis.fetch = async (path, options = {}) => {
      calls.push({path, options});
      const body = path.endsWith("response-policy") ? {...policy, ...(options.body ? JSON.parse(options.body) : {})} :
        path.endsWith("sources") ? {supported: true, applications: [{name: "Mac app", pid: 123}]} :
        path.endsWith("context") ? {context_version: 1} : {state: "idle", seconds: 0, level: 0};
      return {ok: true, json: async () => body};
    };
    element("response-preset").value = "balanced";
    const live = createLiveAudio();
    await live.restore();
    assert.equal(element("response-preset").value, "custom");
    assert.equal(element("response-budget").value, 30);
    element("audio-source").value = "123";
    await element("start-listening").listeners.click();
    assert.equal(calls.filter(c => c.path.endsWith("response-policy") && c.options.method === "POST").length, 0);
    assert.deepEqual(JSON.parse(calls.find(c => c.path === "/api/audio/live" && c.options.method === "POST").options.body), {topic: "", name: "", pid: 123});
    element("response-budget").value = "20";
    element("response-budget").oninput();
    await element("start-listening").listeners.click();
    const writes = calls.filter(c => c.path.endsWith("response-policy") && c.options.method === "POST");
    assert.equal(writes.length, 1);
    assert.equal(JSON.parse(writes[0].options.body).max_wait_s, 20);
    await element("start-listening").listeners.click();
    assert.equal(calls.filter(c => c.path.endsWith("response-policy") && c.options.method === "POST").length, 1);
    await live.syncSettings({meeting_id: "paused-meeting", capabilities: {resume: true}});
    live.update({state: "stopping", seconds: 30, level: 0, capture_stopped: true, ready: false, lag_seconds: 8});
    assert.equal(element("start-listening").disabled, true);
    assert.equal(element("compact-resume").disabled, true);
    assert.match(element("live-detail").textContent, /8\.0/);
    live.update({state: "stopped", seconds: 30, level: 0, ready: false});
    assert.equal(element("start-listening").disabled, true);
    live.update({state: "stopped", seconds: 30, level: 0, ready: true, pause_requested: true});
    assert.equal(element("start-listening").disabled, false);
    assert.equal(element("compact-resume").disabled, false);
    assert.match(element("start-listening").textContent, /继续录制/);
  } finally {
    for (const [key, value] of Object.entries(originals)) {
      if (value === undefined) delete globalThis[key]; else globalThis[key] = value;
    }
  }
});

test("native prompt values and cancellation remain unchanged", async () => {
  const original = globalThis.window;
  try {
    globalThis.window = {prompt: (message, value) => { assert.equal(message, "Name"); return value; }};
    assert.equal(await textPrompt("Name", "Mac name"), "Mac name");
    globalThis.window.prompt = () => null;
    assert.equal(await textPrompt("Name"), null);
  } finally {
    if (original === undefined) delete globalThis.window; else globalThis.window = original;
  }
});
