"""Run-header export tests for "Export full mission" (T041): the header paints the
mission button beside the renamed single-run export, the click goes through the
data-export-mission branch to one direct request (no polling), and both labels are
localized in the EN, RU and BUNDLED_EN tables. The duplicate toolbar button
"Full Mission Export" is gone (its run-keyed routes are not mounted on the dashboard);
a QA run names its mission in its title.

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
    assert "api/board/missions/${encodeURIComponent(missionId)}/export" in block
    assert '"X-AHAWR-Dashboard": "1"' in block, "the GET carries the dashboard header like stopRun"
    assert "setTimeout" not in block and "setInterval" not in block, "the download is not polled"


def test_toolbar_has_no_duplicate_full_mission_export_button() -> None:
    html = _html()
    assert "run-export-full-mission" not in html
    assert "exportMissionFull" not in html
    assert "missionExportOn" not in html
    for path in (EN, RU, I18N_JS):
        assert "run_full_mission_export_label" not in path.read_text(encoding="utf-8")


def test_export_mission_takes_the_mission_of_a_qa_run_from_its_title() -> None:
    block = _export_mission_block(_html())
    assert "\\bof mission ([a-z0-9][a-z0-9._-]*)" in block, "no mission id from the QA run title"
    assert "\x08" not in _html(), "a backspace byte got into the page source"
    assert block.index("S.missionOf[runId]") < block.index("of mission ("), "the map comes first"


def test_both_keys_exist_in_en_ru_and_bundled_en() -> None:
    en = json.loads(EN.read_text(encoding="utf-8"))
    ru = json.loads(RU.read_text(encoding="utf-8"))
    js = I18N_JS.read_text(encoding="utf-8")
    for key in (RUN_KEY, MISSION_KEY):
        assert en[key].strip(), f"EN table lacks {key}"
        assert ru[key].strip(), f"RU table lacks {key}"
        assert f'"{key}": "{en[key]}"' in js, f"BUNDLED_EN lacks {key}"
