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
                pinned: !!t.pinned && !includePinned, wasPinned: !!t.pinned, audible: !!t.audible };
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
    // Pinned state and last use are kept, so "Reopen" can bring back what you were using (pinned stay pinned)
    // and leave the tabs you had not touched in days for a separate, optional click.
    await chrome.storage.local.set({ lastClosed: { at: Date.now(), urls: closing.map(t => t.url),
      items: closing.map(t => ({ url: t.url, pinned: !!t.pinned, last: t.lastAccessed || 0 })) } });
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

// "Recent" = pinned, or used in the 24 h before closing. The rest had sat untouched for days.
const RECENT_MS = 24 * 3600e3;

function splitLastClosed(lastClosed) {
  const at = (lastClosed && lastClosed.at) || 0;
  const items = (lastClosed && lastClosed.items)
    // saved before v0.3.1: no pinned / last-use info, so nothing can be called "recent"
    || ((lastClosed && lastClosed.urls) || []).map(url => ({ url, pinned: false, last: 1 }));
  const recent = items.filter(i => i.pinned || !i.last || at - i.last < RECENT_MS);
  const older = items.filter(i => !recent.includes(i));
  return { at, recent, older };
}

async function bgReopenLast(part) {
  const { lastClosed } = await chrome.storage.local.get("lastClosed");
  const { at, recent, older } = splitLastClosed(lastClosed);
  const take = part === "older" ? older : recent;
  const keep = part === "older" ? recent : older;
  // Pinned tabs come back pinned (pinned tabs cannot join a group), unloaded like the rest.
  let pinned = 0;
  for (const i of take.filter(i => i.pinned)) {
    const t = await chrome.tabs.create({ url: i.url, pinned: true, active: false });
    await unloadWhenCommitted(t.id);
    pinned++;
  }
  const loose = take.filter(i => !i.pinned).map(i => i.url);
  const res = await bgOpenLazy(loose, `Organ · ${part === "older" ? "older" : "recent"} · ${loose.length}`);
  res.reopened += pinned;
  res.pinned = pinned;
  if (keep.length) await chrome.storage.local.set({ lastClosed: { at, items: keep, urls: keep.map(i => i.url) } });
  else await chrome.storage.local.remove("lastClosed");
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


// ---- Commands from the agent (MCP -> bridge -> here) ----------------------------------------------------- //
// "open": open pages unloaded in a collapsed group, right away. "clear_history": never runs on its own; it waits
// in chrome.storage until the user presses Delete in the popup (which is also the click Chrome needs to grant
// the optional "history" permission).
async function bgPollCommands() {
  const { commands = [] } = await bgApi("/commands");
  let opened = 0, waiting = 0;
  for (const c of commands) {
    if (c.action === "open") {
      const urls = (c.urls || []).filter(u => /^https?:/i.test(u)).slice(0, 60);
      try {
        const r = await bgOpenLazy(urls, String(c.title || "Organ").slice(0, 40));
        opened += r.reopened;
        await bgApi("/commands/done", { id: c.id, status: "done", result: { opened: r.reopened } });
      } catch (e) {
        await bgApi("/commands/done", { id: c.id, status: "failed", result: { error: String(e.message || e) } }).catch(() => {});
      }
    } else if (c.action === "clear_history") {
      const { pendingClear = [] } = await chrome.storage.local.get("pendingClear");
      if (!pendingClear.some(p => p.id === c.id)) pendingClear.push({ id: c.id, at: Date.now(), urls: c.urls || [],
        domains: c.domains || [], close_tabs: c.close_tabs !== false });
      await chrome.storage.local.set({ pendingClear });
      waiting++;
      chrome.notifications.create("clear|" + c.id, { type: "basic", iconUrl: "icons/128.png", priority: 2,
        title: T.clearAskTitle, message: T.clearAsk((c.urls || []).length, c.domains || []) });
    }
  }
  return { opened, waiting };
}

const _hostOf = u => { try { return new URL(u).hostname.replace(/^www\./, ""); } catch (_) { return ""; } };
const _inSites = (u, sites) => { const h = _hostOf(u);
  return sites.some(d => d === "file:" ? /^file:/i.test(u) : (h === d || h.endsWith("." + d))); };

// Deleting thousands of addresses in one go freezes Chrome (each delete also updates its history UI and sync).
// So the job is saved, done in small batches with pauses, and resumed on the next alarm if the worker stops.
const CLEAR_CHUNK = 40, CLEAR_PAUSE_MS = 200, CLEAR_SLICE_MS = 20000;

async function bgRunClear(id, confirmed) {
  const { pendingClear = [] } = await chrome.storage.local.get("pendingClear");
  const job = pendingClear.find(p => p.id === id);
  await chrome.storage.local.set({ pendingClear: pendingClear.filter(p => p.id !== id) });
  if (!job) return { error: "gone" };
  if (!confirmed) {
    await bgApi("/commands/done", { id, status: "cancelled" }).catch(() => {});
    return { cancelled: true };
  }
  if (!chrome.history || !(await chrome.permissions.contains({ permissions: ["history"] }))) {
    await bgApi("/commands/done", { id, status: "failed", result: { error: "history permission not granted" } }).catch(() => {});
    return { error: "history permission not granted" };
  }
  const exact = new Set(job.urls.map(u => u.split("#")[0]));
  let closed = 0;
  if (job.close_tabs) {
    await bgSnapshot(false).catch(() => {});                 // keep them saved in Organ before closing
    const tabs = await chrome.tabs.query({});
    const ids = tabs.filter(t => t.url && (exact.has(t.url.split("#")[0]) || _inSites(t.url, job.domains))).map(t => t.id);
    if (ids.length) await chrome.tabs.remove(ids);
    closed = ids.length;
  }
  const queue = new Set(exact);
  for (const d of job.domains) {
    const hits = await chrome.history.search({ text: d === "file:" ? "file://" : d, startTime: 0, maxResults: 100000 });
    for (const h of hits) if (_inSites(h.url, [d])) queue.add(h.url);
  }
  for (const u of exact) {
    const hits = await chrome.history.search({ text: _hostOf(u), startTime: 0, maxResults: 2000 });
    for (const h of hits) if (h.url.split("#")[0] === u) queue.add(h.url);
  }
  const { clearJob } = await chrome.storage.local.get("clearJob");
  const next = clearJob
    ? { ...clearJob, ids: [...clearJob.ids, id], queue: [...new Set([...clearJob.queue, ...queue])], closed: clearJob.closed + closed }
    : { ids: [id], queue: [...queue], done: 0, closed };
  next.total = next.done + next.queue.length;
  await chrome.storage.local.set({ clearJob: next });
  bgContinueClear();                                          // runs in the background; the popup shows progress
  return { started: true, total: next.total, closed_tabs: closed };
}

let _clearing = false;
async function bgContinueClear() {
  if (_clearing) return;
  _clearing = true;
  try {
    const t0 = Date.now();
    let { clearJob } = await chrome.storage.local.get("clearJob");
    while (clearJob && clearJob.queue.length && Date.now() - t0 < CLEAR_SLICE_MS) {
      const batch = clearJob.queue.splice(0, CLEAR_CHUNK);
      for (const u of batch) { try { await chrome.history.deleteUrl({ url: u }); } catch (_) {} }
      clearJob.done += batch.length;
      await chrome.storage.local.set({ clearJob });
      await new Promise(r => setTimeout(r, CLEAR_PAUSE_MS));  // let Chrome breathe between batches
    }
    if (clearJob && !clearJob.queue.length) {
      await chrome.storage.local.remove("clearJob");
      for (const id of clearJob.ids) {
        await bgApi("/commands/done", { id, status: "done", result: { deleted_urls: clearJob.done, closed_tabs: clearJob.closed } }).catch(() => {});
      }
      chrome.notifications.create("cleared|" + Date.now(), { type: "basic", iconUrl: "icons/128.png",
        title: "Organ", message: T.clearDone(clearJob.done, clearJob.closed) });
    }
  } finally {
    _clearing = false;
  }
}
