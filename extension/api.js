// Shared by the service worker and the popup. Talks ONLY to the local bridge (`python cli.py serve`).
const BG_API = "http://127.0.0.1:47811";

async function bgApi(path, body) {
  const init = {
    method: body === undefined ? "GET" : "POST",
    headers: { "X-BrowserGraph": "1", "Content-Type": "application/json" },
  };
  if (body !== undefined) init.body = JSON.stringify(body);
  let res;
  try {
    res = await fetch(BG_API + path + (path.includes("?") ? "&" : "?") + "lang=" + BG_LANG, init);
  } catch (e) {
    throw new Error(T.noBridge);
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}

const TRACKABLE = /^(https?|file):/i;

// Send every open tab to the graph. With close=true: mark them parked, then close the ones the
// server confirmed it saved (never pinned tabs, never tabs playing audio), leaving one tab open
// with the list of pending things.
async function bgSnapshot(close) {
  const tabs = await chrome.tabs.query({});
  const payload = tabs
    .filter(t => t.url && TRACKABLE.test(t.url))
    .map(t => ({ url: t.url, title: t.title || "", lastAccessed: t.lastAccessed || 0,
                 pinned: !!t.pinned, audible: !!t.audible }));
  const res = await bgApi("/tabs", { tabs: payload, close: !!close });
  if (close) {
    const saved = new Set(res.saved || []);
    const toClose = tabs.filter(t => t.url && !t.pinned && !t.audible && saved.has(t.url.split("#")[0]));
    const hub = await chrome.tabs.create({ url: chrome.runtime.getURL(`popup.html?full=1&closed=${toClose.length}`), active: true });
    const closing = toClose.filter(t => t.id !== hub.id);
    const ids = closing.map(t => t.id);
    // Remember the batch so "Reopen the N I closed" can undo it (exact URLs, original order).
    await chrome.storage.local.set({ lastClosed: { at: Date.now(), urls: closing.map(t => t.url) } });
    if (ids.length) await chrome.tabs.remove(ids);
    res.closed = ids.length;
    res.kept = tabs.length - ids.length;
  }
  return res;
}

// Undo the last "Save & close all": reopen the exact tabs, in the background, original order.
async function bgReopenLast() {
  const { lastClosed } = await chrome.storage.local.get("lastClosed");
  const urls = (lastClosed && lastClosed.urls) || [];
  for (const url of urls) await chrome.tabs.create({ url, active: false });
  await chrome.storage.local.remove("lastClosed");
  return { reopened: urls.length };
}

// Free memory without closing anything: Chrome unloads background tabs and reloads them on click.
async function bgDiscard() {
  const tabs = await chrome.tabs.query({ active: false, audible: false, discarded: false });
  let n = 0;
  for (const t of tabs) {
    if (t.pinned || !t.url || !TRACKABLE.test(t.url)) continue;
    try { if (await chrome.tabs.discard(t.id)) n++; } catch (_) { /* tab gone or not discardable */ }
  }
  return { discarded: n };
}
