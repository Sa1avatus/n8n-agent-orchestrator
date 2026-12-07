# Dashboard: the srcstate strip with the OpenCode icon

> Note: the reference image `srcstate-opencode-reference.png` named below is not in this
> folder yet: the live dashboard is unreachable in this environment, so it must be captured
> with `python -m ahawr_runner.qa capture --contract ahawr-dashboard-opencode-icon` against
> the QA stack before this contract gates a review. Every item below is pinned by the DOM
> text dump and by the source and test lines quoted here.

## Dashboard header: #srcstate
- Open: route / (the dashboard shell served by dashboard.py:307; the strip is the div
  `#srcstate` at dashboard.html:357), viewport 1280x800
- Layout: one line under the header: the div `#srcstate` is a flex row (gap 10px,
  flex-wrap) of 20x20 inline-flex icon spans, one per known client, in the order
  ahawr-runner, hermes, codex, opencode, deepseek; no text labels, only tooltips.
- Reference image: srcstate-opencode-reference.png
- C1: #srcstate renders exactly five spans: `<span class="srcicon ok" data-src="ahawr-runner" ...>`,
  `data-src="hermes"`, `data-src="codex"`, `data-src="opencode"`, `data-src="deepseek"`, in
  this order (SOURCE_CLIENTS array, dashboard.html:607-618; pinned by
  tests/dashboard_srcstate_opencode.test.js:63-67).
- C2: the OpenCode icon sits directly between the Codex icon and the DeepSeek icon: the span
  `<span class="srcicon ok" data-src="opencode" role="img" aria-label="OpenCode: ok" title="OpenCode: ok">`
  or its off form follows the `data-src="codex"` span and precedes the `data-src="deepseek"`
  span (the `{ key: "opencode", ... }` entry, dashboard.html:615).
- C3: flag-on expectation (opencode_engine enabled, the `opencode` binary on PATH and the
  bundled template complete): the probe answers "ok" in that check order (dashboard.py:733-755)
  and GET api/runs carries sources.opencode "ok" (dashboard.py:527, 588); the span has class
  `srcicon ok` and its aria-label and title carry the client name and the state: the pinned
  test asserts exactly `<span class="srcicon ok" data-src="opencode" role="img" aria-label="OpenCode: ok" title="OpenCode: ok">`
  (tests/dashboard_srcstate_opencode.test.js:81-84); on the live page the label comes from the
  i18n value `OpenCode: ok` (board_i18n_en.json:58) and the builder appends the reason wording
  only for a non-ok state (dashboard.html:654), so the tooltip reads `OpenCode: ok` - the QA
  screenshot must show the name and the state, never a doubled suffix. Shortcut: the CSS colours ready marks
  only per brand (`#srcstate .srcicon.ok[data-src=...]`, dashboard.html:131-134) and opencode
  has no brand colour yet, so the green/ok state is proven by the class and the tooltip, not
  by colour; upgrade when a brand colour is added (`ahawr-runner/docs/opencode-engine.md`,
  "Status icon in srcstate" and "Colour of the srcstate icon").
- C4: flag-off expectation: the probe answers `engine_disabled` first, then `not_installed`
  (binary missing), then `provider_missing` (template incomplete), in that order
  (dashboard.py:728-755); the span gets class `srcicon off` and the grey colour
  `var(--src-off)` (#9aa1ad in the light theme, dashboard.html:58; #6f7787 in the dark theme,
  dashboard.html:74), and the aria-label and title carry the label `OpenCode: not connected`,
  with the reason after it: `<span class="srcicon off" data-src="opencode" role="img" aria-label="OpenCode: not connected" title="OpenCode: not connected: engine_disabled">`,
  likewise for `not_installed` and `provider_missing`
  (tests/dashboard_srcstate_opencode.test.js:102-113, 118-137). On the live page the translated
  `.off` value makes the tooltip read `OpenCode: not connected: engine disabled`
  (board_i18n_en.json:58, dashboard.html:652-654): the reason wording comes from the
  `dashboard.srcstate.opencode.reason.engine_disabled` key, so the raw code is not repeated.
- C5: the four existing icons keep their exact class and aria-label as before the OpenCode
  entry: `<span class="srcicon ok" data-src="ahawr-runner" role="img" aria-label="Claude: ok" title="Claude: ok">`,
  `data-src="hermes"` with `Hermes: ok`, `data-src="codex"` with `Codex: ok`, and
  `<span class="srcicon off" data-src="deepseek" role="img" aria-label="DeepSeek: not connected" title="DeepSeek: not connected">`
  (pinned byte for byte by tests/dashboard_srcstate_opencode.test.js:144-153).
- C6: the OpenCode icon never changes the layout: `#srcstate` stays `display: flex` with
  `gap: 10px` and `flex-wrap: wrap` (dashboard.html:127), every icon stays
  `display: inline-flex; width: 20px; height: 20px` (dashboard.html:129-130), the strip gains
  no text and no wrapper element, and the rest of the header is untouched.
