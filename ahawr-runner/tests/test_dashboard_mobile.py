from __future__ import annotations

import json
import re
from pathlib import Path

import httpx
import pytest
from starlette.testclient import TestClient

from ahawr_runner.dashboard import DashboardSettings, create_dashboard_app

SOURCE = Path(__file__).resolve().parents[1] / "src" / "ahawr_runner"
DASHBOARD = SOURCE / "dashboard.html"
LOGIN = SOURCE / "dashboard_login.html"

Rule = tuple[str, str, str]  # (media query or "", selector list, declarations)
MOBILE_RULES_MIN = 20
MOBILE_WIDTH_MAX_PX = 430
WIDTH_PX = re.compile(r"(?<![-\w])width:\s*(\d+)px")


@pytest.fixture
def dashboard_html() -> str:
    return DASHBOARD.read_text(encoding="utf-8")


@pytest.fixture
def login_html() -> str:
    return LOGIN.read_text(encoding="utf-8")


def _style(html: str) -> str:
    start = html.index("<style>") + len("<style>")
    css = html[start : html.index("</style>")]
    return re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)


def _early_script(html: str) -> str:
    return html[: html.index("<style>")]


def _close_brace(css: str, open_at: int) -> int:
    depth = 0
    for i in range(open_at, len(css)):
        if css[i] == "{":
            depth += 1
        elif css[i] == "}":
            depth -= 1
            if depth == 0:
                return i
    raise ValueError("unbalanced braces in the style block")


def _css_rules(css: str, media: str = "") -> list[Rule]:
    rules: list[Rule] = []
    pos = 0
    while (open_at := css.find("{", pos)) != -1:
        prelude = css[pos:open_at].strip()
        close_at = _close_brace(css, open_at)
        body = css[open_at + 1 : close_at]
        if prelude.startswith("@media"):
            rules += _css_rules(body, prelude)
        else:
            rules.append((media, prelude, body))
        pos = close_at + 1
    return rules


def _mobile_rules(css: str) -> list[Rule]:
    return [r for r in _css_rules(css) if "view-mobile" in r[1] or ":not(.view-desktop)" in r[1]]


def _bodies(rules: list[Rule], *selectors: str) -> list[str]:
    wanted = set(selectors)
    return [body for _, sel, body in rules if wanted & {s.strip() for s in sel.split(",")}]


def test_dashboard_has_viewport_meta(dashboard_html: str) -> None:
    assert '<meta name="viewport" content="width=device-width, initial-scale=1">' in dashboard_html


def test_dashboard_view_script_runs_before_first_style(dashboard_html: str) -> None:
    script_at = dashboard_html.index('"ahawr-dashboard-view"')
    assert dashboard_html.index("<script>") < script_at < dashboard_html.index("<style>")


def test_dashboard_view_localstorage_access_is_in_try_catch(dashboard_html: str) -> None:
    head = _early_script(dashboard_html)
    calls = list(re.finditer(r"localStorage\.(?:get|set|remove)Item\(", head))
    assert calls
    for call in calls:
        before = head[: call.start()]
        assert before.rfind("try {") > before.rfind("catch ("), f"outside try at {call.start()}"
        assert "catch (" in head[call.start() :]


def test_dashboard_view_switch_cycles_auto_mobile_desktop(dashboard_html: str) -> None:
    start = dashboard_html.index('const names = ["auto", "mobile", "desktop"];')
    switch = dashboard_html[start : start + 600]
    for name in ("auto", "mobile", "desktop"):
        assert f'"{name}"' in switch
    assert "% 3]" in switch
    assert "window.ahawrView.set(cur)" in switch


def test_dashboard_view_listens_for_media_changes(dashboard_html: str) -> None:
    head = _early_script(dashboard_html)
    assert 'matchMedia("(max-width: 760px)")' in head
    assert 'narrow.addEventListener("change"' in head
    assert 'coarse.addEventListener("change"' in head


def test_dashboard_coarse_pointer_rule(dashboard_html: str) -> None:
    assert any("(pointer: coarse)" in media for media, _, _ in _css_rules(_style(dashboard_html)))


