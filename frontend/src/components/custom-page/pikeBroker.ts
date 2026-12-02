/**
 * Module-level broker registry for cross-frame communication.
 *
 * When multiple CustomPageFrame instances share the same `brokerKey` (e.g. all
 * sections on a single dashboard), publishing an event from one iframe fans it
 * out to every other iframe in that group. The parent acts as the trusted relay;
 * iframes cannot reach each other directly because of the null-origin sandbox.
 *
 * Map<brokerKey, Set<contentWindow>>
 *
 * Lives outside CustomPageFrame.tsx because it is module state shared BETWEEN
 * frames rather than anything belonging to one component — and so the portal
 * can import `pikeEmit` without that file exporting a non-component.
 */
const _brokerRegistry = new Map<string, Set<Window>>()

/** The wire format a frame's injected SDK listens for (`Pike.subscribe`). */
function _post(win: Window, event: string, payload: unknown) {
  try {
    win.postMessage({ __pike_event: true, event, payload }, '*')
  } catch { /* peer already gone */ }
}

export function brokerRegister(key: string, win: Window) {
  if (!_brokerRegistry.has(key)) _brokerRegistry.set(key, new Set())
  _brokerRegistry.get(key)!.add(win)
}

export function brokerUnregister(key: string, win: Window) {
  _brokerRegistry.get(key)?.delete(win)
}

/** Relay an event from one frame to its peers. */
export function brokerFanout(key: string, source: Window, event: string, payload: unknown) {
  const peers = _brokerRegistry.get(key)
  if (!peers) return
  for (const win of peers) {
    if (win === source) continue // don't echo back to the sender
    _post(win, event, payload)
  }
}

/**
 * Publish an event into every frame in a broker group FROM the parent.
 *
 * `brokerFanout` relays between iframes and so always has a sender to skip;
 * this is the host's own voice — the published portal uses it to tell its
 * shell page which page is active. Frames receive it through the same
 * `Pike.subscribe(event, handler)` they use for cross-section messages, so
 * nothing in the injected SDK has to know the difference.
 */
export function pikeEmit(brokerKey: string, event: string, payload: unknown) {
  const peers = _brokerRegistry.get(brokerKey)
  if (!peers) return
  for (const win of peers) _post(win, event, payload)
}
