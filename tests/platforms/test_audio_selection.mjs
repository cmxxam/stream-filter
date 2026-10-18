import assert from "node:assert/strict";
import test from "node:test";
import {selectedAudioRequest} from "../../src/stream_filter/server/static/live-audio.js";

test("Mac selections retain original requests", () => {
  assert.deepEqual(selectedAudioRequest("123"), {pid: 123});
  assert.deepEqual(selectedAudioRequest("microphone"), {source: "microphone"});
});
test("Windows default and explicit outputs use separate device fields", () => {
  assert.deepEqual(selectedAudioRequest("system:default"), {source: "system"});
  assert.deepEqual(selectedAudioRequest("system:0"), {source: "system", device_index: 0});
  assert.deepEqual(selectedAudioRequest("system:17"), {source: "system", device_index: 17});
});