def test_dashboard_430px_rule(dashboard_html: str) -> None:
    rules = _css_rules(_style(dashboard_html))
    assert any("(max-width: 430px)" in media for media, _, _ in rules)


def test_dashboard_mobile_touch_targets_are_44px(dashboard_html: str) -> None:
    mobile = _mobile_rules(_style(dashboard_html))
    assert len(mobile) >= MOBILE_RULES_MIN
    for scope in ("html.view-mobile", "html:not(.view-desktop)"):
        bodies = _bodies(mobile, f"{scope} button", f"{scope} select")
        assert any("min-height: 44px" in body for body in bodies), scope


def test_dashboard_mobile_pre_and_code_scroll_horizontally(dashboard_html: str) -> None:
    mobile = _mobile_rules(_style(dashboard_html))
    for tag in ("pre", "code"):
        bodies = _bodies(mobile, f"html.view-mobile {tag}", f"html:not(.view-desktop) {tag}")
        assert any("overflow-x: auto" in body for body in bodies), tag


def test_dashboard_mobile_timeline_panel_is_full_screen(dashboard_html: str) -> None:
    mobile = _mobile_rules(_style(dashboard_html))
    panel = _bodies(
        mobile,
        "html.view-mobile #run-timeline.mpanel-open",
        "html:not(.view-desktop) #run-timeline.mpanel-open",
    )
    assert len(panel) == 2
    for body in panel:
        assert "position: fixed" in body
        assert "inset: 0" in body


def test_dashboard_mobile_panel_has_back_button(dashboard_html: str) -> None:
    mobile = _mobile_rules(_style(dashboard_html))
    shown = _bodies(
        mobile,
        "html.view-mobile #run-timeline.mpanel-open + .ov-back",
        "html:not(.view-desktop) #run-timeline.mpanel-open + .ov-back",
    )
    assert len(shown) == 2
    assert all("display: block" in body for body in shown)
    assert '<button class="ov-back" type="button">Back</button>' in dashboard_html
    assert '$(".ov-back").onclick' in dashboard_html


def test_dashboard_stop_run_asks_for_confirmation(dashboard_html: str) -> None:
    start = dashboard_html.index("async function stopRun(id)")
    body = dashboard_html[start : dashboard_html.index("\n}\n", start)]
    assert body.index("confirm(") < body.index("fetch(")
    assert "stopRun(b.dataset.stop)" in dashboard_html


def test_dashboard_mobile_rules_have_no_fixed_width_over_430px(dashboard_html: str) -> None:
    mobile = _mobile_rules(_style(dashboard_html))
    assert len(mobile) >= MOBILE_RULES_MIN
    too_wide = [
        (selector, int(px))
        for _, selector, body in mobile
        for px in WIDTH_PX.findall(body)
        if int(px) > MOBILE_WIDTH_MAX_PX
    ]
    assert not too_wide


def test_login_has_viewport_meta(login_html: str) -> None:
    assert '<meta name="viewport" content="width=device-width, initial-scale=1">' in login_html


def test_login_touch_targets_are_44px(login_html: str) -> None:
    rules = _css_rules(_style(login_html))
    for selector in ("input", "button"):
        assert any("min-height: 44px" in body for body in _bodies(rules, selector)), selector


def test_manifest_is_standalone_and_starts_at_the_dashboard() -> None:
    manifest = json.loads((SOURCE / "dashboard_manifest.json").read_text(encoding="utf-8"))
    assert manifest["start_url"] == "/"
    assert manifest["display"] == "standalone"
    assert {"name", "short_name", "background_color", "theme_color"} <= manifest.keys()


def test_manifest_and_icon_are_linked_from_the_head(dashboard_html: str) -> None:
    assert '<link rel="manifest" href="/manifest.json">' in dashboard_html
    assert '<link rel="icon" href="/icon.svg" type="image/svg+xml">' in dashboard_html


def test_dashboard_registers_no_service_worker(dashboard_html: str) -> None:
    assert "serviceWorker" not in dashboard_html


