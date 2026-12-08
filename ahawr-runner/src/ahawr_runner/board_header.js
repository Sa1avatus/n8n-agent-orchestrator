/* Left panel header buttons: language (flag), theme, view and interface translations.
 *
 * Loaded by dashboard.html. The theme and view switches keep their own logic there and call
 * paint(); this file owns the icons, the labels, the language list and the translations button.
 * Mockup: docs/sidebar-toolbar-mockup.html
 */
(function () {
"use strict";

const LANG_KEY = "board.lang";   // shared with the board frame (board_i18n.js)
const FRAME_WAIT_MS = 100;
const FRAME_WAIT_TRIES = 100;    // 10 s for the board frame to load

const FLAGS = {
  en: '<svg class="hb-flag" viewBox="0 0 60 40"><rect width="60" height="40" fill="#012169"/><path d="M0 0L60 40M60 0L0 40" stroke="#fff" stroke-width="8"/><path d="M0 0L60 40M60 0L0 40" stroke="#C8102E" stroke-width="3.5"/><path d="M30 0V40M0 20H60" stroke="#fff" stroke-width="13"/><path d="M30 0V40M0 20H60" stroke="#C8102E" stroke-width="7.5"/></svg>',
  ru: '<svg class="hb-flag" viewBox="0 0 60 40"><rect width="60" height="40" fill="#fff"/><rect y="13.33" width="60" height="13.34" fill="#0039A6"/><rect y="26.67" width="60" height="13.33" fill="#D52B1E"/></svg>',
};

function icon(paths) {
  return '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' + paths + "</svg>";
}

const ICONS = {
  theme: {
    auto: icon('<circle cx="12" cy="12" r="8.5"/><path d="M12 3.5a8.5 8.5 0 0 1 0 17z" fill="currentColor"/>'),
    light: icon('<circle cx="12" cy="12" r="4.2"/><path d="M12 2v2.5M12 19.5V22M2 12h2.5M19.5 12H22M4.9 4.9l1.8 1.8M17.3 17.3l1.8 1.8M19.1 4.9l-1.8 1.8M6.7 17.3l-1.8 1.8"/>'),
    dark: icon('<path d="M20 14.5A8.5 8.5 0 0 1 9.5 4a8.5 8.5 0 1 0 10.5 10.5z"/>'),
  },
  view: {
    auto: icon('<rect x="2.5" y="4" width="14" height="11" rx="1.5"/><path d="M6 19h6"/><rect x="15.5" y="9" width="6" height="11" rx="1.5"/>'),
    mobile: icon('<rect x="7" y="2.5" width="10" height="19" rx="2.5"/><path d="M11 18h2"/>'),
    desktop: icon('<rect x="2.5" y="4" width="19" height="13" rx="1.5"/><path d="M8 21h8M12 17v4"/>'),
  },
};

const TRANSLATE_ICON = '<svg width="18" height="18" viewBox="0 0 24 24"><rect x="1.5" y="2" width="13" height="13" rx="2.5" fill="currentColor"/><text x="8" y="12.2" font-size="10" text-anchor="middle" style="fill:var(--panel)">文</text><rect x="10" y="9.5" width="12.5" height="12.5" rx="2.5" style="fill:var(--panel)" stroke="currentColor" stroke-width="1.5"/><text x="16.25" y="19.2" font-size="10" font-weight="700" text-anchor="middle" fill="currentColor">A</text></svg>';

const ENGLISH = {
  "header.language": "Language: {name}",
  "header.theme_auto": "Theme: Auto",
  "header.theme_light": "Theme: Light",
  "header.theme_dark": "Theme: Dark",
  "header.view_auto": "View: Auto",
  "header.view_mobile": "View: Mobile",
  "header.view_desktop": "View: Desktop",
  "header.translations": "Interface translations",
};

const state = { languages: [{ code: "en", name: "English" }], strings: {}, theme: "auto", view: "auto" };

function currentLanguage() {
  try { return localStorage.getItem(LANG_KEY) || "en"; } catch (e) { return "en"; }
}

function text(key) {
  const table = state.strings[currentLanguage()] || {};
  return table[key] || ENGLISH[key];
}

function esc(value) {
  return String(value).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
}

function flagOf(code) {
  return Object.prototype.hasOwnProperty.call(FLAGS, code) ? FLAGS[code] : `<span class="hb-code">${esc(code)}</span>`;
}

function buttonHtml(picture, label) {
  return `${picture}<span class="hb-label">${esc(label)}</span>`;
}

function fill(id, picture, label) {
  const button = document.getElementById(id);
  if (!button) return;
  button.innerHTML = buttonHtml(picture, label);
  button.setAttribute("aria-label", label);
  button.setAttribute("data-tip", label);
}

function paintLanguage() {
  const code = currentLanguage();
  const language = state.languages.find((l) => l.code === code) || { code, name: code };
  fill("langbtn", flagOf(code), text("header.language").replace("{name}", language.name));
  const menu = document.getElementById("langmenu");
  if (!menu) return;
  menu.innerHTML = state.languages.map((l) =>
    `<button type="button" data-lang="${esc(l.code)}" aria-current="${l.code === code}">${flagOf(l.code)}${esc(l.name)}</button>`).join("");
}

/* kind is "theme" or "view", mode one of the modes of that switch */
function paint(kind, mode) {
  state[kind] = mode;
  const button = document.getElementById(kind + "btn");
  if (button) button.setAttribute("data-" + kind, mode);
  fill(kind + "btn", ICONS[kind][mode], text(`header.${kind}_${mode}`));
}

function paintAll() {
  paintLanguage();
  paint("theme", state.theme);
  paint("view", state.view);
  fill("trbtn", TRANSLATE_ICON, text("header.translations"));
}

/* d is the answer of GET /api/board/i18n, fetched once by the page */
function setStrings(d) {
  state.strings = d.strings || {};
  const enabled = (d.languages || []).filter((l) => l.enabled !== false);
  if (enabled.length) state.languages = enabled;
  paintAll();
}

function chooseLanguage(code, frame) {
  try { localStorage.setItem(LANG_KEY, code); } catch (e) { /* the choice holds until the page is left */ }
  // the page's own listeners wait for a storage event, which the writing document does not get
  window.dispatchEvent(new StorageEvent("storage", { key: LANG_KEY, newValue: code }));
  const board = frame && frame.contentWindow && frame.contentWindow.BoardI18n;
  if (board) board.setLanguage(code);
}

function openTranslations(app, triesLeft) {
  const frame = app.frame();
  const board = frame && frame.contentWindow;
  if (board && board.BoardI18nUI) {
    board.BoardI18nUI.open();
  } else if (triesLeft > 0) {
    setTimeout(() => openTranslations(app, triesLeft - 1), FRAME_WAIT_MS);
  }
}

function editorOf(app) {
  const frame = app.frame();
  return (frame && frame.contentWindow && frame.contentWindow.BoardI18nUI) || null;
}

function closeTranslations(app) {
  const editor = editorOf(app);
  if (editor) editor.close();
}

/* a second press of the button closes the window that is on screen */
function toggleTranslations(app) {
  const editor = editorOf(app);
  if (editor && editor.isOpen() && app.boardShown()) {
    editor.close();
    return;
  }
  app.showBoard();
  openTranslations(app, FRAME_WAIT_TRIES);
}

/* app: frame() gives the board iframe, showBoard() brings its missions page up, boardShown() says
 * whether the board frame is on screen */
function mount(app) {
  const button = document.getElementById("langbtn");
  const menu = document.getElementById("langmenu");
  const translate = document.getElementById("trbtn");
  if (!button || !menu || !translate) return;
  const show = (open) => {
    menu.hidden = !open;
    button.setAttribute("aria-expanded", String(open));
  };
  button.addEventListener("click", () => show(menu.hidden));
  menu.addEventListener("click", (event) => {
    const choice = event.target.closest("button[data-lang]");
    if (!choice) return;
    chooseLanguage(choice.dataset.lang, app.frame());
    show(false);
    button.focus();
  });
  document.addEventListener("click", (event) => {
    if (!event.target.closest(".hb-lang")) show(false);
  });
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || menu.hidden) return;
    show(false);
    button.focus();
  });
  // a click inside the board frame does not reach this document: the lost focus closes the list
  window.addEventListener("blur", () => show(false));
  translate.addEventListener("click", () => toggleTranslations(app));
  // another tab leaves the missions page: its window must not cover the next one
  const tabs = document.getElementById("viewtabs");
  if (tabs) tabs.addEventListener("click", () => closeTranslations(app));
  document.addEventListener("keydown", (event) => { if (event.key === "Escape") closeTranslations(app); });
  window.addEventListener("storage", (event) => { if (event.key === LANG_KEY) paintAll(); });
  paintAll();
}

const api = { paint, setStrings, mount, flagOf, chooseLanguage, openTranslations, toggleTranslations };
if (typeof module !== "undefined" && module.exports) {
  module.exports = api;
} else {
  window.ahawrHeader = api;
}
})();
