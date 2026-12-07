"""Run-header export tests for "Export full mission" (T041): the header paints the
mission button beside the renamed single-run export, the click goes through the
data-export-mission branch to one direct request (no polling), and both labels are
localized in the EN, RU and BUNDLED_EN tables. Plus the run-toolbar "Full Mission Export"
action (T035): one click fetches the run-keyed JSON and Markdown routes and saves both.

Run: python -m pytest tests/test_dashboard_run_export.py -q --no-cov
"""

from __future__ import annotations

import json
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "src" / "ahawr_runner"
DASHBOARD = SOURCE / "dashboard.html"
EN = SOURCE / "board_i18n_en.json"
RU = SOURCE / "board_i18n_ru.json"
I18N_JS = SOURCE / "board_i18n.js"

RUN_KEY = "run_export_run_label"
MISSION_KEY = "run_export_mission_label"
FULL_KEY = "run_full_mission_export_label"


def _html() -> str:
    return DASHBOARD.read_text(encoding="utf-8")


def _export_mission_block(html: str) -> str:
    start = html.index("async function exportMission")
    return html[start : html.index("async function poll")]


def test_header_paints_both_export_labels_through_l() -> None:
    html = _html()
    assert f'L("{MISSION_KEY}", "Export full mission")' in html, "no mission label"
    assert f'L("{RUN_KEY}", "Export this run")' in html, "no single-run L() label"
    assert "export run <a href" not in html, "the old bare 'export run' label must not survive"
    assert 'data-export-mission="${esc(r.run_id)}"' in html


def test_click_head_wires_the_button_to_one_direct_request() -> None:
    html = _html()
    assert 'const btn = e.target.closest("[data-export-mission]")' in html
    assert "exportMission(btn.dataset.exportMission)" in html
    block = _export_mission_block(html)
    assert "api/export/mission/${encodeURIComponent(runId)}" in block
    assert '"X-AHAWR-Dashboard": "1"' in block, "the GET carries the dashboard header like stopRun"
    assert "setTimeout" not in block and "setInterval" not in block, "the download is not polled"


def test_run_toolbar_paints_the_full_mission_export_button() -> None:
    html = _html()
    assert 'id="run-export-full-mission" aria-label="' in html, "no toolbar button"
    assert f'L("{FULL_KEY}", "Full Mission Export")' in html, "no toolbar label through L()"
    assert '$("#run-export-full-mission").onclick = () => exportMissionFull(S.sel);' in html


def test_toolbar_control_is_hidden_when_the_mission_export_flag_is_off() -> None:
    html = _html()
    assert 'let missionExportOn = false;' in html, "the flag starts off, not on"
    assert '${missionExportOn ? `<button type="button" id="run-export-full-mission"' in html
    assert 'if (missionExportOn) $("#run-export-full-mission").onclick' in html
    assert "saved.mission_export || (body.feature_defaults || {}).mission_export" in html
    assert "await loadMissionExportFlag();" in html, "the flag is read before the toolbar paints"


def test_full_mission_export_downloads_json_and_markdown_from_the_run_routes() -> None:
    block = _export_mission_block(_html())
    assert "async function exportMissionFull(runId)" in block
    assert "api/export/mission/${encodeURIComponent(runId)}/markdown" in block
    assert '"X-AHAWR-Dashboard": "1"' in block
    assert "saveDownload(`ahawr-mission-${name}-${runId.slice(-8)}-full.json`" in block
    assert "saveDownload(`ahawr-mission-${name}-${runId.slice(-8)}-full.md`" in block
    assert "URL.createObjectURL" in _html() and "revokeObjectURL" in _html()


def test_both_keys_exist_in_en_ru_and_bundled_en() -> None:
    en = json.loads(EN.read_text(encoding="utf-8"))
    ru = json.loads(RU.read_text(encoding="utf-8"))
    js = I18N_JS.read_text(encoding="utf-8")
    for key in (RUN_KEY, MISSION_KEY, FULL_KEY):
        assert en[key].strip(), f"EN table lacks {key}"
        assert ru[key].strip(), f"RU table lacks {key}"
        assert f'"{key}": "{en[key]}"' in js, f"BUNDLED_EN lacks {key}"