def test_manifest_and_icon_answer_without_auth() -> None:
    app = create_dashboard_app(
        DashboardSettings(), transport=httpx.MockTransport(lambda _request: httpx.Response(503))
    )
    with TestClient(app, base_url="http://localhost", follow_redirects=False) as client:
        manifest = client.get("/manifest.json")
        icon = client.get("/icon.svg")
    assert manifest.status_code == 200
    assert manifest.json()["start_url"] == "/"
    assert icon.status_code == 200
    assert icon.headers["content-type"] == "image/svg+xml"


def test_dashboard_phone_hides_the_runs_column_on_the_board_and_guards_tabs(
    dashboard_html: str,
) -> None:
    assert 'document.documentElement.dataset.pane = name;' in dashboard_html
    rules = _css_rules(_style(dashboard_html))
    hiding = [
        sel for _, sel, body in rules if "display: none" in body and 'data-pane="board"' in sel
    ]
    assert len(hiding) == 2 and all("#side" in sel for sel in hiding)


def test_board_page_scrolls_as_one_page_on_a_phone() -> None:
    css = (DASHBOARD.parent / "board.css").read_text(encoding="utf-8")
    rule = "#board:not(.provopen):not(.bd-mission) #boardviewbody { flex: none; overflow: visible"
    assert rule + "; }" in css


def test_kanban_keeps_two_status_columns_per_row_on_a_phone() -> None:
    css = (DASHBOARD.parent / "board.css").read_text(encoding="utf-8")
    assert "@media (max-width: 520px) { #boardviewbody .kb { grid-template-columns: repeat(2" in css
    assert "#boardviewbody .kb { grid-template-columns: 1fr; }" not in css


RUN_GLASS_IDS = (
    "run-toolbar",
    "run-timeline",
    "run-ledger",
    "run-inspector",
    "run-stop",
    "run-export",
)


def _open_tag(html: str, element_id: str) -> str:
    """The opening tag of the element with this id, taken from the markup itself."""
    start = html.index(f'id="{element_id}"')
    tag_start = html.rindex("<", 0, start)
    return html[tag_start : html.index(">", start) + 1]


def test_run_view_links_board_css_and_marks_its_containers_glass(dashboard_html: str) -> None:
    """The Run page loads board.css and hands every run container the glass class: the toolbar,
    the timeline, the ledger, the inspector, the stop button and the export links."""
    assert '<link rel="stylesheet" href="/static/board.css">' in dashboard_html
    for element_id in RUN_GLASS_IDS:
        tag = _open_tag(dashboard_html, element_id)
        assert "glass" in tag, f"the <{element_id}> tag lost its glass class: {tag}"


def test_board_css_styles_every_run_container_as_glass() -> None:
    """Each run container has its own #run-* rule in board.css backed by a --glass token, and the
    metrics chips take the same surface."""
    css = (DASHBOARD.parent / "board.css").read_text(encoding="utf-8")
    for selector in (f"#{element_id}" for element_id in RUN_GLASS_IDS):
        open_at = css.index(selector + " {")
        rule = css[open_at : css.index("}", open_at) + 1]
        assert "var(--glass" in rule, f"{selector} styled without a glass token: {rule}"
    assert ".stat { border: 1px solid var(--glass-border)" in css


