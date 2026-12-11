// UI strings. English by default; user can switch EN / ES in the popup (persisted per profile).
let BG_LANG = "en";

const STRINGS = {
  en: {
    noBridge: "Organ isn't running. In the organ folder run ./start.sh (Windows: start.cmd) and leave it open.",
    pageTitle: "Organ — pending", counting: "Counting tabs…",
    save: "Save", saveTip: "Save every tab to your graph without closing them",
    park: "Save & close all", parkTip: "Save everything and close the tabs (not pinned ones, not ones playing audio)",
    confirm: n => `<b>${n}</b> tabs will close. They stay saved and I'll remind you, but anything half-typed in a form is lost.`,
    yesClose: "Yes, close them", cancel: "Cancel",
    pending: "Pending", loading: "Loading…",
    threads: "Threads (found by the graph)", linkedBy: "linked by",
    openThread: n => `↗ Open these ${n} (unloaded)`, doneThread: "✓ Whole thread done",
    footer: "Everything stays on your computer. Ask your agent: “what was I in the middle of?”",
    tabCount: (n, c, why) => `${n} open tabs · ${c} can be saved and closed` + (why.length ? ` (${why.join(" · ")})` : ""),
    whyPinned: n => `${n} pinned`, whyInternal: n => `${n} browser pages`, whyAudible: n => `${n} playing audio`,
    searched: t => `🔍 you searched “${t}”`, cameFrom: d => `↩ you came from ${d}`,
    parked: "closed & saved", open: "open", idle: a => `not looked at for ${a}`, snoozedUntil: d => `💤 until ${d}`,
    done: "✓ Done", tomorrow: "💤 Tomorrow", connected: "connected", offline: "offline",
    overdue: "overdue", dueAt: d => `due ${d}`,
    empty: "Nothing pending. Use “Save” so your graph knows what you have open.",
    alsoPinned: n => `Also close my ${n} pinned tabs (they come back pinned)`,
    dash: "Open dashboard",
    saving: "Saving…", saved: n => `Saved ${n} tabs to your graph.`,
    nothingToClose: (p, s) => `Saved ${s} tabs, closed none: ` + (p ? `${p} are pinned, and Organ never closes pinned tabs. Unpin the ones you want it to close.` : "there are no web pages to close."), closing: "Saving and closing…",
    closedMsg: n => `You closed ${n} tabs. They're saved in your graph; here is what's still pending.`,
    reopen: n => `↺ Reopen the ${n} I was using`, reopenOld: n => `+ ${n} older (untouched for days)`,
    adoptTitle: "Want your tabs back? 👋",
    adoptText: (n, label) => `You had ${n} tab${n === 1 ? "" : "s"} saved` + (label ? ` in ${label}` : "") + ". They're safe; I can show them here again.",
    adoptBtn: "Yes, bring them", adoptHide: "No, thanks", adopted: n => `Done, your ${n} tabs are back. 🙌`,
    clearAskTitle: "Clear this from Chrome's history? 🧹",
    clearAsk: (n, d) => [n ? `${n} page${n === 1 ? "" : "s"}` : "", d.length ? `everything from ${d.join(", ")}` : ""].filter(Boolean).join(" and ") + ". Organ keeps its copy, so you can open them again later.",
    clearTabs: "Open tabs on them will be closed (saved first).",
    clearRunning: "Clearing Chrome's history… 🧹", clearProgress: (d, n) => `${d} of ${n} addresses. You can keep browsing.`,
    clearStarted: n => `Clearing ${n} addresses little by little, so Chrome doesn't freeze.`,
    clearYes: "Yes, clear it", clearNoPerm: "Chrome did not allow history access, so nothing was deleted.",
    clearDone: (n, t) => `Deleted ${n} address${n === 1 ? "" : "es"} from Chrome's history` + (t ? `, closed ${t} tab${t === 1 ? "" : "s"}.` : "."),
    reopenTip: "Pinned tabs and the ones used in the 24 h before closing. Pinned ones come back pinned.", reopened: n => `Reopened ${n} tabs in a collapsed group, unloaded: they use memory only when you click one.`,
    capture: "Also save the text of AI threads", captureTip: "Opt-in. Only when you press Save: copies the visible text of Google AI Mode, ChatGPT, Claude, Gemini and Perplexity chats (secrets and emails removed, 8 KB max) so you keep them even if the link expires. Chrome asks for permission on those sites.",
    snapped: n => ` · text of ${n} AI thread${n === 1 ? "" : "s"} saved`, aiKept: n => ` ${n} AI thread${n === 1 ? "" : "s"} stayed open because its text could not be saved.`,
    discard: "🧹 Free memory", discardTip: "Unload background tabs from memory without closing them",
    discarded: n => n ? `Freed ${n} background tabs (they reload when you click them).` : "Nothing to free.",
    archived: n => `${n} old reading/video tabs archived (30+ days untouched).`,
    groups: { course: "🎓 Courses & certifications", shopping: "🛒 Purchases", application: "📝 Forms & applications",
              work: "🛠 Work", reading: "📖 To read", video: "▶️ To watch", research: "🔬 AI research", other: "🔖 Other" },
    btnOpen: "Open", btnDone: "Done ✓", error: "Error",
  },
  es: {
    noBridge: "Organ no está corriendo. En la carpeta organ ejecuta ./start.sh (Windows: start.cmd) y déjalo abierto.",
    pageTitle: "Organ — pendientes", counting: "Contando pestañas…",
    save: "Guardar", saveTip: "Guarda todas las pestañas en tu grafo sin cerrarlas",
    park: "Guardar y cerrar todo", parkTip: "Guarda todo y cierra las pestañas (no las fijadas ni las que suenan)",
    confirm: n => `Se cerrarán <b>${n}</b> pestañas. Quedan guardadas y te las recuerdo, pero lo que tengas a medio escribir en un formulario se pierde.`,
    yesClose: "Sí, cerrar", cancel: "Cancelar",
    pending: "Pendientes", loading: "Cargando…",
    threads: "Hilos (los encontró el grafo)", linkedBy: "unidos por",
    openThread: n => `↗ Abrir estas ${n} (sin cargar)`, doneThread: "✓ Hilo terminado",
    footer: "Todo queda en tu equipo. Pregúntale a tu agente: «¿qué tenía pendiente?»",
    tabCount: (n, c, why) => `${n} pestañas abiertas · ${c} se pueden guardar y cerrar` + (why.length ? ` (${why.join(" · ")})` : ""),
    whyPinned: n => `${n} fijadas`, whyInternal: n => `${n} páginas del navegador`, whyAudible: n => `${n} con sonido`,
    searched: t => `🔍 buscaste «${t}»`, cameFrom: d => `↩ venías de ${d}`,
    parked: "cerrada y guardada", open: "abierta", idle: a => `sin mirarla hace ${a}`, snoozedUntil: d => `💤 hasta ${d}`,
    done: "✓ Hecho", tomorrow: "💤 Mañana", connected: "conectado", offline: "sin conexión",
    overdue: "vencido", dueAt: d => `para ${d}`,
    empty: "Nada pendiente. Usa «Guardar» para que tu grafo sepa qué tienes abierto.",
    alsoPinned: n => `Cerrar también mis ${n} pestañas fijadas (vuelven fijadas)`,
    dash: "Abrir dashboard",
    saving: "Guardando…", saved: n => `Guardadas ${n} pestañas en tu grafo.`,
    nothingToClose: (p, s) => `Guardé ${s} pestañas y no cerré ninguna: ` + (p ? `${p} están fijadas, y Organ nunca cierra las fijadas. Desfija las que quieras que cierre.` : "no hay páginas web para cerrar."), closing: "Guardando y cerrando…",
    closedMsg: n => `Cerraste ${n} pestañas. Están guardadas en tu grafo; aquí está lo que quedó pendiente.`,
    reopen: n => `↺ Reabrir las ${n} que estaba usando`, reopenOld: n => `+ ${n} antiguas (sin tocar hace días)`,
    adoptTitle: "¿Recuperamos tus pestañas? 👋",
    adoptText: (n, label) => `Tenías ${n} pestaña${n === 1 ? "" : "s"} guardada${n === 1 ? "" : "s"}` + (label ? ` en ${label}` : "") + ". Están a salvo; las puedo mostrar aquí otra vez.",
    adoptBtn: "Sí, tráelas", adoptHide: "No, gracias", adopted: n => `Listo, volvieron tus ${n} pestañas. 🙌`,
    clearAskTitle: "¿Borro esto del historial de Chrome? 🧹",
    clearAsk: (n, d) => [n ? `${n} página${n === 1 ? "" : "s"}` : "", d.length ? `todo lo de ${d.join(", ")}` : ""].filter(Boolean).join(" y ") + ". Organ guarda su copia, así que las puedes abrir luego.",
    clearTabs: "Las pestañas abiertas en esas páginas se cerrarán (antes se guardan).",
    clearRunning: "Borrando del historial de Chrome… 🧹", clearProgress: (d, n) => `${d} de ${n} direcciones. Puedes seguir navegando.`,
    clearStarted: n => `Borrando ${n} direcciones poco a poco, para no trabar Chrome.`,
    clearYes: "Sí, bórralo", clearNoPerm: "Chrome no permitió el acceso al historial; no se borró nada.",
    clearDone: (n, t) => `Borradas ${n} direcciones del historial de Chrome` + (t ? `, ${t} pestañas cerradas.` : "."),
    reopenTip: "Las fijadas y las usadas en las 24 h antes de cerrar. Las fijadas vuelven fijadas.", reopened: n => `Reabiertas ${n} pestañas en un grupo plegado, sin cargar: solo usan memoria cuando haces clic en una.`,
    capture: "Guardar también el texto de los hilos de IA", captureTip: "Opcional. Solo cuando pulsas Guardar: copia el texto visible de chats de Google AI Mode, ChatGPT, Claude, Gemini y Perplexity (sin secretos ni correos, máx. 8 KB) para conservarlos aunque el enlace expire. Chrome pide permiso para esos sitios.",
    snapped: n => ` · texto de ${n} hilo${n === 1 ? "" : "s"} de IA guardado`, aiKept: n => ` ${n} hilo${n === 1 ? "" : "s"} de IA se quedó abierto porque no se pudo guardar su texto.`,
    discard: "🧹 Liberar memoria", discardTip: "Descarga de memoria las pestañas en segundo plano sin cerrarlas",
    discarded: n => n ? `Liberadas ${n} pestañas en segundo plano (se recargan al hacer clic).` : "No hay nada que liberar.",
    archived: n => `${n} lecturas/videos viejos archivados (30+ días sin tocar).`,
    groups: { course: "🎓 Cursos y certificaciones", shopping: "🛒 Compras", application: "📝 Formularios y postulaciones",
              work: "🛠 Trabajo", reading: "📖 Para leer", video: "▶️ Para ver", research: "🔬 Investigación con IA", other: "🔖 Otros" },
    btnOpen: "Abrir", btnDone: "Hecho ✓", error: "Error",
  },
};
let T = STRINGS[BG_LANG];
// Extension pages can read localStorage synchronously: paint in the right language from the first frame.
try { const l = self.localStorage && localStorage.getItem("organLang"); if (l === "es" || l === "en") { BG_LANG = l; T = STRINGS[l]; } } catch (_) {}

function _applyLangCode(lang) {
  BG_LANG = lang === "es" ? "es" : "en";
  T = STRINGS[BG_LANG];
  return BG_LANG;
}

let _langLoaded = false;
async function loadLang() {
  if (_langLoaded) return BG_LANG;
  try {
    const { organLang } = await chrome.storage.local.get("organLang");
    if (organLang === "en" || organLang === "es") {
      _applyLangCode(organLang);
      try { self.localStorage && localStorage.setItem("organLang", organLang); } catch (_) {}
    }
  } catch (_) {}
  _langLoaded = true;
  return BG_LANG;
}

async function setLang(lang) {
  const code = _applyLangCode(lang);
  _langLoaded = true;
  try { self.localStorage && localStorage.setItem("organLang", code); } catch (_) {}
  try { await chrome.storage.local.set({ organLang: code }); } catch (_) {}
  return code;
}

if (self.chrome && chrome.storage && chrome.storage.onChanged) {
  chrome.storage.onChanged.addListener((changes, area) => {
    if (area === "local" && changes.organLang && changes.organLang.newValue) {
      _applyLangCode(changes.organLang.newValue);
    }
  });
}
