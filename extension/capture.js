// Opt-in capture of the visible text of AI threads (Google AI Mode, ChatGPT, Claude, Gemini, Perplexity).
// Runs ONLY when the user presses Save / Save & close in the popup (never from the background alarm),
// and only if they granted these optional host permissions. The server sanitizes and caps it again.
const AI_ORIGINS = [
  "https://www.google.com/search*", "https://chatgpt.com/*", "https://chat.openai.com/*",
  "https://claude.ai/*", "https://gemini.google.com/*", "https://www.perplexity.ai/*",
];
const AI_THREAD = new RegExp(
  "google\\.[a-z.]+/search\\?(?:[^#]*&)?udm=50(?:[&#]|$)" +
  "|(?:^|//)(?:www\\.)?chatgpt\\.com/(?:g/[^/?#]+/)?c/[\\w-]|(?:^|//)chat\\.openai\\.com/c/[\\w-]" +
  "|(?:^|//)claude\\.ai/chat/[\\w-]|(?:^|//)gemini\\.google\\.com/(?:app|gem/[^/?#]+)/[\\w-]" +
  "|(?:^|//)(?:www\\.)?perplexity\\.ai/search/[\\w-]", "i");
const SNAPSHOT_HEAD = 2000, SNAPSHOT_MAX = 8000;   // characters; the server enforces 8 KB in bytes

const isAiThread = url => !!url && AI_THREAD.test(url);

// Serialized and run INSIDE the page: must not use anything defined outside it.
// Only <main>: the sidebar lists the titles of your other chats, which are not part of this thread.
function extractThread() {
  const root = document.querySelector("main") || document.querySelector("[role=main]");
  const text = root ? (root.innerText || "").trim() : "";
  return text ? text.slice(0, 60000) : null;
}

// The opening question plus the latest part of a long thread.
function trimSnapshot(text) {
  if (text.length <= SNAPSHOT_MAX) return text;
  return text.slice(0, SNAPSHOT_HEAD) + "\n[...]\n" + text.slice(-(SNAPSHOT_MAX - SNAPSHOT_HEAD));
}

async function captureAllowed() {
  const { captureAI } = await chrome.storage.local.get("captureAI");
  return !!captureAI && await chrome.permissions.contains({ origins: AI_ORIGINS });
}

// {text} or null (unloaded tab, no <main>, page not readable). Never throws.
async function captureTab(tab) {
  if (tab.discarded || !isAiThread(tab.url)) return null;
  try {
    const [res] = await chrome.scripting.executeScript({ target: { tabId: tab.id }, func: extractThread });
    return res && res.result ? { text: trimSnapshot(res.result) } : null;
  } catch (_) { return null; }
}