def test_glass_css_restyles_the_run_region_with_tokens() -> None:
    """Section 11 of glass.css restyles the Run header, nav band, metrics plate, timeline,
    ledger and inspector from tokens: every selector the Run markup and JS already emit is
    still styled there, no rule in the section sets a width, and only the nav and metrics
    plates blur while the log plates stay explicit no-blur."""
    glass_css = (DASHBOARD.parent / "glass.css").read_text(encoding="utf-8")
    marker = "/* 11. Run page region (T040)"
    assert marker in glass_css, "glass.css carries no Run page section"
    section = glass_css[glass_css.index(marker):]
    for selector in (
        "#run-toolbar", "#head", "#head .meta", ".stats", ".stats .stat",
        "#run-timeline", "#run-ledger", "#run-ledger .row", "#run-ledger .steprow",
        "#run-inspector", "#run-inspector .ih", "#run-inspector .kv",
    ):
        assert selector in section, f"the Run section has no rule for {selector}: {section[:200]}"
    code_free = re.sub(r"/\*.*?\*/", "", section, flags=re.DOTALL)
    literal = re.compile(r"#[0-9a-fA-F]{3,8}\b|rgba?\(|\d+px")
    assert not literal.search(code_free), "the Run section carries a size or colour literal"
    assert "width:" not in code_free, "the Run section changes a column width"
    blurred = re.findall(r"backdrop-filter: var\(--glass-blur-(\w+)\)", code_free)
    assert blurred.count("sm") == 2, f"only the nav and metrics plates may blur: {blurred}"
    assert blurred.count("none") == 5, f"the log plates must be explicit no-blur: {blurred}"


CONTROL_GLASS_SELECTORS = (
    "#controlpane .ct-strip {",
    "#controlpane .ct-st {",
    "#controlpane .ct-buttons button {",
    "#controlpane .ct-confirm {",
    "#controlpane button[data-refresh] {",
)


def test_board_css_styles_the_control_panels_as_glass() -> None:
    """The Control tab panels are glass-backed in board.css: the status strip, the status pills,
    the ops buttons, the confirm panel and the refresh button. The status pills keep their state
    colours through the shared ok/warn/bad backgrounds, and the real actions keep their
    data-action / data-confirm / data-cancel / data-refresh selectors and their i18n labels."""
    css = (DASHBOARD.parent / "board.css").read_text(encoding="utf-8")
    js = (DASHBOARD.parent / "board_control.js").read_text(encoding="utf-8")
    view = (DASHBOARD.parent / "board_control_view.js").read_text(encoding="utf-8")
    for selector in CONTROL_GLASS_SELECTORS:
        open_at = css.index(selector)
        rule = css[open_at : css.index("}", open_at) + 1]
        assert "var(--glass" in rule, f"{selector} styled without a glass token: {rule}"
    for state in ("#controlpane .ct-st.ok", "#controlpane .ct-st.error"):
        open_at = css.index(state)
        assert "background: var(--" in css[open_at : css.index("}", open_at) + 1]
    for action in ("data-action", "data-confirm", "data-cancel", "data-refresh"):
        assert action in js, f"the Control action selector {action} is gone from the markup"
    for key in (
        "control.button_resume",
        "control.button_stop_mission",
        "control.button_restart_queue",
    ):
        assert key in view, f"the Control label key {key} lost its i18n label"


def test_glass_css_states_of_providers_and_control_views_use_token_pairs() -> None:
    """Section 12 of glass.css (T042) carries the state pairs of the Providers page and the
    Control tab: the status pills, the confirm popover, the preview well, the danger button,
    the bad paragraph and every disabled control resolve through --glass-* tokens. Every
    selector names a class the Providers JS and the Control view already emit, no rule in the
    section sets a width or a literal colour, and error, disabled and success tints are three
    distinct tokens, so the three states stay visibly separate in every theme."""
    glass_css = (DASHBOARD.parent / "glass.css").read_text(encoding="utf-8")
    marker = "/* 12. Providers and Control view states (T042)"
    assert marker in glass_css, "glass.css carries no Providers and Control section"
    section = glass_css[glass_css.index(marker):]
    for selector in (
        ".bvprov-pill", ".bvprov-pill.off", ".bvprov > p.bad", ".bvprov .bvprov-engine-note",
        ".bvprov button.danger", ".bvprov .bvprov-item.on", ".bvprov button:disabled",
        ".bvprov input:disabled", "#controlpane .ct-st.ok", "#controlpane .ct-st.error",
        "#controlpane .ct-confirm", "#controlpane .ct-preview",
        "#controlpane .ct-buttons button:disabled",
    ):
        assert selector in section, f"the section has no rule for {selector}: {section[:200]}"
    for token in (
        "--glass-error-bg", "--glass-error-text", "--glass-success-bg",
        "--glass-success-text", "--glass-disabled-bg", "--glass-disabled-text",
    ):
        assert token in section, f"the state pair {token} is not read in the section"
    code_free = re.sub(r"/\*.*?\*/", "", section, flags=re.DOTALL)
    literal = re.compile(r"#[0-9a-fA-F]{3,8}\b|rgba?\(|\d+px")
    assert not literal.search(code_free), "the Providers section carries a size or colour literal"
    assert "width:" not in code_free, "the Providers section changes a width"
    control_css = (DASHBOARD.parent / "board_control.css").read_text(encoding="utf-8")
    assert "opacity: 0.6" not in control_css, "the disabled Control button is still faded"
    for state in (".ct-st.ok", ".ct-st.error", ".ct-st.off", ".ct-st.failed", ".ct-st.done"):
        open_at = control_css.index(state)
        rule = control_css[open_at : control_css.index("}", open_at) + 1]
        assert "var(--glass" in rule, f"{state} ink is not a glass token: {rule}"


