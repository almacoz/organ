// Organ service worker: periodic tab snapshots + reminder notifications.
importScripts("i18n.js", "api.js", "capture.js");

const SNAPSHOT_MIN = 10;   // keep the graph's view of open tabs fresh
const NUDGE_MIN = 5;       // ask the bridge what deserves a reminder (cheap: ~6 ms; daily caps live server-side)

function schedule() {
  chrome.alarms.create("snapshot", { delayInMinutes: 0.2, periodInMinutes: SNAPSHOT_MIN });
  chrome.alarms.create("nudge", { delayInMinutes: 1, periodInMinutes: NUDGE_MIN });
  chrome.alarms.create("commands", { delayInMinutes: 0.5, periodInMinutes: 0.5 });   // what the agent asked for (30 s: Chrome's minimum)
}
chrome.runtime.onInstalled.addListener(schedule);
chrome.runtime.onStartup.addListener(schedule);

async function setBadge(n) {
  await chrome.action.setBadgeBackgroundColor({ color: "#4f46e5" });
  await chrome.action.setBadgeText({ text: n ? String(n) : "" });
}

async function pollNudges() {
  const { nudges = [] } = await bgApi("/nudges", {});
  const { notifUrls = {} } = await chrome.storage.local.get("notifUrls");
  for (const n of nudges) {
    const nid = "bg|" + n.id;
    notifUrls[nid] = { url: n.url, loop: n.id };
    chrome.notifications.create(nid, {
      type: "basic",
      iconUrl: "icons/128.png",
      title: n.title,
      message: n.message,
      buttons: n.url ? [{ title: T.btnOpen }, { title: T.btnDone }] : [{ title: T.btnOpen }],
      priority: 1,
    });
  }
  await chrome.storage.local.set({ notifUrls });
  return nudges.length;
}

async function refreshBadge() {
  const res = await bgApi("/loops");
  const { pendingClear = [] } = await chrome.storage.local.get("pendingClear");
  if (pendingClear.length) return setBadge("!");            // the agent is waiting for a confirmation
  await setBadge((res.loops || []).filter(l => l.due).length + (res.reminders || []).filter(r => r.overdue).length);
}

chrome.alarms.onAlarm.addListener(async alarm => {
  try {
    if (alarm.name === "snapshot") await bgSnapshot(false);
    if (alarm.name === "nudge") await pollNudges();
    if (alarm.name === "commands") {
      bgContinueClear();                                     // resume a history clean-up that was cut short
      const r = await bgPollCommands();
      if (r.waiting) return setBadge("!");                  // a confirmation is waiting: say so now
      if (!r.opened) return;                                // nothing new: skip the heavier badge refresh
    }
    await refreshBadge();
  } catch (e) {
    await chrome.action.setBadgeBackgroundColor({ color: "#9ca3af" });
    await chrome.action.setBadgeText({ text: "off" });   // bridge not running: stay quiet
  }
});

async function entry(nid) {
  const { notifUrls = {} } = await chrome.storage.local.get("notifUrls");
  return notifUrls[nid];
}
chrome.notifications.onClicked.addListener(async nid => {
  if (nid.startsWith("clear|")) {                           // confirm in the full popup page
    chrome.tabs.create({ url: chrome.runtime.getURL("popup.html?full=1") });
    return chrome.notifications.clear(nid);
  }
  const e = await entry(nid);
  if (e && e.url) chrome.tabs.create({ url: e.url });
  else chrome.tabs.create({ url: chrome.runtime.getURL("popup.html?full=1") });   // the daily digest
  chrome.notifications.clear(nid);
});
chrome.notifications.onButtonClicked.addListener(async (nid, idx) => {
  const e = await entry(nid);
  if (!e) return;
  if (idx === 0) chrome.tabs.create({ url: e.url || chrome.runtime.getURL("popup.html?full=1") });
  if (idx === 1 && !e.loop.startsWith("digest:")) await bgApi("/resolve", { id: e.loop, action: "done" }).catch(() => {});
  chrome.notifications.clear(nid);
  refreshBadge().catch(() => {});
});

// The popup asks the worker to do the work, so closing tabs finishes even if the popup closes.
chrome.runtime.onMessage.addListener((msg, _sender, reply) => {
  const run = {
    save: () => bgSnapshot(false, false, true),            // capture only on an explicit click
    park: () => bgSnapshot(true, !!msg.includePinned, true),
    nudgeNow: () => pollNudges(),
    reopen: () => bgReopenLast(msg.part === "older" ? "older" : "recent"),
    discard: () => bgDiscard(),
    pollCommands: () => bgPollCommands(),
    clearHistory: () => bgRunClear(String(msg.id || ""), !!msg.confirmed),
    openLazy: () => bgOpenLazy((msg.urls || []).filter(u => TRACKABLE.test(u)).slice(0, 60), String(msg.title || "Organ").slice(0, 40)),
  }[msg && msg.cmd];
  if (!run) return false;
  run().then(r => { refreshBadge().catch(() => {}); reply({ ok: true, result: r }); })
       .catch(e => reply({ ok: false, error: String(e.message || e) }));
  return true;   // async reply
});
