// Shared by the service worker and the popup. Talks ONLY to the local bridge (`python cli.py serve`).
const BG_API = "http://127.0.0.1:47811";

// Each Chrome profile has its own isolated chrome.storage.local, so a stable per-profile id
// keeps saved tabs, open loops and nudges separated across Google accounts without extra permissions.
let _profileIdPromise = null;
function bgProfileId() {
  if (!_profileIdPromise) {
    _profileIdPromise = (async () => {
      try {
        const { organProfileId } = await chrome.storage.local.get("organProfileId");
        if (organProfileId) return organProfileId;
        const bytes = new Uint8Array(6);
        crypto.getRandomValues(bytes);
        const id = "ext:" + Array.from(bytes, b => b.toString(16).padStart(2, "0")).join("");
        await chrome.storage.local.set({ organProfileId: id });
        return id;
      } catch (_) {
        return "";
      }
    })();
  }
  return _profileIdPromise;
}

async function bgApi(path, body) {
  await loadLang();
  const profileId = await bgProfileId();
  const headers = { "X-BrowserGraph": "1", "Content-Type": "application/json" };
  if (profileId) headers["X-Organ-Profile"] = profileId;
  const init = {
    method: body === undefined ? "GET" : "POST",
    headers,
  };
  if (body !== undefined) init.body = JSON.stringify(body);
  const sep = path.includes("?") ? "&" : "?";
  const qs = `lang=${encodeURIComponent(BG_LANG)}` + (profileId ? `&profile=${encodeURIComponent(profileId)}` : "");
  let res;
  try {
    res = await fetch(BG_API + path + sep + qs, init);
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
async function bgSnapshot(close, includePinned, capture) {
  const tabs = await chrome.tabs.query({});
  const doCapture = !!capture && await captureAllowed();
  const payload = [];
  for (const t of tabs.filter(t => t.url && TRACKABLE.test(t.url))) {
    const e = { url: t.url, title: t.title || "", lastAccessed: t.lastAccessed || 0,
                pinned: !!t.pinned && !includePinned, audible: !!t.audible };
    if (doCapture && isAiThread(t.url)) {
      const snap = await captureTab(t);
      if (snap) e.snapshot = snap;
    }
    payload.push(e);
  }
  const res = await bgApi("/tabs", { tabs: payload, close: !!close, capture: doCapture });
  if (close) {
    const saved = new Set(res.saved || []);
    const stored = new Set(res.snapshots || []);
    // With capture on, an AI thread whose text was not stored stays open: closing it could lose the research.
    const heldOpen = t => doCapture && isAiThread(t.url) && !stored.has(t.url.split("#")[0]);
    const candidates = tabs.filter(t => t.url && (includePinned || !t.pinned) && !t.audible && saved.has(t.url.split("#")[0]));
    const toClose = candidates.filter(t => !heldOpen(t));
    const aiKept = candidates.length - toClose.length;
    const hub = await chrome.tabs.create({ url: chrome.runtime.getURL(`popup.html?full=1&closed=${toClose.length}&aikept=${aiKept}`), active: true });
    const closing = toClose.filter(t => t.id !== hub.id);
    const ids = closing.map(t => t.id);
    // Remember the batch so "Reopen the N I closed" can undo it (exact URLs, original order).
    await chrome.storage.local.set({ lastClosed: { at: Date.now(), urls: closing.map(t => t.url) } });
    if (ids.length) await chrome.tabs.remove(ids);
    res.closed = ids.length;
    res.kept = tabs.length - ids.length;
    res.ai_kept_open = aiKept;
  }
  return res;
}

// Reopen tabs WITHOUT keeping them loaded: tabs come back in one collapsed group and each is unloaded
// (chrome.tabs.discard) as soon as Chrome has committed its URL, so it reloads only when clicked.
// Discarding earlier would lose the URL, so we wait for the commit. At most LAZY_BATCH load at once.
const LAZY_BATCH = 4;

function unloadWhenCommitted(id) {
  return new Promise(resolve => {
    let finished = false;
    const finish = async ok => {
      if (finished) return;
      finished = true;
      chrome.tabs.onUpdated.removeListener(on);
      clearTimeout(timer);
      // discard() may hand back a tab with a NEW id: return the id that is valid afterwards.
      let out = { id, unloaded: false };
      if (ok) { try { const t = await chrome.tabs.discard(id); if (t) out = { id: t.id, unloaded: true }; } catch (_) {} }
      resolve(out);
    };
    const committed = t => t && t.url && !/^about:blank/.test(t.url);
    const on = (tabId, info, tab) => { if (tabId === id && committed(tab)) finish(true); };
    const timer = setTimeout(() => finish(false), 10000);   // never committed: leave it loaded
    chrome.tabs.onUpdated.addListener(on);
    chrome.tabs.get(id).then(t => { if (committed(t)) finish(true); }).catch(() => finish(false));
  });
}

async function bgOpenLazy(urls, groupTitle) {
  const ids = [];
  let unloaded = 0;
  for (let i = 0; i < urls.length; i += LAZY_BATCH) {
    const batch = [];
    for (const url of urls.slice(i, i + LAZY_BATCH)) {
      const t = await chrome.tabs.create({ url, active: false });
      batch.push(unloadWhenCommitted(t.id));
    }
    for (const r of await Promise.all(batch)) { ids.push(r.id); if (r.unloaded) unloaded++; }
  }
  if (ids.length && chrome.tabs.group) {
    try {
      const gid = await chrome.tabs.group({ tabIds: ids });
      await chrome.tabGroups.update(gid, { title: groupTitle, collapsed: true, color: "purple" });
    } catch (_) { /* tab groups unsupported */ }
  }
  return { reopened: ids.length, unloaded };
}

// Undo the last "Save & close all": the same tabs, back in the strip, but not loaded.
async function bgReopenLast() {
  const { lastClosed } = await chrome.storage.local.get("lastClosed");
  const urls = (lastClosed && lastClosed.urls) || [];
  const res = await bgOpenLazy(urls, `Organ · ${urls.length}`);
  await chrome.storage.local.remove("lastClosed");
  return res;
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
