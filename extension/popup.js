const $ = id => document.getElementById(id);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
if (new URLSearchParams(location.search).get("full")) document.body.classList.add("full");

const ORDER = ["course", "shopping", "application", "work", "reading", "video", "research", "other"];

function applyTranslations() {
  document.documentElement.lang = BG_LANG;
  document.title = T.pageTitle;
  document.querySelectorAll("[data-t]").forEach(el => { el.textContent = T[el.dataset.t]; });
  document.querySelectorAll("[data-tip]").forEach(el => { el.title = T[el.dataset.tip]; });
  document.querySelectorAll(".lang-switch button[data-lang]").forEach(b => {
    const on = b.dataset.lang === BG_LANG;
    b.classList.toggle("active", on);
    b.setAttribute("aria-pressed", String(on));
  });
}

function say(text, isErr = false) {
  const m = $("msg");
  m.hidden = !text;
  m.textContent = text || "";
  m.classList.toggle("err", isErr);
}

function ask(cmd, extra = {}) {
  return new Promise(resolve => chrome.runtime.sendMessage({ cmd, ...extra }, resolve));
}

let lastCount = { closable: 0, pinned: 0 };
async function countTabs() {
  const tabs = await chrome.tabs.query({});
  const closable = tabs.filter(t => t.url && TRACKABLE.test(t.url) && !t.pinned && !t.audible);
  // Say why the rest stay open, so "21 open · 1 closable" isn't a mystery.
  const internal = tabs.filter(t => !t.pinned && !(t.url && TRACKABLE.test(t.url))).length;
  const pinned = tabs.filter(t => t.pinned).length;
  const audible = tabs.filter(t => !t.pinned && t.audible && t.url && TRACKABLE.test(t.url)).length;
  const why = [pinned && T.whyPinned(pinned), internal && T.whyInternal(internal), audible && T.whyAudible(audible)].filter(Boolean);
  $("tab-count").textContent = T.tabCount(tabs.length, closable.length, why);
  lastCount = { closable: closable.length, pinned };
  return closable.length;
}

function ctxLine(c) {
  const bits = [];
  if (c.searched_for) bits.push(T.searched(esc(c.searched_for[0])));
  else if (c.came_from) bits.push(T.cameFrom(esc(c.came_from)));
  if (c.downloads) bits.push(`⬇ ${esc(c.downloads.slice(0, 2).join(", "))}`);
  const note = c.agent_memory && c.agent_memory.notes && c.agent_memory.notes[0];
  if (note) bits.push(`🧠 ${esc(note)}`);
  return bits.length ? `<div class="ctx">${bits.join(" · ")}</div>` : "";
}

function loopCard(l) {
  const state = l.status === "parked" ? T.parked : T.open;
  const snooze = l.snoozed_until ? " · " + T.snoozedUntil(esc(l.snoozed_until.slice(0, 16).replace("T", " "))) : "";
  return `<div class="loop${l.due ? " due" : ""}" data-id="${esc(l.id)}">
    <a href="${esc(l.url)}" target="_blank" title="${esc(l.url)}">${esc(l.title)}</a>
    <div class="meta">${esc(l.domain)} · ${state} · ${T.idle(esc(l.idle))}${snooze}</div>
    ${ctxLine(l.context || {})}
    <div class="row"><button data-act="done">${T.done}</button><button data-act="snooze">${T.tomorrow}</button></div>
  </div>`;
}

let loopsRes = null, threadsRes = null, bridgeErr = null;

async function loadLoops() {
  try {
    loopsRes = await bgApi("/loops");
    bridgeErr = null;
  } catch (e) {
    bridgeErr = e;
  }
  renderLoops();
}

