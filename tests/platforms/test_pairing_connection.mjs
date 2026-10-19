import assert from "node:assert/strict";
import test from "node:test";
import {readFileSync} from "node:fs";
import {connectionPresentation, connectionGuide} from "../../src/stream_filter/server/static/pairing-connection.js";

test("connection availability distinguishes explicit loopback, LAN and unreported entries", () => {
  assert.equal(connectionPresentation({mode:"loopback", can_generate:true}).enabled, false);
  assert.equal(connectionPresentation({mode:"lan", candidates:[], can_generate:false}).enabled, false);
  const lan = connectionPresentation({mode:"lan", candidates:[{url:"http://192.168.1.2:8427"}], can_generate:true});
  assert.equal(lan.enabled,true); assert.match(lan.detail,/不代表/);
  assert.match(connectionPresentation({mode:"unknown",can_generate:true}).title,/未确认/);
  assert.equal(connectionPresentation(null).enabled,false);
});

test("the in-app guide uses the shared chapter, server platform and actual port", () => {
  const guide = readFileSync(new URL("../../docs/user-guide.md", import.meta.url), "utf8");
  const windows = connectionGuide(guide,{server_platform:"windows",port:8427});
  assert.match(windows,/--lan --port 8427/); assert.match(windows,/暂停中的会议也要先结束/);
  assert.match(windows,/原来的端口、模型目录和数据目录/); assert.doesNotMatch(windows,/### Mac/);
  const mac = connectionGuide(guide,{server_platform:"macos",port:9421});
  assert.match(mac,/默认启动仅允许本机访问/); assert.match(mac,/--lan --port 9421/); assert.doesNotMatch(mac,/scripts\/windows/);
  assert.match(mac,/网关/); assert.match(mac,/同一个可互通网络/);
});
