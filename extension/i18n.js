// UI strings. English by default; Spanish when the browser's UI language is Spanish.
const BG_LANG = (() => {
  const l = ((self.chrome && chrome.i18n && chrome.i18n.getUILanguage()) || self.navigator?.language || "en").toLowerCase();
  return l.startsWith("es") ? "es" : "en";
})();

const STRINGS = {
  en: {
    noBridge: "Can't reach Organ. Is `python cli.py serve` running?",
    pageTitle: "Organ — pending", counting: "Counting tabs…",
    save: "Save", saveTip: "Save every tab to your graph without closing them",
    park: "Save & close all", parkTip: "Save everything and close the tabs (not pinned ones, not ones playing audio)",
    confirm: n => `<b>${n}</b> tabs will close. They stay saved and I'll remind you, but anything half-typed in a form is lost.`,
    yesClose: "Yes, close them", cancel: "Cancel",
    pending: "Pending", loading: "Loading…",
    footer: "Everything stays on your computer. Ask your agent: “what was I in the middle of?”",
    tabCount: (n, c) => `${n} open tabs · ${c} can be saved and closed`,
    searched: t => `🔍 you searched “${t}”`, cameFrom: d => `↩ you came from ${d}`,
    parked: "closed & saved", open: "open", idle: a => `not looked at for ${a}`, snoozedUntil: d => `💤 until ${d}`,
    done: "✓ Done", tomorrow: "💤 Tomorrow", connected: "connected", offline: "offline",
    overdue: "overdue", dueAt: d => `due ${d}`,
    empty: "Nothing pending. Use “Save” so your graph knows what you have open.",
    saving: "Saving…", saved: n => `Saved ${n} tabs to your graph.`, closing: "Saving and closing…",
    closedMsg: n => `You closed ${n} tabs. They're saved in your graph; here is what's still pending.`,
    reopen: n => `↺ Reopen the ${n} I closed`, reopened: n => `Reopened ${n} tabs in a collapsed group, unloaded: they use memory only when you click one.`,
    discard: "🧹 Free memory", discardTip: "Unload background tabs from memory without closing them",
    discarded: n => n ? `Freed ${n} background tabs (they reload when you click them).` : "Nothing to free.",
    archived: n => `${n} old reading/video tabs archived (30+ days untouched).`,
    groups: { course: "🎓 Courses & certifications", shopping: "🛒 Purchases", application: "📝 Forms & applications",
              work: "🛠 Work", reading: "📖 To read", video: "▶️ To watch", other: "🔖 Other" },
    btnOpen: "Open", btnDone: "Done ✓", error: "Error",
  },
  es: {
    noBridge: "No encuentro Organ. ¿Está corriendo `python cli.py serve`?",
    pageTitle: "Organ — pendientes", counting: "Contando pestañas…",
    save: "Guardar", saveTip: "Guarda todas las pestañas en tu grafo sin cerrarlas",
    park: "Guardar y cerrar todo", parkTip: "Guarda todo y cierra las pestañas (no las fijadas ni las que suenan)",
    confirm: n => `Se cerrarán <b>${n}</b> pestañas. Quedan guardadas y te las recuerdo, pero lo que tengas a medio escribir en un formulario se pierde.`,
    yesClose: "Sí, cerrar", cancel: "Cancelar",
    pending: "Pendientes", loading: "Cargando…",
    footer: "Todo queda en tu equipo. Pregúntale a tu agente: «¿qué tenía pendiente?»",
    tabCount: (n, c) => `${n} pestañas abiertas · ${c} se pueden guardar y cerrar`,
    searched: t => `🔍 buscaste «${t}»`, cameFrom: d => `↩ venías de ${d}`,
    parked: "cerrada y guardada", open: "abierta", idle: a => `sin mirarla hace ${a}`, snoozedUntil: d => `💤 hasta ${d}`,
    done: "✓ Hecho", tomorrow: "💤 Mañana", connected: "conectado", offline: "sin conexión",
    overdue: "vencido", dueAt: d => `para ${d}`,
    empty: "Nada pendiente. Usa «Guardar» para que tu grafo sepa qué tienes abierto.",
    saving: "Guardando…", saved: n => `Guardadas ${n} pestañas en tu grafo.`, closing: "Guardando y cerrando…",
    closedMsg: n => `Cerraste ${n} pestañas. Están guardadas en tu grafo; aquí está lo que quedó pendiente.`,
    reopen: n => `↺ Reabrir las ${n} que cerré`, reopened: n => `Reabiertas ${n} pestañas en un grupo plegado, sin cargar: solo usan memoria cuando haces clic en una.`,
    discard: "🧹 Liberar memoria", discardTip: "Descarga de memoria las pestañas en segundo plano sin cerrarlas",
    discarded: n => n ? `Liberadas ${n} pestañas en segundo plano (se recargan al hacer clic).` : "No hay nada que liberar.",
    archived: n => `${n} lecturas/videos viejos archivados (30+ días sin tocar).`,
    groups: { course: "🎓 Cursos y certificaciones", shopping: "🛒 Compras", application: "📝 Formularios y postulaciones",
              work: "🛠 Trabajo", reading: "📖 Para leer", video: "▶️ Para ver", other: "🔖 Otros" },
    btnOpen: "Abrir", btnDone: "Hecho ✓", error: "Error",
  },
};
const T = STRINGS[BG_LANG];