function renderLoops() {
  if (bridgeErr) {
    $("status").textContent = T.offline;
    $("status").className = "status off";
    $("loops").innerHTML = `<p class="muted">${esc(T.noBridge || bridgeErr.message)}</p>`;
    $("btn-save").disabled = $("btn-park").disabled = true;
    return;
  }
  if (!loopsRes) return;
  $("status").textContent = T.connected;
  $("status").className = "status ok";
  const res = loopsRes;
  const loops = res.loops || [], rems = res.reminders || [];
  $("loop-count").textContent = loops.length + rems.length;
  let html = rems.map(r => `<div class="loop rem" data-id="${esc(r.id)}">
      <a href="${esc(r.about.location || "#")}" target="_blank">⏰ ${esc(r.text)}</a>
      <div class="meta">${r.overdue ? T.overdue : T.dueAt(esc((r.due_at || "").slice(0, 16).replace("T", " ")))} · ${esc(r.about.title || "")}</div>
      <div class="row"><button data-act="done">${T.done}</button><button data-act="snooze">${T.tomorrow}</button></div>
    </div>`).join("");
  for (const kind of ORDER) {
    const group = loops.filter(l => (l.kind || "other") === kind);
    if (!group.length) continue;
    html += `<div class="group">${T.groups[kind]} (${group.length})</div>` + group.map(loopCard).join("");
  }
  $("loops").innerHTML = html || `<p class="muted">${T.empty}</p>`;
  $("archived").hidden = !res.archived;
  $("archived").textContent = res.archived ? T.archived(res.archived) : "";
  $("loops").querySelectorAll("button[data-act]").forEach(b => b.addEventListener("click", async () => {
    const id = b.closest("[data-id]").dataset.id;
    b.disabled = true;
    try {
      await bgApi("/resolve", { id, action: b.dataset.act, days: 1 });
      refresh();
    } catch (e) { say(e.message, true); }
  }));
}

// Threads: pending items the graph links by a short path (same search, same session, same project).
async function loadThreads() {
  try { threadsRes = await bgApi("/threads"); } catch (_) { return; }
  renderThreads();
}

function renderThreads() {
  if (!threadsRes) return;
  const res = threadsRes;
  const threads = res.threads || [];
  $("threads-sec").hidden = !threads.length;
  if (!threads.length) return;
  $("thread-count").textContent = threads.length;
  $("threads-sum").textContent = res.summary || "";
  $("threads").innerHTML = threads.map((t, i) => {
    // Show the longest chain: it tells the story of how these tabs are related.
    const best = t.links.reduce((a, l) => (l.through.length > (a ? a.through.length : -1) ? l : a), null);
    const why = best && best.through.length
      ? `<div class="ctx">${T.linkedBy} ${esc(best.from)} → ${best.through.map(esc).join(" → ")} → ${esc(best.to)}</div>` : "";
    return `<div class="loop thread" data-i="${i}">
      <div class="tname">🧵 ${esc(t.name)}</div>
      <ul>${t.items.map(x => `<li><a href="${esc(x.url)}" target="_blank" title="${esc(x.url)}">${esc(x.title)}</a></li>`).join("")}</ul>
      ${why}
      <div class="row"><button data-tact="open">${T.openThread(t.items.length)}</button>
        <button data-tact="done">${T.doneThread}</button></div>
    </div>`;
  }).join("");
  $("threads").querySelectorAll("button[data-tact]").forEach(b => b.addEventListener("click", async () => {
    const t = threads[Number(b.closest("[data-i]").dataset.i)];
    b.disabled = true;
    if (b.dataset.tact === "open") {
      const r = await ask("openLazy", { urls: t.items.map(x => x.url), title: "🧵 " + t.name });
      say(r && r.ok ? T.reopened(r.result.reopened) : (r ? r.error : T.error), !(r && r.ok));
    } else {
      try {
        for (const x of t.items) await bgApi("/resolve", { id: x.id, action: "done", days: 1 });
        refresh();
      } catch (e) { say(e.message, true); }
    }
  }));
}

function refresh() { loadLoops(); loadThreads(); }

$("btn-save").addEventListener("click", async () => {
  say(T.saving);
  const r = await ask("save");
  if (!r || !r.ok) return say(r ? r.error : T.error, true);
  say(T.saved(r.result.saved_count) + ((r.result.snapshots || []).length ? T.snapped(r.result.snapshots.length) : ""));
  refresh();
});

