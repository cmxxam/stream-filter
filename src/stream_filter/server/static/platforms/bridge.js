import * as macos from "./macos/bridge.js";

// Ordinary browsers have no native capabilities; callers keep their web fallback.
export function hasNativeCapability(name) {
  return macos.hasCapability(name);
}

export function postNativeMessage(name, payload) {
  return macos.postMessage(name, payload);
}
