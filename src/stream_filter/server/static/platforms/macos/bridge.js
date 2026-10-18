function handler(name) {
  return globalThis.window?.webkit?.messageHandlers?.[name];
}

export function hasCapability(name) {
  return !!handler(name);
}

export function postMessage(name, payload) {
  const target = handler(name);
  if (!target) return false;
  target.postMessage(payload);
  return true;
}
