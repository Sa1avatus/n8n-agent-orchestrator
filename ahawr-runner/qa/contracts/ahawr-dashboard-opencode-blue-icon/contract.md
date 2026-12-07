# Dashboard: the srcstate strip with the OpenCode mark blue-flagged

> Note: the reference image `srcstate-opencode-blue-icon-reference.png` named below is not in
> this folder yet: the live dashboard is unreachable in this environment, so it must be captured
> with `python -m ahawr_runner.qa capture --contract ahawr-dashboard-opencode-blue-icon` against
> the QA stack before this contract gates a review. Every item below is pinned by the source and
> test lines quoted here. The strip itself is unchanged apart from the OpenCode mark and the
> `data-blue-ok='1'` marker (T003), so `ahawr-dashboard-opencode-icon/contract.md` stays the
> contract for the other four marks.

## Dashboard header: #srcstate
- Open: route / (the dashboard shell served by dashboard.py:307-309; the strip is the div
  `#srcstate` at dashboard.html:357), viewport 1280x800
- Layout: one line under the header: the div `#srcstate` is a flex row (gap 10px, flex-wrap) of
  20x20 inline-flex icon spans, one per known client, in the order ahawr-runner, hermes, codex,
  opencode, deepseek; no text labels, only tooltips.
- Reference image: srcstate-opencode-blue-icon-reference.png
- C1: #srcstate renders exactly five spans, `<span class="srcicon ok" data-src="ahawr-runner" ...>`,
  `data-src="hermes"`, `data-src="codex"`, `data-src="opencode"`, `data-src="deepseek"`, in this
  order (SOURCE_CLIENTS array, dashboard.html:607-618, the opencode row at :615; the strip is
  painted from the sources of GET api/runs at dashboard.html:669).
- C2: the ok OpenCode mark is `<span class="srcicon ok" data-src="opencode" role="img"
  aria-label="OpenCode: ok" title="OpenCode: ok" data-blue-ok='1'>` (sourceBadge,
  dashboard.html:647-657; the marker is emitted on the ok opencode span only, dashboard.html:656;
  pinned byte for byte by tests/board_srcstate_opencode.test.js:86-89 and the marker count by :104-105).
  The label text is the English i18n value `OpenCode: ok` (board_i18n_en.json:58, BUNDLED_EN
  board_i18n.js:690; the ru key at board_i18n_ru.json:58 is translated, so this text holds when the
  page runs in English) or the fallback `${client.label}: ok` (dashboard.html:651); the
  probe answers "ok" only when the flag is on, the `opencode` binary is on PATH and the bundled
  template is complete (dashboard.py:733-755).
- C3: the blue colour of that mark comes from the marker:
  `.srcicon[data-src="opencode"].ok[data-blue-ok="1"] { color: var(--opencode-blue, #4A9EFF); }`
  (board.css:657, `--opencode-blue: #4A9EFF` at board.css:9). The screenshot must show a blue
  OpenCode icon and no blue on any other mark, because no other span carries the marker
  (dashboard.html:656, tests/board_srcstate_opencode.test.js:96-103). Open risk: the dashboard
  page links only board_guards.css (dashboard.html:1527) and board_control.css (:1592), and
  board.css is loaded by the board page (board.html:26) inside the iframe (dashboard.html:369),
  so on the live dashboard the rule cannot reach `#srcstate` until it is mirrored into the
  dashboard styles; the marker itself is still asserted by C2.
- C4: the off OpenCode mark is `<span class="srcicon off" data-src="opencode" role="img"
  aria-label="OpenCode: not connected" title="OpenCode: not connected: engine disabled">`: with
  the flag off the probe answers `engine_disabled` before PATH or the template
  (dashboard.py:739-742), the reason wording for a non-ok state comes from the
  `dashboard.srcstate.opencode.reason.engine_disabled` key (dashboard.html:653-654), the label is
  `OpenCode: not connected` (board_i18n_en.json:58, BUNDLED_EN board_i18n.js:691), and the span
  carries no `data-blue-ok`
  marker (:656, tests/board_srcstate_opencode.test.js:96-98), so the grey rule
  `#srcstate .srcicon.off { color: var(--src-off); }` (dashboard.html:135; #9aa1ad in the light
  theme at :58, #6f7787 in the dark theme at :74) is the one that colours it. The title must read
  the label followed by the reason once: the reason key value names the reason alone, so the
  client name and the state word each appear exactly once.
- C5: the other four marks keep their exact class, data-src and aria-label as before the OpenCode
  entry: `data-src="ahawr-runner"` with `Claude: ok`, `data-src="hermes"` with `Hermes: ok`,
  `data-src="codex"` with `Codex: ok`, and `<span class="srcicon off" data-src="deepseek" ...>`
  with `DeepSeek: not connected` (UNCHANGED_SPANS, tests/board_srcstate_opencode.test.js:60-64,
  asserted by the test at :166-172).
- C6: the OpenCode mark never changes the layout: `#srcstate` stays `display: flex` with
  `gap: 10px` and `flex-wrap: wrap` (dashboard.html:127), every icon stays `display: inline-flex;
  width: 20px; height: 20px` (:129-130), the strip gains no text and no wrapper element, and at
  1280x800 it adds no horizontal scroll.