MISSIONS_CARD_SELECTORS = (
    "#boardviewbody .kcard {",
    "#boardviewbody .pr {",
    "#boardviewbody .ln-note {",
    "#boardviewbody .bl {",
    "#boardviewbody .spr-task {",
    "#boardviewbody .gridwrap { background",
)


def test_board_css_glass_surfaces_of_missions_view_cards() -> None:
    """The Missions view cards (kanban, projects, lanes, sprint, grid) share the glass surface,
    border and radius tokens instead of their own duplicated rules, and the kanban card buttons
    keep the small glass-text-xs size so queued cards can still be dragged onto."""
    css = (DASHBOARD.parent / "board.css").read_text(encoding="utf-8")
    for selector in MISSIONS_CARD_SELECTORS:
        open_at = css.index(selector)
        rule = css[open_at : css.index("}", open_at) + 1]
        assert "var(--glass" in rule, f"{selector} styled without a glass token: {rule}"
    assert "#boardviewbody .kcard > button { float: right; font-size: var(--glass-text-xs)" in css
    assert "#boardviewbody .kcard .qact { font-size: var(--glass-text-xs)" in css


MISSIONS_VIEW_GLASS_SELECTORS = (
    "#boardviewbody .kb { gap: var(--glass-gap)",
    "#boardviewbody .pr > .prh {",
    "#boardviewbody .pr .pill {",
    "#boardviewbody .kb .kcol {",
    "#boardviewbody .kcard { box-shadow",
    "#boardviewbody .lane:not(.hd) > div:not(.lh) {",
    "#boardviewbody .spr > .col {",
    "#boardviewbody .spr .kp {",
    "#boardviewbody .gridwrap { box-shadow",
    "#boardviewbody table.g th { border-bottom",
    "#boardviewbody .bv-note { background",
)


def test_board_css_glass_regions_of_missions_views() -> None:
    """Each of the five missions views (Projects, Kanban, Lanes, Sprint, Grid) carries at least one
    glass-token rule: the frames, the badges, the card lift and the note plate. The grid and the
    narrow-screen lanes keep their overflow rule, and the view action controls (the project arrow,
    the board buttons) stay in the sheet."""
    css = (DASHBOARD.parent / "board.css").read_text(encoding="utf-8")
    for selector in MISSIONS_VIEW_GLASS_SELECTORS:
        open_at = css.index(selector)
        rule = css[open_at : css.index("}", open_at) + 1]
        assert "var(--glass" in rule, f"{selector} styled without a glass token: {rule}"
    assert "#boardviewbody .gridwrap { overflow-x: auto; }" in css
    assert (
        "#boardviewbody .lane { grid-template-columns: 110px repeat(5, minmax(110px, 1fr)); "
        "overflow-x: auto; }" in css
    )
    for control in ("#boardviewbody .arr {", "#boardviewbody button {"):
        assert control in css, f"{control} action control rule is gone from the sheet"