$("btn-park").addEventListener("click", async () => {
  const n = await countTabs();
  const p = lastCount.pinned;
  if (!n && !p) {
    const r = await ask("save");
    say(T.nothingToClose(0, r && r.ok ? r.result.saved_count : 0));
    refresh();
    return;
  }
  $("pin-chk").checked = !n;    // all pinned: the only way to close anything is to include them
  $("pin-opt").hidden = !p;
  $("pin-lbl").textContent = T.alsoPinned(p);
  $("confirm-text").innerHTML = T.confirm(n + ($("pin-chk").checked ? p : 0));
  $("confirm").hidden = false;
});
$("pin-chk").addEventListener("change", () => {
  $("confirm-text").innerHTML = T.confirm(lastCount.closable + ($("pin-chk").checked ? lastCount.pinned : 0));
});
$("btn-dash").addEventListener("click", async () => {
  const pid = await bgProfileId();     // this Chrome profile only: other accounts stay out of its dashboard
  chrome.tabs.create({ url: `http://127.0.0.1:47811/?lang=${BG_LANG}` + (pid ? `&profile=${encodeURIComponent(pid)}` : "") });
});
$("btn-park-no").addEventListener("click", () => { $("confirm").hidden = true; });
$("btn-park-yes").addEventListener("click", async () => {
  $("confirm").hidden = true;
  say(T.closing);
  const r = await ask("park", { includePinned: $("pin-chk").checked && !$("pin-opt").hidden });        // the worker opens this page full-size and closes the rest
  if (r && !r.ok) say(r.error, true);
});

const closedN = new URLSearchParams(location.search).get("closed");
const aiKept = Number(new URLSearchParams(location.search).get("aikept")) || 0;
function showClosedBanner() {
  if (closedN) say(T.closedMsg(Number(closedN) || 0) + (aiKept ? T.aiKept(aiKept) : ""));
}

document.querySelectorAll(".lang-switch button[data-lang]").forEach(b => {
  b.addEventListener("click", async () => {
    if (b.dataset.lang === BG_LANG) return;
    await setLang(b.dataset.lang);
    applyTranslations();
    renderLoops(); renderThreads(); renderAdopt(); showClear();   // instant: cached data, new words
    showClosedBanner();
    countTabs();
    showReopen();
  });
});

// Opt-in: the checkbox is the user gesture Chrome needs to show its permission prompt.
async function showCapture() {
  $("capture-chk").checked = await captureAllowed();
}
$("capture-chk").addEventListener("change", async e => {
  const on = e.target.checked;
  try {
    const ok = on ? await chrome.permissions.request({ origins: AI_ORIGINS }) : (await chrome.permissions.remove({ origins: AI_ORIGINS }), false);
    await chrome.storage.local.set({ captureAI: !!ok });
  } catch (err) { say(String(err.message || err), true); }
  showCapture();
});
showCapture();

// A reinstalled extension has no local list: ask the graph for the last "Save & close all" (once per batch).
async function importLastClosed() {
  const { lastClosed, seenBatchAt = 0 } = await chrome.storage.local.get(["lastClosed", "seenBatchAt"]);
  if (lastClosed) return;
  try {
    const b = await bgApi("/last-closed");
    if (b && b.items && b.items.length && b.at > seenBatchAt && Date.now() - b.at < 7 * 86400e3) {
      await chrome.storage.local.set({ lastClosed: { at: b.at, items: b.items, urls: b.items.map(i => i.url) }, seenBatchAt: b.at });
    }
  } catch (_) { /* bridge off */ }
}

// Tabs saved by this extension before it was removed and loaded again (a new id): offer to take them back,
// one profile at a time (the biggest first), in plain words.
let adoptOffers = [];
async function showAdopt() {
  const { adoptDismissed = [] } = await chrome.storage.local.get("adoptDismissed");
  try { adoptOffers = ((await bgApi("/adoptable")).profiles || []).filter(o => !adoptDismissed.includes(o.from)); }
  catch (_) { adoptOffers = []; }
  renderAdopt();
}

function renderAdopt() {
  const sec = $("adopt-sec");
  const o = adoptOffers[0];
  sec.hidden = !o;
  if (!o) return;
  sec.innerHTML = `<div class="card"><b>${esc(T.adoptTitle)}</b><p>${esc(T.adoptText(o.tabs, o.label))}</p>
    <div class="btns"><button class="small link" data-no>${esc(T.adoptHide)}</button>
    <button class="small go" data-yes>${esc(T.adoptBtn)}</button></div></div>`;
  sec.querySelector("[data-yes]").addEventListener("click", async e => {
    e.target.disabled = true;
    try { say(T.adopted((await bgApi("/adopt", { from: o.from })).adopted)); } catch (err) { say(err.message, true); }
    await importLastClosed();
    showAdopt(); showReopen(); refresh();
  });
  sec.querySelector("[data-no]").addEventListener("click", async () => {
    const { adoptDismissed = [] } = await chrome.storage.local.get("adoptDismissed");
    await chrome.storage.local.set({ adoptDismissed: [...adoptDismissed, o.from] });
    adoptOffers = adoptOffers.slice(1);
    renderAdopt();
  });
}

