import assert from "node:assert/strict";
import test from "node:test";
import {hasNativeCapability, postNativeMessage} from "../../src/stream_filter/server/static/platforms/bridge.js";

test("ordinary browsers keep the web fallback", () => {
  delete globalThis.window;
  assert.equal(hasNativeCapability("exportNotes"), false);
  assert.equal(postNativeMessage("exportNotes", {markdown: "text"}), false);
  globalThis.window = {webkit: {messageHandlers: {}}};
  assert.equal(postNativeMessage("openAudio", {}), false);
});

test("native message names, payloads and receiver are preserved", () => {
  const messages = [];
  const handlers = {};
  globalThis.window = {webkit: {messageHandlers: handlers}};
  const commands = [
    ["openAudio", {}],
    ["exportNotes", {markdown: "# 会议", filename: "会议.md"}],
    ["openFolder", {path: "/test/Meetings"}],
    ["exportStructure", {svg: "<svg/>"}],
    ["meetingWindow", {compact: true, pinned: true, danmaku: false, clickThrough: false}],
    ["meetingWindow", {compact: true, size: {width: 500, height: 400}, corner: "se"}],
    ["meetingWindow", {compact: true, move: {phase: "update", x: 20, y: -10}}],
  ];
  for (const [name, payload] of commands) {
    const handler = {postMessage(value) {
      assert.equal(this, handler);
      messages.push([name, value]);
    }};
    handlers[name] = handler;
    assert.equal(hasNativeCapability(name), true);
    assert.equal(postNativeMessage(name, payload), true);
  }
  assert.deepEqual(messages, commands);
  delete globalThis.window;
});
