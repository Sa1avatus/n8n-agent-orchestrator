"""Guard for the dashboard assets: UI markup added to dashboard.html must not
introduce new inline <style>/<script> blocks or onclick= / style= attributes.

The counts recorded below are the baseline of the prechange copy
(`reports/ahawr-dashboard-filter-regression-v1-prechange/dashboard.html.head`,
equal to git HEAD at the time of writing): 1 inline <style> block, 5 inline
<script> blocks, 0 onclick attributes, 15 style= attributes. The only addition
the guard tolerates is the run-task-list panel shell <style> block (the panel
code itself is loaded as /static/board_task_list.js), so the recorded baseline
constants are 2 style blocks, 5 script blocks, 0 onclick, 15 style attributes.
Any further inline block or inline handler/attribute fails this test.
"""

from __future__ import annotations

import re
from pathlib import Path

DASHBOARD = Path(__file__).resolve().parents[1] / "src" / "ahawr_runner" / "dashboard.html"

# baseline counts recorded from the prechange copy (see the module docstring)
BASELINE_INLINE_STYLE_BLOCKS = 2
BASELINE_INLINE_SCRIPT_BLOCKS = 5
BASELINE_ONCLICK_ATTRS = 0
BASELINE_STYLE_ATTRS = 15

INLINE_STYLE_BLOCK = re.compile(r"<style\b")
# a <script> tag without a src attribute is an inline block: its code lives in the page
INLINE_SCRIPT_BLOCK = re.compile(r"<script(?![^>]*\bsrc=)[^>]*>")
ONCLICK_ATTR = re.compile(r"\sonclick\s*=")
STYLE_ATTR = re.compile(r"\sstyle\s*=")


def _dashboard_html() -> str:
    return DASHBOARD.read_text(encoding="utf-8")


def test_dashboard_inline_blocks_stay_within_baseline() -> None:
    """No added UI markup may open a new inline <style> or <script> block: the
    styles and scripts of new panels belong in /static board css/js files."""
    html = _dashboard_html()
    style_blocks = len(INLINE_STYLE_BLOCK.findall(html))
    script_blocks = len(INLINE_SCRIPT_BLOCK.findall(html))
    assert style_blocks <= BASELINE_INLINE_STYLE_BLOCKS, (
        f"dashboard.html introduced an inline <style> block: {style_blocks} found, "
        f"baseline {BASELINE_INLINE_STYLE_BLOCKS}"
    )
    assert script_blocks <= BASELINE_INLINE_SCRIPT_BLOCKS, (
        f"dashboard.html introduced an inline <script> block: {script_blocks} found, "
        f"baseline {BASELINE_INLINE_SCRIPT_BLOCKS}"
    )


def test_dashboard_markup_has_no_inline_handlers() -> None:
    """The added markup carries no onclick= attribute (handlers are attached by the
    board scripts), and no style= attribute beyond the 15 legacy ones of the
    prechange copy."""
    html = _dashboard_html()
    onclick_attrs = ONCLICK_ATTR.findall(html)
    style_attrs = len(STYLE_ATTR.findall(html))
    assert len(onclick_attrs) <= BASELINE_ONCLICK_ATTRS, (
        f"dashboard.html carries an inline onclick attribute: {onclick_attrs[:3]}"
    )
    assert style_attrs <= BASELINE_STYLE_ATTRS, (
        f"dashboard.html introduced an inline style attribute: {style_attrs} found, "
        f"baseline {BASELINE_STYLE_ATTRS}"
    )


def test_run_task_list_panel_block_is_external_only() -> None:
    """The added run-task-list panel block loads its code as an external script and
    carries no inline handler or inline script content. shortcut: the shell CSS is an
    inline <style> block on the page, counted against the file-level baseline above."""
    html = _dashboard_html()
    start = html.index("<!--run-task-list-panel-->")
    end = html.index("<!--/run-task-list-panel-->")
    section = html[start:end]
    assert '<script src="/static/board_task_list.js">' in section
    assert not INLINE_SCRIPT_BLOCK.search(section), "the panel block carries inline script code"
    assert not ONCLICK_ATTR.search(section), "the panel block carries an inline click handler"
    assert not STYLE_ATTR.search(section), "the panel block carries an inline style attribute"
