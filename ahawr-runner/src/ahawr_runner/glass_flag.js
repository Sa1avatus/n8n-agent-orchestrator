/* Glass Modern switch: sets data-glass="modern" on <html> when the board flag glass_modern is on.
 *
 * Loaded by dashboard.html and board.html. The last answer is kept in localStorage so the first
 * paint already has the right look; the features route is asked on every load and corrects it.
 * With the flag off the attribute is absent and glass_modern.css matches nothing.
 */
(function () {
"use strict";

const FLAG = "glass_modern";
const FEATURES_URL = "/api/board/features";
const STORAGE_KEY = "ahawr-glass-modern";
const ATTRIBUTE = "data-glass";
const ATTRIBUTE_VALUE = "modern";

function readFlag(answer) {
  const saved = JSON.parse(String(answer.features_json || "{}"));
  if (saved[FLAG] && typeof saved[FLAG].enabled === "boolean") return saved[FLAG].enabled;
  const defaults = answer.feature_defaults || {};
  return Boolean(defaults[FLAG] && defaults[FLAG].enabled);
}

function apply(on) {
  const root = document.documentElement;
  if (on) root.setAttribute(ATTRIBUTE, ATTRIBUTE_VALUE);
  else root.removeAttribute(ATTRIBUTE);
}

function remember(on) {
  try { localStorage.setItem(STORAGE_KEY, on ? "1" : "0"); } catch (e) { /* the answer is asked again on the next load */ }
}

function cached() {
  try { return localStorage.getItem(STORAGE_KEY) === "1"; } catch (e) { return false; }
}

function refresh() {
  return fetch(FEATURES_URL, { cache: "no-store", credentials: "same-origin" })
    .then((response) => (response.ok ? response.json() : null))
    .then((answer) => {
      if (!answer) return;
      const on = readFlag(answer);
      remember(on);
      apply(on);
    })
    .catch(() => { /* the cached look stays until the route answers */ });
}

const BoardGlassFlag = { readFlag, apply, refresh };
if (typeof module !== "undefined" && module.exports) {
  module.exports = BoardGlassFlag;
} else {
  apply(cached());
  refresh();
  globalThis.BoardGlassFlag = BoardGlassFlag;
}
})();