GUARD_GLASS_SELECTORS = (
    "#guardstrip {",
    "#guardstrip .g {",
    "#guardspane {",
    "#guardspane .gt-card {",
    "#guardspane .gt-head {",
    "#guardspane .gt-loading {",
    "#guardspane .gt-side {",
    "#guardspane .gt-block {",
    "#guardspane .gt-views button",
    "#guardspane .gt-lane {",
    "#guardspane .gt-track {",
    "#guardspane .gt-strip i {",
    "#guardspane .gt-node rect {",
    "#guardspane .gt-wire {",
)

GUARD_STATE_KEYS = ('"guards.off"', '"guards.none"', '"guards.tab.error"')


def test_guard_screens_use_glass_surfaces_and_visible_state_text() -> None:
    """The Guards strip and the Guards tab (Detail, Cards, Flow, Timelines) take their surfaces,
    borders and radii from the shared --glass tokens in board.css, the state text (guards.off,
    guards.none, guards.tab.error) exists in both board i18n files, and the strip tag and the pane
    carry the glass classes."""
    css = (DASHBOARD.parent / "board.css").read_text(encoding="utf-8")
    for selector in GUARD_GLASS_SELECTORS:
        open_at = css.index(selector)
        rule = css[open_at : css.index("}", open_at) + 1]
        assert "var(--glass" in rule, f"{selector} styled without a glass token: {rule}"
    # the ok/warning/error tints are restated with the #guardspane prefix, so the glass base does
    # not flatten the status dots, the lane dots or the flow node outlines
    state_selectors = (
        "#guardspane .gt-strip i.ok",
        "#guardspane .gt-node.ok rect",
        "#guardspane .gt-node.error rect",
    )
    for state in state_selectors:
        open_at = css.index(state)
        assert "var(--" in css[open_at : css.index("}", open_at) + 1], state
    for lang in ("en", "ru"):
        strings = (SOURCE / f"board_i18n_{lang}.json").read_text(encoding="utf-8")
        for key in GUARD_STATE_KEYS:
            assert key in strings, f"the Guards state key {key} is missing from {lang}"


def test_guard_markup_carries_glass_classes_without_new_inline_blocks(dashboard_html: str) -> None:
    """The Guards markup gets its glass from the class on the strip and the pane, not from a new
    inline <style> or <script>: the strip keeps its geometry inline and its surface in board.css,
    and the Guards code is still loaded as /static/board_guards.css and board_guards.js."""
    assert '<div id="guardstrip" class="glass-strong">' in dashboard_html
    assert 'pane.className = "glass"' in dashboard_html
    assert 'class="gt-head gt-loading"' in dashboard_html
    body = _bodies(_css_rules(_style(dashboard_html)), "#guardstrip")[0]
    assert "flex: none" in body and "var(--panel)" not in body and "var(--line)" not in body
    inline_css = "".join(re.findall(r"<style>(.*?)</style>", dashboard_html, flags=re.DOTALL))
    assert "guardspane" not in inline_css, "the Guards pane is styled in an inline style block"
    start = dashboard_html.index("async function enableGuardsTab()")
    tab_code = dashboard_html[start : start + 700]
    assert "<style" not in tab_code and "<script" not in tab_code
    assert 'css.href = "/static/board_guards.css"' in dashboard_html
    assert 'loadScript("/static/board_guards.js")' in dashboard_html


GUARD_VIEW_GLASS_SELECTORS = (
    ("board.css", "#guardspane .gt-split {"),
    ("board.css", "#guardspane .gt-grid {"),
    ("board.css", "#guardspane .gt-flow {"),
    ("board.css", "#guardspane .gt-lname {"),
    ("glass.css", "#guardspane .gt-item {"),
    ("glass.css", "#guardspane .gt-item.on {"),
    ("glass.css", "#guardspane .gt-views button:focus-visible"),
    ("glass.css", "#guardspane .gt-loading, #guardspane .gt-head:not(:has(b)):not(.gt-loading) {"),
)

