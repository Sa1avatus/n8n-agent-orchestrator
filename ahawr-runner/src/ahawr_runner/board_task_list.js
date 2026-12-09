// Run task list panel of the dashboard page (flag run_task_list_panel, docs/task-list-panel.md):
// the Tasks toggle of the floating shell opens the panel with the provider-reported task rows of
// the selected run, and a run whose payload already carries rows surfaces the panel on its own
// (autoShow). dashboard.html ships this script only inside its marker block, which the
// server strips when the flag is off; open() still reads the flag itself before opening, so a
// toggle that lands mid-session never opens a stale panel. The helpers getJSON, esc, setHTML,
// L, S and isActive come from the dashboard page's own inline script.
"use strict";
(function () {
  // Bounded retry of the loading and error states (docs section 5): POLL_SECONDS s between
  // polls, MAX_POLLS polls after the first fetch; the poll stops on a final state, when the
  // panel closes, or when another run is selected.
  const POLL_SECONDS = 3;
  const MAX_POLLS = 60;
  const FLAG_KEY = "run_task_list_panel";

  let openRunId = null;
  let openingRunId = "";
  let openSessionId = "";
  let lastPayload = null;
  // Isolation guard (docs section 5): payloadRunId and payloadSessionId record which run
  // and session the lastPayload was read for, so a payload answered for another run never
  // reaches paint, even when the run was switched while its fetch was still in flight.
  let payloadRunId = "";
  let payloadSessionId = "";
  let pollCount = 0;
  let pollTimer = null;
  // Bound of the live-update path (docs section 5): no second timer — refreshing guards one
  // fetch at a time, and lastEventCount is the event count the last payload was read from,
  // so a ready panel re-reads only when the run-poll cycle delivered new event data.
  let refreshing = false;
  let lastEventCount = 0;
  // Auto-show bounds (docs section 6): one attempt per run selection (autoShownRunId), and a
  // panel the operator dismissed stays shut for that run (autoDismissedRunId).
  let autoShownRunId = "";
  let autoDismissedRunId = "";
  // Panel state machine (docs section 6): the states are open, collapsed (rows folded away,
  // the totals line and progress bar stay visible) and closed. Auto-show only reopens a closed
  // panel on a genuinely new task event or a new session; the persistent Tasks button can always
  // reopen it manually. dismissedEventCount and
  // dismissedSessionId record what the panel saw when the operator closed it, so the rule can
  // tell new data from an ordinary render cycle.
  let collapsed = false;
  let dismissedEventCount = 0;
  let dismissedSessionId = "";
  // Paint memo (T021): the header and rows markup the panel currently shows. A repaint that
  // sees the same rows but moved counters rewrites only the header container, so the rows
  // nodes of the timeline list keep their identity.
  let paintedSignature = "";
  let paintedHeader = "";
  // Focus return of the close paths: Escape and the Close button hand focus back to the
  // persistent Tasks button (or the control that triggered an automatic show), like the stats
  // popup's previousFocus
  // (board_stats_popup.js:425).
  let previousFocus = null;

  function fill(text, values) {
    return Object.entries(values).reduce(
      (out, [key, value]) => out.replaceAll("{" + key + "}", esc(value)),
      text,
    );
  }

  // The flag comes from the board's features route (GET /api/board/features): fail closed when
  // the route is unreachable or the JSON is broken, so the panel stays shut rather than guess.
  async function flagOn() {
    try {
      const answer = await getJSON("/api/board/features");
      let features;
      try {
        features = JSON.parse(answer.features_json || "{}") || {};
      } catch (e) {
        return false;
      }
      const entry = features[FLAG_KEY];
      if (entry && typeof entry.enabled === "boolean") return entry.enabled;
      const fallback = (answer.feature_defaults || {})[FLAG_KEY];
      return Boolean(fallback && fallback.enabled);
    } catch (e) {
      return false;
    }
  }

  // The endpoint answers only with the dashboard header (board_api.py _require_dashboard_header);
  // the page's getJSON sends none, so the header rides in its second argument. The session of the
  // open run rides as a query parameter: the route 404s when the run is not in that session.
  function fetchTaskList(runId, sessionId) {
    const sessionQuery = sessionId ? "?session_id=" + encodeURIComponent(sessionId) : "";
    return getJSON(
      "/api/board/runs/" + encodeURIComponent(runId) + "/task-list" + sessionQuery,
      { headers: { "X-AHAWR-Dashboard": "1" } },
    );
  }

  // The route reconciles the provider rows into one entity per task id before the payload is
  // built (_panel_task_entities, board_api.py): the `tasks` array is exactly the set the
  // completed/total counters were counted from, so the renderer prints the entities as they
  // arrive and never folds or filters them a second time.
  // Valid records for the auto-show rule (docs section 6): a ready payload that carries at
  // least one task row. Loading, empty, unsupported and error payloads carry none.
  function hasRecords(p) {
    return Boolean(p && p.state === "ready" && Array.isArray(p.tasks) && p.tasks.length);
  }

  // Progress of the header from the payload counters, rounded to whole percent. The totals the
  // route reports already leave cancelled and deleted rows out (_PANEL_UNCOUNTED_STATUSES), so
  // the ratio needs no further adjustment.
  function progressPercent(p) {
    const total = Number(p.total_count) || 0;
    if (!total) return 0;
    const completed = Math.min(Number(p.completed_count) || 0, total);
    return Math.round((completed / total) * 100);
  }

  // A row prints only the fields the payload actually carries (docs section 3). The head line
  // is the ordinal label, the ✓ mark of a completed row, the canonical status chip and the
  // provider's own word beside it when it differs; the provider's task id prints as its own
  // span, never as the ordinal (T033), so a row never reads "Task task-01". Title, description,
  // dependencies, owner, blocked reason and provenance are each a separate secondary block,
  // present only when the payload named it: no line chains fields with " · " and a missing
  // field prints nothing, never a blank span. Only status === "completed" gets the completed
  // style; an unknown status never does. The row also carries the canonical status in its
  // data-status attribute so status-only consumers can read it without parsing text, and
  // provenance (docs section 3: source_kind and source_reference) only when the record named
  // its machine-readable source.
  function rowHTML(row, taskNumber) {
    const status = row.status || "unknown";
    const completed = status === "completed";
    const extra = row.provider_fields || {};
    const head = `<span class="tl-ordinal">${fill(L("run_task_list_row_number", "Task {number}"), { number: taskNumber })}</span>`
      + (completed ? `<span class="tl-mark" aria-hidden="true">✓</span>` : "")
      + `<span class="tl-status tl-${esc(status)}">${esc(status)}</span>`
      + (row.raw_status && row.raw_status !== status ? `<span class="tl-raw">${esc(row.raw_status)}</span>` : "")
      + (row.task_id ? `<span class="tl-id">${esc(row.task_id)}</span>` : "");
    const blocks = [];
    if (row.title) blocks.push(`<div class="tl-row-title"><span class="tl-title">${esc(row.title)}</span></div>`);
    const description = row.description || extra.description || "";
    if (description) blocks.push(`<div class="tl-row-secondary"><span class="tl-desc">${esc(oneLine(description, 200))}</span></div>`);
    if (Array.isArray(row.dependencies) && row.dependencies.length) {
      blocks.push(`<div class="tl-row-secondary"><span class="tl-deps">${esc(L("run_task_list_after", "after"))} ${esc(row.dependencies.join(", "))}</span></div>`);
    }
    if (row.owner) blocks.push(`<div class="tl-row-secondary"><span class="tl-owner">${esc(L("run_task_list_owner", "owner"))} ${esc(row.owner)}</span></div>`);
    if (status === "blocked" && extra.reason) {
      const text = fill(L("run_task_list_blocked_reason", "Blocked: {reason}"), { reason: oneLine(extra.reason, 200) });
      blocks.push(`<div class="tl-row-secondary"><span class="tl-blocked">${esc(text)}</span></div>`);
    }
    // Provenance only when the record names its source (docs section 3): both fields absent,
    // no block; only one present, the other is left out rather than printed empty.
    const provenance = [row.source_kind, row.source_reference].filter(Boolean);
    if (provenance.length) blocks.push(`<div class="tl-row-secondary"><span class="tl-provenance">${esc(L("run_task_list_via", "via"))} ${esc(provenance.join(" "))}</span></div>`);
    return `<li class="tl-row${completed ? " tl-completed" : ""}" data-status="${esc(status)}"><div class="tl-row-head">${head}</div>${blocks.join("")}</li>`;
  }

  // The sync word of the panel head (T036, mockup .live): one short word per payload state,
  // never a reason sentence; the detail of the state stays in the tl-state line under the head.
  // An unknown state falls back to the ready word, the same way headerHTML falls through to the
  // counters line.
  const SYNC_KEYS = {
    ready: ["run_task_list_sync_ready", "Synced"],
    empty: ["run_task_list_sync_ready", "Synced"],
    loading: ["run_task_list_sync_loading", "Syncing…"],
    unsupported: ["run_task_list_sync_unsupported", "No task source"],
    error: ["run_task_list_sync_error", "Sync failed"],
  };

  function syncHTML(p) {
    const [key, fallback] = SYNC_KEYS[p.state] || SYNC_KEYS.ready;
    return `<span class="tl-sync tl-sync-${esc(p.state)}" aria-live="polite"><span class="tl-sync-dot" aria-hidden="true"></span>${esc(L(key, fallback))}</span>`;
  }

  // Each of the four non-ready states has its own visible text (docs section 5), never a
  // shared placeholder; the head line (mockup .task-head-row: the "Task list" title, the sync
  // word, the fold and the close button) sits above the state line in every state, so the
  // panel is titled, foldable and dismissable in any state. The header (head, totals line,
  // progress bar) and the rows are separate containers (T021): paint() can rewrite the header
  // alone when only the counters moved, leaving the <ul class="tl-rows"> node untouched.
  function headerHTML(p, runId) {
    // The fold button is the panel's accordion control (T026): aria-expanded tells assistive
    // text which way the rows are right now, and when rows exist aria-controls names the <ul>
    // the fold hides. Non-ready states have no rows node, so no aria-controls dangles.
    const foldAria = ` aria-expanded="${collapsed ? "false" : "true"}"`
      + (p.state === "ready" ? ' aria-controls="run-task-list-rows"' : "");
    const collapse = `<button type="button" class="run-task-list-collapse"${foldAria}>${esc(L(collapsed ? "run_task_list_expand" : "run_task_list_collapse", collapsed ? "Expand task list" : "Collapse task list"))}</button>`;
    const close = `<button type="button" class="run-task-list-close">${esc(L("run_task_list_close", "Close task list"))}</button>`;
    const head = `<div class="tl-head"><h2 class="tl-panel-title">${esc(L("run_task_list_title", "Task list"))}</h2>`
      + `<div class="tl-tools">${syncHTML(p)}${collapse}${close}</div></div>`;
    if (p.state === "error") {
      const text = fill(L("run_task_list_error", "Could not read the task list: {error}"), { error: p.error || "" });
      return head + `<p class="tl-state tl-error">${esc(text)}</p>`;
    }
    if (p.state === "unsupported") {
      const text = fill(L("run_task_list_unavailable", "Task list not supported by {engine}"), { engine: p.engine || "" });
      return head + `<p class="tl-state tl-unsupported">${esc(text)}</p>`;
    }
    if (p.state === "loading") {
      const text = L("run_task_list_loading", "Waiting for task events…");
      return head + `<p class="tl-state tl-loading">${esc(text)} ${esc(L("run_task_list_run", "run"))} <code>${esc(runId)}</code></p>`;
    }
    if (p.state === "empty") {
      const text = fill(L("run_task_list_empty", "No tasks reported by {provider}"), { provider: p.provider || "" });
      return head + `<p class="tl-state tl-empty">${esc(text)}</p><p class="tl-provenance">${esc(L("run_task_list_source", "source:"))} ${esc(p.engine || "")} · ${esc(L("run_task_list_run", "run"))} ${esc(runId)}</p>`;
    }
    const count = fill(L("run_task_list_completed_count", "{completed} of {total} completed"),
      { completed: p.completed_count, total: p.total_count });
    const percent = progressPercent(p);
    // The counters fill a native <progress>: the browser paints the value, so the panel markup
    // carries no inline style (T036). aria-label names the bar for assistive text.
    const bar = `<progress class="tl-progress" value="${esc(p.completed_count)}" max="${esc(p.total_count)}" aria-label="${esc(L("run_task_list_progress_label", "Task progress"))}"></progress>`;
    return `${head}<p class="tl-count">${esc(count)} · ${esc(percent)}%</p>${bar}`;
  }

  // The rows live in their own container so the header-only repaint never reaches them; the
  // fold CSS still hides the `ul` behind the collapse button. Non-ready payloads have no rows.
  function rowsHTML(p) {
    if (p.state !== "ready") return "";
    // The id is the aria-controls target of the fold button (T026); one panel, one id.
    // One <li> per entity the route put in `tasks`: rowHTML is the only row filter left.
    return `<ul class="tl-rows" id="run-task-list-rows">${(Array.isArray(p.tasks) ? p.tasks : []).map((row, index) => rowHTML(row, index + 1)).join("")}</ul>`;
  }

  function panelHTML(p, runId) {
    return `<div class="tl-header">${headerHTML(p, runId)}</div>${rowsHTML(p)}`;
  }

  function tasksButton() {
    return document.getElementById("run-task-list-toggle");
  }

  // The Tasks control lives in #run-toolbar, outside the panel that renderHead recreates.
  // It therefore remains available while the panel is closed and always reflects its state.
  function syncTasksButton() {
    const button = tasksButton();
    if (!button) return;
    const isOpen = Boolean(openRunId);
    button.setAttribute("aria-expanded", String(isOpen));
    button.setAttribute("aria-controls", "run-task-list");
    button.textContent = L("run_task_list_button_label", "Tasks");
    button.title = isOpen
      ? L("run_task_list_close", "Close task list")
      : L("run_task_list_button_label", "Tasks");
  }

  // Paints the panel from the payload it already read; renderHead recreates the panel container
  // on every poll, so this is both the update path and the hook that restores the panel after a
  // re-render. Totals and percent ride the header line (`tl-count`): when the rows the panel
  // already shows are unchanged and only the counters moved (T021), paint rewrites the header
  // container alone, so the <ul class="tl-rows"> node and its rows keep their identity.
  function paint() {
    if (!openRunId || !lastPayload || payloadRunId !== openRunId) return;
    const panel = document.getElementById("run-task-list");
    if (!panel) return;
    const headerMarkup = headerHTML(lastPayload, openRunId);
    const rowsMarkup = rowsHTML(lastPayload);
    const header = panel.querySelector(".tl-header");
    // Signature of what is on screen: state, fold and rows. A recreated container (renderHead)
    // or a changed signature rebuilds the panel; identical rows with moved counters reach only
    // the header.
    const signature = `${lastPayload.state}|${collapsed}|${rowsMarkup}`;
    // Shown first: a browser ignores a scroll offset written to a hidden container, and the one
    // renderHead recreates starts hidden. It also loses the collapse class.
    panel.hidden = false;
    panel.classList.toggle("collapsed", collapsed);
    if (!header || signature !== paintedSignature) {
      // A full rebuild replaces the scrollable content (T037), and renderHead hands over a fresh
      // container on every poll, so the offset is not read from the node: the scroll listener
      // keeps the place the operator reached (panelScroll) and it is put back here.
      // the same container still holds its own place; a recreated one holds none
      if (panel === paintedPanel) panelScroll = panel.scrollTop;
      setHTML(panel, panelHTML(lastPayload, openRunId));
      paintedSignature = signature;
      paintedPanel = panel;
      panel.scrollTop = panelScroll;
    } else if (headerMarkup !== paintedHeader) {
      setHTML(header, headerMarkup);
    }
    paintedHeader = headerMarkup;
    syncTasksButton();
  }

  // The scroll place of the panel list, per open run: a repainted or recreated container starts at
  // the top, so the place is kept here, from the scroll events of the container itself.
  let panelScroll = 0;
  let panelScrollRunId = null;
  let paintedPanel = null;

  document.addEventListener("scroll", (event) => {
    const target = event.target;
    if (!target || target.id !== "run-task-list") return;
    panelScroll = target.scrollTop;
    panelScrollRunId = openRunId;
  }, true);

  // Collapse folds the rows away but keeps the panel open: the totals line, the progress bar and
  // the fold button stay, only the <ul> and the provenance line are hidden by CSS. The state
  // itself lives in `collapsed`, so a repaint of the panel restores it (paint applies the class
  // after every setHTML).
  function setCollapsed(on) {
    collapsed = Boolean(on);
    paint();
  }

  // Focus hand-back of the user close paths (T026): Escape and the Close button return focus
  // to the run-view control that held it when the panel surfaced, so focus never sits inside a
  // hidden panel. The automatic closes from open() (run switch) and syncAfterRender keep their
  // scope and focus stays where the operator left it.
  function focusBack() {
    if (previousFocus && typeof previousFocus.focus === "function") previousFocus.focus();
    previousFocus = null;
  }

  // Close paths: the Close button inside the panel, a click outside it and Escape all call this.
  // focusBack is only reached from the user-triggered closes, never from these cleanups.
  function closePanel() {
    if (pollTimer) {
      clearTimeout(pollTimer);
      pollTimer = null;
    }
    // A panel the operator dismissed does not auto-surface again for that run; a close that
    // only cleared the rows of a run the dashboard switched to (S.sel !== openRunId) is not a
    // dismissal, so switching back to that run surfaces its panel once more. The event count
    // and session read at dismissal time feed canReopen: it reopens the panel only on a
    // genuinely new task event or a new session, not on the next render cycle.
    if (openRunId && S.sel === openRunId) {
      autoDismissedRunId = openRunId;
      dismissedEventCount = Number(lastEventCount) || 0;
      dismissedSessionId = payloadSessionId;
    }
    collapsed = false;
    openRunId = null;
    openSessionId = "";
    lastPayload = null;
    payloadRunId = "";
    payloadSessionId = "";
    paintedSignature = "";
    paintedHeader = "";
    pollCount = 0;
    refreshing = false;
    lastEventCount = 0;
    const panel = document.getElementById("run-task-list");
    if (panel) panel.hidden = true;
    syncTasksButton();
  }

  function schedulePoll(runId) {
    if (pollTimer || pollCount >= MAX_POLLS) return;
    pollCount += 1;
    pollTimer = setTimeout(() => {
      pollTimer = null;
      load(runId);
    }, POLL_SECONDS * 1000);
  }

  // Live task data rides the dashboard's own run-poll cycle (poll() -> render() ->
  // syncAfterRender, dashboard.html:1064): no second timer of the panel. The exits are the
  // run no longer being live, no new events in this cycle, a fetch already in flight and the
  // panel being closed. A ready panel with no new event data is left alone, so the totals line
  // follows the payload; loading and error keep the bounded retry above.
  function refreshOnCycle() {
    if (!openRunId || refreshing) return;
    const state = lastPayload && lastPayload.state;
    if (state !== "ready") return;
    if (lastPayload.final) return; // the final payload is the last one: nothing to re-read
    if (!isActive(S.run)) return; // the run is finished: no task row can change anymore
    if (Number(S.next) === lastEventCount) return; // this cycle delivered no new events
    // New task events make the folded rows worth reading again: expand before re-fetching.
    if (collapsed) setCollapsed(false);
    load(openRunId);
  }

  async function load(runId) {
    if (!openRunId || openRunId !== runId) return; // the panel moved to another run: nothing to read
    refreshing = true;
    try {
      const payload = await fetchTaskList(runId, openSessionId);
      // Isolation: a stale answer from a run the panel left while the fetch was in flight,
      // or an answer whose run_id or session_id is not the open run's, is never painted.
      // shortcut: the session_id is compared only when the dashboard knows the open run's
      // session; upgrade if S.run ever always carries a session_id.
      if (openRunId !== runId || String(payload.run_id || runId) !== runId) {
        refreshing = false;
        return;
      }
      if (openSessionId && String(payload.session_id || openSessionId) !== openSessionId) {
        refreshing = false;
        return;
      }
      payloadRunId = String(payload.run_id || runId);
      payloadSessionId = String(payload.session_id || openSessionId);
      lastPayload = payload;
    } catch (e) {
      if (openRunId !== runId) return;
      // A failing read or a missing answer is the error state with its reason (docs section 5),
      // retried until the poll bound is exhausted, never silently swallowed.
      payloadRunId = runId;
      payloadSessionId = openSessionId;
      lastPayload = { state: "error", error: String(e && e.message ? e.message : e), run_id: runId };
    }
    lastEventCount = Number(S.next) || 0;
    refreshing = false;
    paint();
    // The poll stops on a final payload (docs section 5): a finished run's rows cannot
    // change any more, so the saved payload is painted as it is and nothing is re-fetched.
    if ((lastPayload.state === "loading" || lastPayload.state === "error") && !lastPayload.final) {
      schedulePoll(runId);
    }
  }

  // The single reopen rule of the state machine (docs section 6): a closed panel comes back
  // only when there is something new to read, never on an ordinary render cycle. A run the
  // panel has not tried yet is eligible once; a dismissed run reopens only on a genuinely new
  // task event (the run-poll event count moved past the count seen at dismissal) or on a new
  // session for the same run.
  function canReopen(runId) {
    if (!runId || runId === openRunId) return false;
    if (runId !== autoDismissedRunId) return runId !== autoShownRunId;
    const session = String((S.run && S.run.run_id === runId && S.run.session_id) || "");
    if (session && session !== dismissedSessionId) return true;
    return Number(S.next) > dismissedEventCount;
  }

  // Auto-show (docs section 6): a closed panel surfaces on its own when the feature flag is on
  // and the selected run's payload answers with task rows, gated by canReopen. A payload
  // without rows closes the panel again right away, so loading, empty, unsupported and error
  // never appear unasked; the flag check and the fetch itself both live in open(), so only the
  // attempts are bounded here: one per run selection, then one per new event or new session.
  async function autoShow() {
    const runId = S.sel;
    if (!runId || openingRunId === runId || !canReopen(runId)) return;
    // Automatic display has no direct click target, so later close paths return focus to the
    // persistent Tasks control rather than an unrelated element that happened to be active.
    previousFocus = tasksButton() || document.activeElement || null;
    autoShownRunId = runId;
    await open(runId);
    if (openRunId === runId && !hasRecords(lastPayload)) closePanel();
  }

  async function open(expectedRunId) {
    // Capture the selected run before awaiting the feature flag: a slow flag read must not open
    // the task list for a different run selected in the meantime.
    const runId = expectedRunId || S.sel;
    if (!runId || runId === openRunId || openingRunId === runId) return;
    openingRunId = runId;
    try {
      // Acceptance: the flag is read before the panel opens, and rows are fetched only for the
      // run the dashboard still shows after the flag check completes.
      if (!(await flagOn()) || S.sel !== runId) return;
      // Run switch: the rows of the previous run are cleared before the new fetch starts, so
      // no task data from the old run is visible while the new request is in flight.
      closePanel();
      openRunId = runId;
      if (panelScrollRunId !== runId) panelScroll = 0;
      openSessionId = String((S.run && S.run.run_id === runId && S.run.session_id) || "");
      syncTasksButton();
      await load(runId);
    } finally {
      if (openingRunId === runId) openingRunId = "";
    }
  }

  document.addEventListener("click", (event) => {
    const target = event.target;
    if (!(target instanceof Element)) return;
    if (target.closest("#run-task-list-toggle")) {
      if (openRunId) {
        closePanel();
      } else {
        previousFocus = tasksButton();
        open();
      }
      return;
    }
    if (target.closest(".run-task-list-collapse")) {
      // The fold button lives inside the panel, so it never reaches the click-outside branch;
      // collapsing keeps the panel open: rows hide, the totals line and progress stay painted.
      if (openRunId) setCollapsed(!collapsed);
    } else if (target.closest(".run-task-list-close")) {
      // The Close button sits inside the panel: without the focus hand-back the focus would
      // stay on a control that just became hidden (T026).
      closePanel();
      focusBack();
    } else if (openRunId && !target.closest(".run-task-list-panel")) {
      // click-outside close: rows and controls inside the panel never reach this branch;
      // the focus naturally lands on the control the click hit, so no hand-back here.
      closePanel();
    }
  });

  // Escape closes the open panel, the same way the stats popup does, and hands the focus back
  // to the run-view control the panel surfaced from (T026); the listener only acts while the
  // panel is open, so other Esc handlers on the page keep their scope.
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && openRunId) {
      closePanel();
      focusBack();
    }
  });

  // render() rebuilds #head (and with it the hidden panel container): the hook
  // re-shows an open panel from its last payload, closes it when another run took over, and
  // drives the live task refresh off that same cycle instead of a timer of the panel's own. A
  // closed panel is auto-shown for the selected run when its records are valid (autoShow).
  window.RunTaskListPanel = {
    syncAfterRender: () => {
      restoreShellPosition();
      if (openRunId && S.sel !== openRunId) closePanel();
      else if (openRunId) {
        paint();
        refreshOnCycle();
      } else if (S.sel) {
        autoShow();
      }
    },
    close: closePanel,
  };
  syncTasksButton();

  // Drag (left button held on the panel head): the shell goes where the operator drops it, so it
  // never has to cover the run. The place is kept in localStorage and clamped to the window.
  const POSITION_KEY = "ahawr-task-list-position";
  const DRAG_MARGIN_PX = 8;
  const DRAG_SKIP = "button, input, a, select, textarea";

  function shellEl() { return document.querySelector(".run-task-list-shell"); }

  // The shell is rebuilt with #head on every poll cycle, so the place lives here, not on the node,
  // and every move looks the current node up again.
  let placed = null;
  let dragging = false;
  let dragWidth = 0;
  // Ends the drag in progress: a pointer released outside the window never reports its pointerup,
  // so the listeners of the old drag would stay and fight the next one.
  let endDrag = null;
  // The panel is opaque while the operator works in it and see-through otherwise (CSS .tl-active).
  let panelActive = false;

  function placeShell(shell, left, top) {
    const maxLeft = Math.max(DRAG_MARGIN_PX, window.innerWidth - shell.offsetWidth - DRAG_MARGIN_PX);
    const maxTop = Math.max(DRAG_MARGIN_PX, window.innerHeight - 48);
    placed = {
      left: Math.min(Math.max(DRAG_MARGIN_PX, left), maxLeft),
      top: Math.min(Math.max(DRAG_MARGIN_PX, top), maxTop),
    };
    applyPlace(shell);
  }

  function applyPlace(shell) {
    shell.style.right = "auto";
    shell.style.bottom = "auto";
    if (dragWidth) shell.style.width = dragWidth + "px";  // the width stays while left/right change
    shell.classList.toggle("tl-dragging", dragging);
    shell.classList.toggle("tl-active", panelActive);
    shell.style.left = placed.left + "px";
    shell.style.top = placed.top + "px";
    // an ancestor with backdrop-filter (Glass Modern) or transform becomes the containing block of
    // a fixed shell: the offset it adds is measured once and taken out, so the shell lands under
    // the pointer in either case
    const box = shell.getBoundingClientRect();
    const dx = placed.left - box.left;
    const dy = placed.top - box.top;
    if (Math.abs(dx) > 0.5) shell.style.left = placed.left + dx + "px";
    if (Math.abs(dy) > 0.5) shell.style.top = placed.top + dy + "px";
  }

  // renderHead writes the shell into #head, whose backdrop-filter makes it the containing block of
  // the fixed shell: the panel is clipped by the page frame, cannot leave it, and the timeline
  // paints over it. The shell is moved to <body> after every render, and the copy a former render
  // left there is dropped, so one shell exists and it belongs to the viewport.
  function adoptShell() {
    const body = document.body;
    if (!body || typeof document.querySelectorAll !== "function") return;
    const shells = Array.from(document.querySelectorAll(".run-task-list-shell"));
    const fresh = shells.find((shell) => shell.parentNode !== body);
    if (!fresh) return;
    for (const shell of shells) if (shell !== fresh) shell.remove();
    body.appendChild(fresh);
  }

  function restoreShellPosition() {
    adoptShell();
    const shell = shellEl();
    if (!shell) return;
    shell.classList.toggle("tl-active", panelActive);
    if (!placed) {
      let saved = null;
      try { saved = JSON.parse(localStorage.getItem(POSITION_KEY) || "null"); } catch (e) { saved = null; }
      if (saved && Number.isFinite(saved.left) && Number.isFinite(saved.top)) placeShell(shell, saved.left, saved.top);
      return;
    }
    applyPlace(shell);
  }

  function startDrag(event) {
    const shell = shellEl();
    if (event.button !== 0 || !shell || !event.target.closest(".tl-head") || event.target.closest(DRAG_SKIP)) return;
    if (endDrag) endDrag();
    const box = shell.getBoundingClientRect();
    const offsetX = event.clientX - box.left;
    const offsetY = event.clientY - box.top;
    event.preventDefault();
    dragging = true;
    dragWidth = box.width;
    placeShell(shell, box.left, box.top);
    const move = (e) => {
      if (e.buttons === 0) { stop(); return; }  // the button was released outside the window
      const current = shellEl();
      if (current) placeShell(current, e.clientX - offsetX, e.clientY - offsetY);
    };
    const stop = () => {
      document.removeEventListener("pointermove", move);
      document.removeEventListener("pointerup", stop);
      document.removeEventListener("pointercancel", stop);
      window.removeEventListener("blur", stop);
      endDrag = null;
      dragging = false;
      const current = shellEl();
      if (current) applyPlace(current);
      try { localStorage.setItem(POSITION_KEY, JSON.stringify(placed)); } catch (e) { /* the place is not kept */ }
    };
    document.addEventListener("pointermove", move);
    document.addEventListener("pointerup", stop);
    document.addEventListener("pointercancel", stop);
    window.addEventListener("blur", stop);
    endDrag = stop;
  }

  document.addEventListener("pointerdown", startDrag);
  // The panel is active from a press or a focus inside it, until a press or a focus lands outside.
  function setPanelActive(on) {
    panelActive = on;
    const shell = shellEl();
    if (shell) shell.classList.toggle("tl-active", on);
  }
  function insideShell(event) {
    const target = event && event.target;
    return Boolean(target && typeof target.closest === "function" && target.closest(".run-task-list-shell"));
  }
  document.addEventListener("pointerdown", (event) => setPanelActive(insideShell(event)), true);
  document.addEventListener("focusin", (event) => setPanelActive(insideShell(event)));
  window.addEventListener("resize", () => {
    const shell = shellEl();
    if (!shell || !placed) return;
    placeShell(shell, placed.left, placed.top);
  });
  restoreShellPosition();
})();