async function showReopen() {
  await importLastClosed();
  const { lastClosed } = await chrome.storage.local.get("lastClosed");
  const fresh = lastClosed && Date.now() - lastClosed.at < 7 * 86400e3;
  const { recent, older } = splitLastClosed(fresh ? lastClosed : null);
  $("btn-reopen").hidden = !recent.length;
  $("btn-reopen").textContent = T.reopen(recent.length);
  $("btn-reopen").title = T.reopenTip;
  $("btn-reopen-old").hidden = !older.length;
  $("btn-reopen-old").textContent = T.reopenOld(older.length);
}
for (const [id, part] of [["btn-reopen", "recent"], ["btn-reopen-old", "older"]]) {
  $(id).addEventListener("click", async () => {
    $(id).disabled = true;
    const r = await ask("reopen", { part });
    $(id).disabled = false;
    if (r && r.ok) say(T.reopened(r.result.reopened));
    else say(r ? r.error : T.error, true);
    showReopen();
  });
}
$("btn-discard").addEventListener("click", async () => {
  const r = await ask("discard");
  if (r && r.ok) say(T.discarded(r.result.discarded)); else say(r ? r.error : T.error, true);
});
applyTranslations();
loadLang().then(() => {
  applyTranslations();
  showAdopt();
  showClear();
  showClosedBanner();
  showCapture();
  showReopen();
  countTabs();
  refresh();
  ask("nudgeNow");   // a reminder that just came due shows up now, not at the next poll
});


// The agent asked to delete pages from Chrome's history: nothing happens until the user presses Delete here.
let clearTimer = null;
async function showClear() {
  const { pendingClear = [], clearJob } = await chrome.storage.local.get(["pendingClear", "clearJob"]);
  const sec = $("clear-sec");
  if (clearJob && !pendingClear.length) {                    // a clean-up is running: show its progress
    sec.hidden = false;
    sec.innerHTML = `<div class="card"><b>${esc(T.clearRunning)}</b><p>${esc(T.clearProgress(clearJob.done, clearJob.total))}</p>
      <div class="bar"><i style="width:${Math.round(100 * clearJob.done / Math.max(1, clearJob.total))}%"></i></div></div>`;
    if (!clearTimer) clearTimer = setInterval(showClear, 1000);
    return;
  }
  if (clearTimer && !clearJob) { clearInterval(clearTimer); clearTimer = null; }
  sec.hidden = !pendingClear.length;
  sec.innerHTML = pendingClear.map((p, i) => `<div class="card" data-i="${i}">
      <b>${esc(T.clearAskTitle)}</b>
      <p>${esc(T.clearAsk(p.urls.length, p.domains))}</p>
      <div class="btns"><button class="small link" data-act="no">${esc(T.cancel)}</button>
        <button class="small danger" data-act="yes">${esc(T.clearYes)}</button></div></div>`).join("");
  sec.querySelectorAll("button[data-act]").forEach(b => b.addEventListener("click", async () => {
    const p = pendingClear[Number(b.closest("[data-i]").dataset.i)];
    const yes = b.dataset.act === "yes";
    b.disabled = true;
    if (yes) {
      let ok = false;
      try { ok = await chrome.permissions.request({ permissions: ["history"] }); } catch (e) { say(String(e.message || e), true); }
      if (!ok) { b.disabled = false; return say(T.clearNoPerm, true); }
    }
    const r = await ask("clearHistory", { id: p.id, confirmed: yes });
    if (r && r.ok && yes && !r.result.error) say(T.clearStarted(r.result.total));
    else if (r && r.ok && r.result && r.result.error) say(r.result.error, true);
    showClear();
  }));
}
ask("pollCommands").then(() => showClear()).catch(() => {});