GUARD_VIEW_CONTAINER_CLASSES = (
    "gt-split", "gt-grid", "gt-flow", "gt-windows", "gt-item", "gt-head",
)


def test_guard_view_containers_take_glass_and_the_tabs_wrap_instead_of_clipping() -> None:
    """T043: the containers of the four Guards views (Detail .gt-split, Cards .gt-grid, Flow
    .gt-flow, Timelines .gt-windows with its .gt-lane rows), the Detail list rows and the loading /
    empty / load-error lines all reference a shared --glass token. No selector is renamed: every
    class checked here is still painted by board_guards.js, and no rule adds a width to the tab row,
    so the tab labels stay visible at 320-420px."""
    sheets = {
        name: (SOURCE / name).read_text(encoding="utf-8")
        for name in ("board.css", "glass.css", "board_guards.js")
    }
    for name, selector in GUARD_VIEW_GLASS_SELECTORS:
        css = sheets[name]
        open_at = css.index(selector)
        rule = css[open_at : css.index("}", open_at) + 1]
        assert "var(--glass" in rule, f"{selector} styled without a glass token: {rule}"
    wrap_rule = "#guardspane .gt-views, #guardspane .gt-windows { flex-wrap: wrap; }"
    assert wrap_rule in sheets["board.css"], "the tab row does not wrap"
    tab_pattern = r"#guardspane \.gt-(?:views|windows)[^{}]*\{[^{}]*\}"
    for tab_rule in re.findall(tab_pattern, sheets["board.css"]):
        assert "width" not in tab_rule, f"the tab row hides a label by width: {tab_rule}"
    js = sheets["board_guards.js"]
    for cls in GUARD_VIEW_CONTAINER_CLASSES:
        assert f'class="{cls}' in js, f"board_guards.js no longer paints .{cls}"


def test_guard_loading_and_empty_lines_share_the_empty_state_ink(dashboard_html: str) -> None:
    """The guards loading line and the empty / load-error marker use the same secondary-ink empty
    state as the filter panel (.filter-hint, .filter-loading, .filter-empty): font size and colour
    come from --glass-text-sm and --glass-on-surface-muted, and the header .gt-head (which carries a
    <b>) keeps its ink so it is not mistaken for an empty state."""
    glass = (SOURCE / "glass.css").read_text(encoding="utf-8")
    empty_tokens = ("var(--glass-text-sm)", "var(--glass-on-surface-muted)")
    filter_at = glass.index(".filter-hint, .filter-loading, .filter-empty {")
    guard_at = glass.index(
        "#guardspane .gt-loading, #guardspane .gt-head:not(:has(b)):not(.gt-loading) {"
    )
    filter_rule = glass[filter_at : glass.index("}", filter_at) + 1]
    guard_rule = glass[guard_at : glass.index("}", guard_at) + 1]
    for token in empty_tokens:
        assert token in filter_rule, f"the filter empty rule lost {token}"
        assert token in guard_rule, f"the guards empty state misses {token}"
    assert 'class="gt-head gt-loading"' in dashboard_html, "the loading line is gone"
    guards_js = (SOURCE / "board_guards.js").read_text(encoding="utf-8")
    assert '<div class="gt-head">' in guards_js, "the empty marker lost its bare .gt-head"


def test_no_floating_element_covers_the_run_toolbar_and_its_actions(dashboard_html: str) -> None:
    """The working area must stay reachable: no fixed-position rule may pin a floating element over
    the toolbar, the stop button or the export links; the task-list popover is pinned below the
    header rows, which is where Stop and export live."""
    css = (DASHBOARD.parent / "board.css").read_text(encoding="utf-8")
    fixed_rules = re.findall(r"[^{}]*\{[^{}]*position: fixed[^{}]*\}", css + _style(dashboard_html))
    for selector in ("#run-toolbar", "#run-stop", "#run-export"):
        floating = [rule for rule in fixed_rules if selector in rule]
        assert not floating, f"{selector} sits under a floating rule: {floating}"
    assert ".run-task-list-panel { position: fixed; top: 104px; right: 12px; z-index: 8" in css
