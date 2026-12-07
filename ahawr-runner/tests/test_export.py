"""The lineage mission document of ``export.build_lineage_mission_export``.

Every test here resolves the same fixture graph as the lineage tests: 32 run rows,
30 of them with lineage refs, 2 without, 20 plan tasks, 22 task attempts and 7
Reviewer verdicts.  The document keys the acceptance criteria name are checked one
by one against that fixture, so a renamed or dropped key fails the test rather than
passing on a different shape.

The Markdown renderer reads the same graph through
``export.build_lineage_mission_markdown``: it names every run by its run_id, keeps
the plan dependency lines, puts the unresolved runs in their own section, shows the
partial event flags, and scrubs the secret-shaped text of the run values.

The document manifest names the run ids it includes, excludes and leaves unresolved,
the pagination flags tied to the included count and the summary of the redaction; the
key guard masks the values under secret-named keys while the safe metadata of the
same records stays readable.

The synthetic graphs the tests below build cover the cases the fixture graph does not:
a task retried after its verdict, a verdict re-asked inside one attempt, the branches of
one plan task running in parallel, a run that shares only a session id with another run,
a run row whose task link is dropped, a parent ref no row provides, a received row cut
out of the graph, and a run record carrying a sensitive sample field.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from ahawr_runner import export, mission_export
from ahawr_runner.provider_secrets import REDACTED_TEXT

#: the same synthetic graph tests/test_mission_export.py resolves
FIXTURE_PATH = Path(__file__).with_name("fixtures") / "mission20_task_fixture.json"
FIXTURE: dict[str, Any] = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
FIXTURE_MISSION: dict[str, Any] = FIXTURE["mission"]
FIXTURE_PLAN: dict[str, Any] = {"tasks": FIXTURE["tasks"]}
FIXTURE_RUNS: list[dict[str, Any]] = FIXTURE["runs"]

ARCHITECT_RUN_ID: str = next(
    str(run["run_id"]) for run in FIXTURE_RUNS if run["role"] == "architect"
)
WORKER_RUN_ID: str = next(
    str(run["run_id"]) for run in FIXTURE_RUNS if run["role"] == "worker"
)
REVIEWER_RUN_IDS: frozenset[str] = frozenset(
    str(run["run_id"]) for run in FIXTURE_RUNS if run["role"] == "reviewer"
)
REVIEWER_REASK_RUN_ID: str = next(
    str(run["run_id"])
    for run in FIXTURE_RUNS
    if run["role"] == "reviewer" and run["parent_run"] in REVIEWER_RUN_IDS
)
UNRELATED_RUN_ID: str = str(FIXTURE["unrelated_run_id"])
LEGACY_RUN_ID: str = str(FIXTURE["legacy_run_id"])
FIRST_TASK_ID: str = str(FIXTURE["tasks"][0]["id"])
#: the fixture tasks that run twice: a second Worker attempt after the first verdict
RETRY_TASK_IDS: tuple[str, ...] = tuple(str(task_id) for task_id in FIXTURE["retry_task_ids"])
#: the fixture task whose Reviewer verdict is re-asked inside one attempt
REPEAT_REVIEW_TASK_IDS: tuple[str, ...] = tuple(
    str(task_id) for task_id in FIXTURE["repeat_review_task_ids"]
)

#: the counts the fixture graph pins: 32 rows read, 22 attempts, 7 verdicts
TOTAL_RUN_ROWS = len(FIXTURE_RUNS)
ATTEMPT_TOTAL = 22
REVIEW_RUN_TOTAL = 7
#: the rows the plan cannot place: the Architect run that wrote the plan (it names no
#: task) plus the two rows the fixture gives no lineage refs to
UNRESOLVED_TOTAL = 3
#: one page of one event per run, then an empty page closes the stream
EVENTS_PER_RUN = 4
#: an entry run id the fixture has no row for, used by the walk-bound test
ABSENT_ENTRY_RUN_ID = "run_absent_from_the_rows"

#: one Markdown run row: "- `<run_id>` (role, ..." — the run_id sits in backticks
RUN_ROW_PATTERN = re.compile(r"^\s*- `([^`]+)` \(", re.MULTILINE)

#: the keys the acceptance criteria name, checked against the document they produce
DOCUMENT_KEYS: tuple[str, ...] = (
    "schema_version",
    "export",
    "mission_root",
    "execution_root",
    "plan",
    "run_index",
    "runs",
    "attempt_chains",
    "unresolved_runs",
    "completeness",
    "manifest",
)


def _no_sleep(_seconds: float) -> None:
    """A sleep that returns at once, so the bounded paging walks need no waiting."""


def _event_page(run_id: str, cursor: int) -> dict[str, Any]:
    """One event per page up to cursor 4, then an empty page that ends the stream."""
    if cursor < EVENTS_PER_RUN:
        return {
            "events": [{"seq": cursor, "run_id": run_id, "type": "assistant"}],
            "next": cursor + 1,
        }
    return {"events": [], "next": cursor}


def _failing_page(_run_id: str, _cursor: int) -> dict[str, Any]:
    """A fetcher that always raises, so every stream is recorded as a failed read."""
    raise RuntimeError("event transport down")


def _document(
    entry_run_id: str | None = None,
    fetch_page: Any = None,
    max_event_pages: int = mission_export.MAX_EVENT_PAGES,
    runs: list[dict[str, Any]] | None = None,
    plan: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The lineage document of the fixture graph, with the paging knobs the test asks for.

    ``plan`` replaces the fixture plan when a test builds its own task graph."""
    return export.build_lineage_mission_export(
        FIXTURE_MISSION,
        plan if plan is not None else FIXTURE_PLAN,
        runs if runs is not None else FIXTURE_RUNS,
        entry_run_id=entry_run_id,
        generated_at="2026-11-20T12:00:00+00:00",
        fetch_page=fetch_page,
        max_event_pages=max_event_pages,
        event_delay_seconds=0.0,
        sleep=_no_sleep,
    )


def _run_ids(document: dict[str, Any]) -> set[str]:
    """Every run id the document holds, resolved runs and unresolved runs alike."""
    return {
        str(entry["run_id"])
        for entry in document["runs"] + document["unresolved_runs"]
    }


def _markdown(
    entry_run_id: str | None = None,
    fetch_page: Any = None,
    max_event_pages: int = mission_export.MAX_EVENT_PAGES,
    runs: list[dict[str, Any]] | None = None,
    plan: dict[str, Any] | None = None,
) -> str:
    """The lineage Markdown of the fixture graph, through the same knobs as ``_document``."""
    return export.build_lineage_mission_markdown(
        FIXTURE_MISSION,
        plan if plan is not None else FIXTURE_PLAN,
        runs if runs is not None else FIXTURE_RUNS,
        entry_run_id=entry_run_id,
        generated_at="2026-11-20T12:00:00+00:00",
        fetch_page=fetch_page,
        max_event_pages=max_event_pages,
        event_delay_seconds=0.0,
        sleep=_no_sleep,
    )


def test_document_carries_every_criteria_key() -> None:
    document = _document(ARCHITECT_RUN_ID, _event_page)
    for key in DOCUMENT_KEYS:
        assert key in document, f"the document is missing the key {key}"
    assert document["schema_version"] == mission_export.SCHEMA_VERSION
    assert document["export"]["schema_version"] == mission_export.SCHEMA_VERSION
    assert document["export"]["generated_at"] == "2026-11-20T12:00:00+00:00"
    assert document["export"]["mission_id"] == FIXTURE_MISSION["mission_id"]
    assert document["export"]["entry_run_id"] == ARCHITECT_RUN_ID
    assert document["export"]["event_pages_allowed"] == mission_export.MAX_EVENT_PAGES
    assert document["mission_root"]["mission_id"] == FIXTURE_MISSION["mission_id"]
    assert document["execution_root"]["working_directory"] == (
        FIXTURE_MISSION["working_directory"]
    )
    assert document["execution_root"]["architect_run_ids"] == [ARCHITECT_RUN_ID]
    assert "summary" in document["plan"]
    assert "task_graph" in document["plan"]


def test_plan_task_graph_keeps_dependencies_and_runs() -> None:
    document = _document(ARCHITECT_RUN_ID)
    task_graph = document["plan"]["task_graph"]
    assert len(task_graph) == len(FIXTURE_PLAN["tasks"])
    first = task_graph[0]
    assert first["task_index"] == 0
    assert first["task_id"] == FIRST_TASK_ID
    assert first["run_ids"], "the first task of the plan has its worker run attached"
    assert first["depends_on"] is None, "the plan writes dependencies, not depends_on"
    assert first["dependencies"] == [], "the raw plan dependency list survives"


def test_unresolved_runs_carry_a_reason_for_every_record() -> None:
    document = _document(ARCHITECT_RUN_ID)
    unresolved = document["unresolved_runs"]
    assert len(unresolved) == UNRESOLVED_TOTAL, "the fixture has three rows no plan task holds"
    reasons = {str(entry["run_id"]): entry["reason"] for entry in unresolved}
    for run_id, reason in reasons.items():
        assert isinstance(reason, str) and reason, f"run {run_id} carries no reason text"
    assert reasons[UNRELATED_RUN_ID] == (
        "the run carries no mission_id and no task_id (legacy row without lineage refs)"
    )
    assert reasons[LEGACY_RUN_ID] == (
        "the run carries no mission_id and no task_id (legacy row without lineage refs)"
    )
    assert reasons[ARCHITECT_RUN_ID] == (
        f"architect run {ARCHITECT_RUN_ID} wrote the plan of mission "
        f"{FIXTURE_MISSION['mission_id']}: it has no task of its own"
    )
    assert document["completeness"]["resolved_run_count"] == TOTAL_RUN_ROWS - UNRESOLVED_TOTAL


def test_unresolved_reason_names_the_task_missing_from_the_plan() -> None:
    stray_run = {
        "run_id": "run_stray",
        "role": "worker",
        "mission_id": FIXTURE_MISSION["mission_id"],
        "task_id": "T99",
        "attempt": 1,
        "status": "completed",
        "created_at": "2026-11-20T09:00:00+00:00",
    }
    document = _document(ARCHITECT_RUN_ID, runs=FIXTURE_RUNS + [stray_run])
    reasons = {
        str(entry["run_id"]): entry["reason"] for entry in document["unresolved_runs"]
    }
    assert reasons["run_stray"] == "task id T99 is not in the plan"
    assert "run_stray" in _run_ids(document)
    assert document["completeness"]["unresolved_run_count"] == UNRESOLVED_TOTAL + 1


def test_run_index_covers_every_run_with_position_and_link() -> None:
    document = _document(ARCHITECT_RUN_ID)
    run_index = document["run_index"]
    assert len(run_index) == TOTAL_RUN_ROWS
    assert set(run_index) == _run_ids(document)
    positions = {entry["position"] for entry in run_index.values()}
    assert positions == set(range(TOTAL_RUN_ROWS))
    worker_entry = run_index[WORKER_RUN_ID]
    assert worker_entry["role"] == "worker"
    assert worker_entry["task_id"] == FIRST_TASK_ID
    assert worker_entry["attempt"] == 1
    assert worker_entry["has_plan_link"] is True
    assert run_index[UNRELATED_RUN_ID]["has_plan_link"] is False
    assert run_index[LEGACY_RUN_ID]["has_plan_link"] is False


def test_attempt_chains_are_the_worker_then_its_reviewers() -> None:
    document = _document(ARCHITECT_RUN_ID)
    chains = document["attempt_chains"]
    assert len(chains) == ATTEMPT_TOTAL
    assert document["completeness"]["attempt_count"] == ATTEMPT_TOTAL
    assert document["completeness"]["review_run_count"] == REVIEW_RUN_TOTAL
    chained_reviewers = {
        run_id for chain in chains for run_id in chain["reviewer_chain"]
    }
    assert chained_reviewers == set(REVIEWER_RUN_IDS)
    for chain in chains:
        assert chain["mission_id"] == FIXTURE_MISSION["mission_id"]
        assert chain["task_id"], "every chain names the task it ran"
        assert chain["run_ids"], "a chain holds at least its own run"


def test_lineage_resolves_from_architect_worker_and_reviewer_runs() -> None:
    for entry_run_id in (ARCHITECT_RUN_ID, WORKER_RUN_ID, REVIEWER_REASK_RUN_ID):
        document = _document(entry_run_id)
        assert document["execution_root"]["entry_run_id"] == entry_run_id
        assert document["completeness"]["attempt_count"] == ATTEMPT_TOTAL, (
            f"the walk from {entry_run_id} lost an attempt"
        )
        assert document["completeness"]["resolved_run_count"] == (
            TOTAL_RUN_ROWS - UNRESOLVED_TOTAL
        )
        assert document["completeness"]["unresolved_run_count"] == UNRESOLVED_TOTAL


def test_run_metadata_and_events_are_attached_to_every_run() -> None:
    document = _document(ARCHITECT_RUN_ID, _event_page)
    for entry in document["runs"]:
        assert entry["events"], f"run {entry['run_id']} has no event stream attached"
        assert entry["events"]["event_count"] == EVENTS_PER_RUN
        assert entry["events"]["pages_read"] == EVENTS_PER_RUN + 1, (
            f"run {entry['run_id']} walked one page per event plus the closing page"
        )
        assert entry["events"]["complete"] is True
        assert entry["events"]["run_id"] == entry["run_id"]
        for key in ("engine", "model", "refs", "session_ids", "timestamps", "durations",
                    "tokens", "errors", "edits", "links"):
            assert key in entry, f"run {entry['run_id']} is missing the metadata {key}"
    assert document["completeness"]["total_event_count"] == TOTAL_RUN_ROWS * EVENTS_PER_RUN
    assert document["completeness"]["event_pages_read"] == TOTAL_RUN_ROWS * (EVENTS_PER_RUN + 1)
    assert document["completeness"]["events_complete"] is True
    assert document["completeness"]["complete"] is True
    assert document["completeness"]["partial"] is False
    assert document["completeness"]["truncated"] is False
    assert document["completeness"]["failed"] is False
    assert document["completeness"]["not_read"] is False


def test_completeness_flags_the_truncated_event_streams() -> None:
    document = _document(ARCHITECT_RUN_ID, _event_page, max_event_pages=2)
    completeness = document["completeness"]
    assert completeness["truncated"] is True
    assert completeness["partial"] is True
    assert completeness["failed"] is False
    assert completeness["truncated_event_run_count"] == TOTAL_RUN_ROWS
    assert completeness["partial_event_run_count"] == TOTAL_RUN_ROWS
    assert completeness["event_pages_read"] == TOTAL_RUN_ROWS * 2
    assert completeness["total_event_count"] == TOTAL_RUN_ROWS * 2
    assert completeness["events_complete"] is False
    assert completeness["complete"] is False, (
        "a manifest whose pages are missing is labelled complete"
    )
    assert completeness["event_reasons"], (
        "the manifest carries no reason text for the truncated streams"
    )
    assert "stopped at the bound of 2 pages" in completeness["event_reasons"][0], (
        "the truncation reason does not name the page bound that cut the stream"
    )
    truncated_reason = document["events_manifest"]["runs"][0]["reason"]
    assert "stopped at the bound of 2 pages" in truncated_reason


def test_json_and_markdown_manifest_values_agree_when_streams_are_truncated() -> None:
    document = _document(ARCHITECT_RUN_ID, _event_page, max_event_pages=2)
    completeness = document["completeness"]
    markdown = _markdown(ARCHITECT_RUN_ID, _event_page, max_event_pages=2)
    completeness_section = markdown.split("## Completeness", 1)[1]
    assert "- manifest: incomplete" in completeness_section, (
        "the Markdown manifest calls a missing-page export complete"
    )
    assert (
        f"{completeness['total_event_count']} events in "
        f"{completeness['event_pages_read']} pages read"
    ) in completeness_section, "Markdown disagrees with JSON on the pages read"
    for state in ("partial", "truncated", "failed"):
        count = completeness[f"{state}_event_run_count"]
        assert f"{state}: {count}" in completeness_section, (
            f"Markdown disagrees with JSON on the {state} count"
        )
    for reason in completeness["event_reasons"]:
        assert reason in completeness_section, (
            "the Markdown manifest lost the reason the JSON manifest carries"
        )


def test_completeness_flags_a_failed_event_stream() -> None:
    document = _document(ARCHITECT_RUN_ID, _failing_page)
    completeness = document["completeness"]
    assert completeness["failed"] is True
    assert completeness["failed_event_run_count"] == TOTAL_RUN_ROWS
    assert completeness["partial"] is True
    assert completeness["total_event_count"] == 0
    failure_reason = document["events_manifest"]["runs"][0]["reason"]
    assert "event fetch failed at cursor 0" in failure_reason


def test_runs_without_a_fetch_are_marked_not_read() -> None:
    document = _document(ARCHITECT_RUN_ID)
    completeness = document["completeness"]
    assert completeness["not_read"] is True
    assert completeness["events_complete"] is None
    assert completeness["complete"] is None, (
        "an export whose streams were never read is not claimed complete"
    )
    assert completeness["run_count"] == TOTAL_RUN_ROWS
    assert "events_manifest" not in document
    for entry in document["runs"]:
        assert entry["events"] is None, f"run {entry['run_id']} claims events it never read"


def test_an_entry_run_missing_from_the_rows_unplaces_the_whole_graph() -> None:
    document = _document(ABSENT_ENTRY_RUN_ID)
    assert ABSENT_ENTRY_RUN_ID not in _run_ids(document), "the entry run is not a run row"
    assert document["completeness"]["resolved_run_count"] == 0
    assert document["completeness"]["unresolved_run_count"] == TOTAL_RUN_ROWS
    assert not document["plan"]["task_graph"][0]["run_ids"], "no task keeps a run it cannot place"
    reasons = {str(entry["run_id"]): entry["reason"] for entry in document["unresolved_runs"]}
    assert reasons[ARCHITECT_RUN_ID] == (
        f"run {ARCHITECT_RUN_ID} belongs to mission {FIXTURE_MISSION['mission_id']}, "
        f"not reached from the entry run {ABSENT_ENTRY_RUN_ID}"
    )
    assert reasons[UNRELATED_RUN_ID] == (
        "the run carries no mission_id and no task_id (legacy row without lineage refs)"
    )


def test_a_run_of_an_unreached_mission_is_unresolved_with_its_reason() -> None:
    foreign_run = {
        "run_id": "run_foreign",
        "role": "worker",
        "mission_id": "mission-syn-other",
        "task_id": FIRST_TASK_ID,
        "attempt": 1,
        "status": "completed",
        "created_at": "2026-11-20T09:30:00+00:00",
    }
    document = _document(ARCHITECT_RUN_ID, runs=FIXTURE_RUNS + [foreign_run])
    reasons = {
        str(entry["run_id"]): entry["reason"] for entry in document["unresolved_runs"]
    }
    assert "not reached from the entry run" in reasons["run_foreign"]
    assert reasons["run_foreign"].startswith("run run_foreign belongs to mission")
    # the fixture's 32 rows plus the foreign row: 4 no longer sit under a plan task
    assert document["completeness"]["run_count"] == TOTAL_RUN_ROWS + 1
    assert document["completeness"]["unresolved_run_count"] == UNRESOLVED_TOTAL + 1
    assert document["completeness"]["resolved_run_count"] == (
        TOTAL_RUN_ROWS + 1 - (UNRESOLVED_TOTAL + 1)
    )
    task_ids = {task["task_id"]: task["run_ids"] for task in document["plan"]["task_graph"]}
    assert "run_foreign" not in task_ids[FIRST_TASK_ID], (
        "the task graph still holds a run the lineage did not place"
    )


def test_markdown_sections_cover_the_summary_the_plan_and_the_gaps() -> None:
    markdown = _markdown(ARCHITECT_RUN_ID)
    for section in (
        "## Mission summary",
        "## Plan tasks",
        "## Attempt chains",
        "## Unresolved runs",
        "## Completeness",
    ):
        assert section in markdown, f"the Markdown report has no {section} section"
    assert f"# Lineage mission export: {FIXTURE_MISSION['mission_id']}" in markdown
    dependent_task = next(
        task for task in FIXTURE_PLAN["tasks"] if task.get("dependencies")
    )
    assert (
        f"- depends on: {', '.join(dependent_task['dependencies'])}" in markdown
    ), "a plan task in the report lost its dependency line"


def test_markdown_has_one_run_row_per_run_each_named_by_its_run_id() -> None:
    markdown = _markdown(ARCHITECT_RUN_ID)
    run_rows = RUN_ROW_PATTERN.findall(markdown)
    assert len(run_rows) == TOTAL_RUN_ROWS, "the report holds one run row per run row"
    assert set(run_rows) == {str(run["run_id"]) for run in FIXTURE_RUNS}, (
        "a run row is missing its run_id or names a run the graph does not hold"
    )
    worker_row = next(
        line for line in markdown.splitlines() if f"`{WORKER_RUN_ID}`" in line
    )
    assert "worker" in worker_row and "attempt 1" in worker_row, (
        "the worker run row names neither its role nor its attempt"
    )
    assert "- outcome:" in markdown and "- error:" in markdown, (
        "a run row lost its outcome or error line"
    )


def test_markdown_lists_the_unresolved_runs_with_their_reasons() -> None:
    markdown = _markdown(ARCHITECT_RUN_ID)
    unresolved_section = markdown.split("## Unresolved runs", 1)[1]
    unresolved_section = unresolved_section.split("## Completeness", 1)[0]
    assert len(RUN_ROW_PATTERN.findall(unresolved_section)) == UNRESOLVED_TOTAL, (
        "the Unresolved section does not hold every unresolved run"
    )
    for run_id in (ARCHITECT_RUN_ID, UNRELATED_RUN_ID, LEGACY_RUN_ID):
        assert f"`{run_id}`" in unresolved_section, f"{run_id} is not in the section"
    assert "no task of its own" in unresolved_section, (
        "the Architect run's unresolved reason is missing"
    )
    chains_section = markdown.split("## Attempt chains", 1)[1]
    assert f"worker `{WORKER_RUN_ID}`" in chains_section, (
        "the attempt chain section lost the worker of an attempt"
    )


def test_markdown_shows_the_partial_event_state_of_truncated_streams() -> None:
    markdown = _markdown(ARCHITECT_RUN_ID, _event_page, max_event_pages=2)
    completeness_section = markdown.split("## Completeness", 1)[1]
    assert f"partial: {TOTAL_RUN_ROWS}" in completeness_section, (
        "the report does not say every stream stopped short"
    )
    assert f"truncated: {TOTAL_RUN_ROWS}" in completeness_section, (
        "the report does not say the streams were cut at the page bound"
    )
    assert "failed: 0" in completeness_section
    assert _markdown(ARCHITECT_RUN_ID).split("## Completeness", 1)[1].count(
        "event streams: not read"
    ) == 1, "a report without a fetcher says the streams were not read"


def test_markdown_scrubs_secret_shaped_text_from_every_run_value() -> None:
    secret_output = "wrote the module, API_KEY=fake-export-key-0001 leaked in the result"
    secret_error = "connection failed: postgresql://runner:fake-pass-0001@db.test/mission"
    secret_notes = [
        "pytest trace shows sk-fake-export-token-1234567890",
        "unit tests pass",
    ]
    runs = [dict(run) for run in FIXTURE_RUNS]
    worker_row = next(index for index, run in enumerate(runs) if run["run_id"] == WORKER_RUN_ID)
    runs[worker_row]["output"] = secret_output
    runs[worker_row]["error_message"] = secret_error
    runs[worker_row]["test_notes"] = secret_notes
    runs[worker_row]["files_changed"] = ["src/sk-fake-export-token-1234567890.py"]
    markdown = _markdown(ARCHITECT_RUN_ID, runs=runs)
    for secret in (
        "fake-export-key-0001",
        "fake-pass-0001",
        "sk-fake-export-token-1234567890",
    ):
        assert secret not in markdown, f"the report still carries the secret {secret}"
    assert REDACTED_TEXT in markdown, "the scrub left no placeholder in the report"
    assert "API_KEY=" in markdown and "postgresql://" in markdown, (
        "the report dropped the run values it should keep around the redaction"
    )


#: the fake values the key-guard tests put under secret-named keys of a run row
#: (test-only literals, never a real credential)
TEST_API_KEY = "sk-fake-manifest-key-0001"
TEST_ACCESS_TOKEN = "ghp_fake_manifest_token_02"
TEST_DB_PASSWORD = "fake-db-pass-0003"
TEST_EVENT_SECRET = "fake-event-token-0001"


def _runs_with_secret_keys() -> list[dict[str, Any]]:
    """A copy of the fixture rows with the worker row carrying nested keys whose
    names the guard is configured to mask, one of them empty."""
    runs = [dict(run) for run in FIXTURE_RUNS]
    worker_index = next(index for index, run in enumerate(runs) if run["run_id"] == WORKER_RUN_ID)
    runs[worker_index]["details"] = {
        "api_key": TEST_API_KEY,
        "usage": {"input_tokens": 1234, "output_tokens": 56},
    }
    runs[worker_index]["extra"] = {
        "access_token": TEST_ACCESS_TOKEN,
        "db_password": TEST_DB_PASSWORD,
        "passphrase": "",
        "security_note": "plain note text",
    }
    return runs


def _event_page_with_secret(run_id: str, cursor: int) -> dict[str, Any]:
    """One event per page, each carrying a bearer header the payload scrub masks."""
    if cursor < EVENTS_PER_RUN:
        return {
            "events": [
                {
                    "seq": cursor,
                    "run_id": run_id,
                    "type": "assistant",
                    "text": f"Authorization: Bearer {TEST_EVENT_SECRET}",
                }
            ],
            "next": cursor + 1,
        }
    return {"events": [], "next": cursor}


def test_manifest_splits_included_excluded_and_unresolved_run_ids() -> None:
    document = _document(ARCHITECT_RUN_ID, _event_page)
    manifest = document["manifest"]
    run_ids = manifest["run_ids"]
    placed_ids = {
        str(run_id)
        for task in document["plan"]["task_graph"]
        for run_id in task["run_ids"]
    }
    assert set(run_ids["included"]) == placed_ids, (
        "the manifest includes ids the plan graph does not hold"
    )
    assert len(run_ids["included"]) == TOTAL_RUN_ROWS - UNRESOLVED_TOTAL
    unresolved_ids = {str(entry["run_id"]) for entry in document["unresolved_runs"]}
    assert set(run_ids["excluded"]) == unresolved_ids, (
        "the manifest excludes exactly the runs the lineage did not place"
    )
    assert not set(run_ids["included"]) & set(run_ids["excluded"]), (
        "one run id is both included and excluded"
    )
    assert run_ids["included"] == sorted(run_ids["included"]), (
        "the manifest run ids are not in a stable order"
    )
    assert manifest["mission_id"] == FIXTURE_MISSION["mission_id"]
    assert manifest["generated_at"] == "2026-11-20T12:00:00+00:00"


def test_manifest_unresolved_links_name_run_task_and_reason_for_every_row() -> None:
    stray_run = {
        "run_id": "run_stray_manifest",
        "role": "worker",
        "mission_id": FIXTURE_MISSION["mission_id"],
        "task_id": "T99",
        "attempt": 1,
        "status": "completed",
        "created_at": "2026-11-20T09:00:00+00:00",
    }
    document = _document(ARCHITECT_RUN_ID, runs=FIXTURE_RUNS + [stray_run])
    links = {link["run_id"]: link for link in document["manifest"]["run_ids"]["unresolved"]}
    reasons = {str(entry["run_id"]): entry["reason"] for entry in document["unresolved_runs"]}
    assert set(links) == set(reasons), "the manifest leaves an unresolved run off its link"
    assert len(links) == UNRESOLVED_TOTAL + 1
    for run_id, link in links.items():
        assert link["reason"] == reasons[run_id], f"link {run_id} lost its reason text"
    assert links["run_stray_manifest"]["task_id"] == "T99", (
        "the unresolved link does not name the task the run points at"
    )
    assert links[UNRELATED_RUN_ID]["task_id"] is None, (
        "a run with no task id still claims a task in the manifest"
    )
    for link in links.values():
        assert link["run_id"] not in document["manifest"]["run_ids"]["included"]


def test_manifest_pagination_flags_agree_with_the_included_count() -> None:
    document = _document(ARCHITECT_RUN_ID, _event_page)
    manifest = document["manifest"]
    pagination = manifest["pagination"]
    run_ids = manifest["run_ids"]
    assert pagination["run_rows_received"] == TOTAL_RUN_ROWS
    assert pagination["run_rows_included"] == len(run_ids["included"])
    assert pagination["run_rows_excluded"] == len(run_ids["excluded"])
    assert pagination["run_rows_without_run_id"] == 0
    assert pagination["run_rows_all_included"] is True, (
        "the manifest calls rows it holds as not included"
    )
    assert pagination["event_pages_allowed"] == mission_export.MAX_EVENT_PAGES
    assert pagination["event_pages_read"] == TOTAL_RUN_ROWS * (EVENTS_PER_RUN + 1)
    assert pagination["event_streams_expected"] == TOTAL_RUN_ROWS
    assert pagination["event_streams_read"] == TOTAL_RUN_ROWS
    assert pagination["event_streams_not_read"] is False
    assert pagination["event_streams_complete"] is True
    assert pagination["event_streams_partial"] is False
    assert pagination["event_streams_truncated"] is False
    assert pagination["event_streams_failed"] is False
    assert pagination["plan_graph_run_ids_cut"] == []


def test_manifest_names_the_run_ids_the_lineage_cut_out_of_the_plan_graph() -> None:
    document = _document(ABSENT_ENTRY_RUN_ID)
    manifest = document["manifest"]
    base_graph_ids = sorted(
        str(run["run_id"]) for run in FIXTURE_RUNS if run.get("task_id")
    )
    assert manifest["run_ids"]["included"] == [], (
        "a walk that reaches no run still places runs under plan tasks"
    )
    assert len(manifest["run_ids"]["excluded"]) == TOTAL_RUN_ROWS
    assert manifest["pagination"]["plan_graph_run_ids_cut"] == base_graph_ids, (
        "the manifest does not name the ids removed from the plan tasks"
    )
    assert manifest["pagination"]["run_rows_received"] == TOTAL_RUN_ROWS
    assert manifest["pagination"]["run_rows_included"] == 0


def test_manifest_pagination_flags_event_pages_cut_at_the_bound() -> None:
    document = _document(ARCHITECT_RUN_ID, _event_page, max_event_pages=2)
    pagination = document["manifest"]["pagination"]
    assert pagination["event_pages_allowed"] == 2
    assert pagination["event_pages_read"] == TOTAL_RUN_ROWS * 2
    assert pagination["event_streams_expected"] == TOTAL_RUN_ROWS
    assert pagination["event_streams_read"] == TOTAL_RUN_ROWS
    assert pagination["event_streams_complete"] is False
    assert pagination["event_streams_partial"] is True
    assert pagination["event_streams_truncated"] is True
    assert pagination["event_streams_failed"] is False


def test_manifest_says_the_event_streams_were_never_read() -> None:
    pagination = _document(ARCHITECT_RUN_ID)["manifest"]["pagination"]
    assert pagination["event_streams_not_read"] is True
    assert pagination["event_streams_read"] == 0
    assert pagination["event_pages_read"] == 0
    assert pagination["event_streams_complete"] is None, (
        "a manifest without any page read is called complete"
    )
    assert pagination["event_streams_truncated"] is False


def test_manifest_run_ids_are_stable_across_two_builds_of_the_same_graph() -> None:
    first = _document(ARCHITECT_RUN_ID, _event_page)["manifest"]
    second = _document(ARCHITECT_RUN_ID, _event_page)["manifest"]
    assert first["run_ids"] == second["run_ids"], (
        "two exports of the same graph disagree on the run ids"
    )
    assert first["pagination"] == second["pagination"]
    assert first["generated_at"] == second["generated_at"]


def test_key_guard_masks_secret_named_keys_and_leaves_safe_metadata_alone() -> None:
    runs = _runs_with_secret_keys()
    worker_run = next(run for run in runs if run["run_id"] == WORKER_RUN_ID)
    document = _document(ARCHITECT_RUN_ID, runs=runs)
    entry = next(entry for entry in document["runs"] if entry["run_id"] == WORKER_RUN_ID)
    assert entry["details"]["api_key"] == REDACTED_TEXT, "the api_key value survived"
    assert entry["extra"]["access_token"] == REDACTED_TEXT, "the access_token value survived"
    assert entry["extra"]["db_password"] == REDACTED_TEXT, "the db_password value survived"
    assert entry["extra"]["passphrase"] == "", (
        "an empty secret value was counted as a redaction"
    )
    assert entry["details"]["usage"] == {"input_tokens": 1234, "output_tokens": 56}, (
        "the guard masked a token-count key that names no secret"
    )
    assert entry["extra"]["security_note"] == "plain note text", (
        "the guard dropped a safe metadata value"
    )
    assert entry["context_tokens"] == worker_run["context_tokens"], (
        "the guard touched the safe context_tokens value"
    )
    assert entry["model"] == worker_run["model"], "the guard changed the run's model"
    assert entry["status"] == worker_run["status"], "the guard changed the run's status"
    dumped = json.dumps(document)
    assert TEST_API_KEY not in dumped, "the raw api_key value still sits in the document"
    assert TEST_ACCESS_TOKEN not in dumped, "the raw access token still sits in the document"
    assert TEST_DB_PASSWORD not in dumped, "the raw db_password still sits in the document"
    redaction = document["manifest"]["redaction"]
    assert redaction["key_guard_redactions"] == 3
    assert redaction["sensitive_keys_hit"] == ["access_token", "api_key", "db_password"]
    assert "api_key" in redaction["configured_sensitive_keys"]
    assert "access_token" in redaction["configured_sensitive_keys"]
    assert "dsn" in redaction["configured_sensitive_keys"]
    assert "context_tokens" not in redaction["configured_sensitive_keys"], (
        "the configured key list names a safe metadata key"
    )


def test_manifest_redaction_summary_adds_up_guard_hits_and_payload_hits() -> None:
    document = _document(ARCHITECT_RUN_ID, _event_page_with_secret, runs=_runs_with_secret_keys())
    redaction = document["manifest"]["redaction"]
    assert redaction["key_guard_redactions"] == 3, (
        "the summary does not count the values the key guard masked"
    )
    assert redaction["event_payload_redactions"] == TOTAL_RUN_ROWS * EVENTS_PER_RUN, (
        "the summary does not count the event payloads the scrub masked"
    )
    assert redaction["total_redactions"] == (
        redaction["key_guard_redactions"] + redaction["event_payload_redactions"]
    ), "the total redactions do not add the two sources up"
    dumped = json.dumps(document)
    assert TEST_EVENT_SECRET not in dumped, "a secret-shaped event payload survived the scrub"


def test_markdown_names_the_manifest_run_ids_and_the_redaction_summary() -> None:
    markdown = _markdown(ARCHITECT_RUN_ID, _event_page)
    document = _document(ARCHITECT_RUN_ID, _event_page)
    redaction = document["manifest"]["redaction"]
    completeness_section = markdown.split("## Completeness", 1)[1]
    assert (
        f"- manifest run ids: {TOTAL_RUN_ROWS - UNRESOLVED_TOTAL} included, "
        f"{UNRESOLVED_TOTAL} unplaced, {UNRESOLVED_TOTAL} unresolved with a reason"
    ) in completeness_section, "the report omits the manifest run-id split"
    assert (
        f"- redaction: {redaction['total_redactions']} secret-shaped values masked "
        f"({redaction['key_guard_redactions']} by key guard, "
        f"{redaction['event_payload_redactions']} in event payloads)"
    ) in completeness_section, "the report omits the redaction summary"
    assert TEST_API_KEY not in markdown, "the report prints a raw secret-key value"


def test_markdown_shows_the_key_guard_redactions_of_a_secret_named_key() -> None:
    markdown = _markdown(ARCHITECT_RUN_ID, runs=_runs_with_secret_keys())
    assert "(3 by key guard, 0 in event payloads)" in markdown, (
        "the report does not count the values the key guard masked"
    )
    assert TEST_API_KEY not in markdown and TEST_DB_PASSWORD not in markdown, (
        "the report still carries a value the key guard masked"
    )


#: the plan the parallel-branch tests build: two branches hanging off one task
PARALLEL_TASK_IDS: tuple[str, ...] = ("PAR01", "PAR02", "PAR03")
PARALLEL_ARCHITECT_RUN_ID = "parallel_architect_run"
PARALLEL_PLAN: dict[str, Any] = {
    "tasks": [
        {
            "id": "PAR01",
            "title": "the task the branches wait on",
            "objective": "the plan task both branches depend on",
            "dependencies": [],
        },
        {
            "id": "PAR02",
            "title": "first branch",
            "objective": "runs beside the second branch",
            "dependencies": ["PAR01"],
        },
        {
            "id": "PAR03",
            "title": "second branch",
            "objective": "runs beside the first branch",
            "dependencies": ["PAR01"],
        },
    ],
}
#: the run ids of the single-session graph: one Worker and two chained verdicts
SINGLE_SESSION_WORKER_RUN_ID = "single_session_worker"
SINGLE_SESSION_VERDICT_RUN_IDS: tuple[str, ...] = (
    "single_session_verdict_first",
    "single_session_verdict_second",
)
#: the session id every run of the single-session graph shares
SINGLE_SESSION_ID = "synth-session-single"
#: a run id no row carries: a parent ref pointing at a run the graph never provides
MISSING_PARENT_RUN_ID = "run_missing_parent_of_the_synthetic_graph"
#: the session ids of the fixture Worker run, reused by a twin row that joins nothing
WORKER_SESSION_ID: str = str(
    next(run["session_id"] for run in FIXTURE_RUNS if run["role"] == "worker")
)
WORKER_ENGINE_SESSION_ID: str = str(
    next(run["claude_session_id"] for run in FIXTURE_RUNS if run["role"] == "worker")
)
SESSION_TWIN_RUN_ID = "run_session_twin_without_refs"
#: the retry task whose two attempts each carry a Worker and a verdict: four session ids
MIXED_SESSION_TASK_ID: str = RETRY_TASK_IDS[-1]
#: a received run row the graph cannot place: it carries no run_id at all
RUN_ROW_WITHOUT_ID: dict[str, Any] = {
    "role": "worker",
    "status": "orphan",
    "created_at": "2026-11-20T09:40:00+00:00",
}
#: a sample run value whose key names a secret-shaped field, and its safe neighbours
TEST_SAMPLE_SECRET = "fake-sample-token-0004"
TEST_SAMPLE_REPORT = "plain sample report text"
TEST_SAMPLE_MODEL = "sample-model-name"


def _synthetic_run_row(
    run_id: str,
    role: str,
    *,
    session_id: str,
    task_id: str | None = None,
    attempt: int | None = None,
    parent_run: str | None = None,
) -> dict[str, Any]:
    """A run row of a synthetic graph: only the lineage refs the resolver joins on."""
    return {
        "run_id": run_id,
        "role": role,
        "mission_id": FIXTURE_MISSION["mission_id"],
        "task_id": task_id,
        "attempt": attempt,
        "parent_run": parent_run,
        "status": "completed",
        "created_at": "2026-11-20T09:00:00+00:00",
        "engine": "claude",
        "session_id": session_id,
        "claude_session_id": f"engine-{session_id}",
    }


def _branch_run_ids(task_id: str) -> tuple[str, str]:
    """The Worker and Reviewer run ids of one branch of PARALLEL_PLAN."""
    suffix = task_id.lower()
    return (f"parallel_{suffix}_worker", f"parallel_{suffix}_reviewer")


def _chains_of(document: dict[str, Any], task_id: str) -> list[dict[str, Any]]:
    """The attempt chains of one task, in attempt order."""
    return [chain for chain in document["attempt_chains"] if chain["task_id"] == task_id]


def _parallel_runs() -> list[dict[str, Any]]:
    """An Architect run, then one Worker and its verdict for each branch of PARALLEL_PLAN."""
    runs = [
        _synthetic_run_row(
            PARALLEL_ARCHITECT_RUN_ID,
            "architect",
            session_id="synth-session-parallel",
        )
    ]
    for task_id in PARALLEL_TASK_IDS:
        worker_id, verdict_id = _branch_run_ids(task_id)
        runs.append(
            _synthetic_run_row(
                worker_id,
                "worker",
                task_id=task_id,
                attempt=1,
                session_id="synth-session-branch",
            )
        )
        runs.append(
            _synthetic_run_row(
                verdict_id,
                "reviewer",
                task_id=task_id,
                attempt=1,
                parent_run=worker_id,
                session_id="synth-session-branch",
            )
        )
    return runs


def _single_session_runs() -> list[dict[str, Any]]:
    """An Architect, its Worker and two chained verdicts, all on one session id."""
    first_verdict, second_verdict = SINGLE_SESSION_VERDICT_RUN_IDS
    return [
        _synthetic_run_row(
            PARALLEL_ARCHITECT_RUN_ID,
            "architect",
            session_id=SINGLE_SESSION_ID,
        ),
        _synthetic_run_row(
            SINGLE_SESSION_WORKER_RUN_ID,
            "worker",
            task_id=PARALLEL_TASK_IDS[0],
            attempt=1,
            session_id=SINGLE_SESSION_ID,
        ),
        _synthetic_run_row(
            first_verdict,
            "reviewer",
            task_id=PARALLEL_TASK_IDS[0],
            attempt=1,
            parent_run=SINGLE_SESSION_WORKER_RUN_ID,
            session_id=SINGLE_SESSION_ID,
        ),
        _synthetic_run_row(
            second_verdict,
            "reviewer",
            task_id=PARALLEL_TASK_IDS[0],
            attempt=1,
            parent_run=first_verdict,
            session_id=SINGLE_SESSION_ID,
        ),
    ]


def _runs_with_sample_fields() -> list[dict[str, Any]]:
    """The fixture runs with a sample_fields block on the Worker run of the first task."""
    runs = [dict(run) for run in FIXTURE_RUNS]
    for run in runs:
        if run["run_id"] == WORKER_RUN_ID:
            run["sample_fields"] = {
                "sample_token": TEST_SAMPLE_SECRET,
                "sample_report": TEST_SAMPLE_REPORT,
                "sample_model": TEST_SAMPLE_MODEL,
            }
    return runs


def test_retry_attempts_chain_the_second_worker_to_the_first_verdict() -> None:
    document = _document(ARCHITECT_RUN_ID)
    markdown = _markdown(ARCHITECT_RUN_ID)
    included = set(document["manifest"]["run_ids"]["included"])
    for task_id in RETRY_TASK_IDS:
        chains = _chains_of(document, task_id)
        assert [chain["attempt"] for chain in chains] == [1, 2], (
            f"task {task_id} ran twice without two attempt chains"
        )
        first_worker = chains[0]["worker_run_id"]
        second_worker = chains[1]["worker_run_id"]
        assert first_worker and second_worker and first_worker != second_worker, (
            f"the two attempts of task {task_id} share one Worker run"
        )
        first_verdicts = chains[0]["reviewer_chain"]
        assert first_verdicts, f"task {task_id} has no verdict to chain its retry to"
        retry_entry = next(
            entry for entry in document["runs"] if entry["run_id"] == second_worker
        )
        assert retry_entry["links"]["parent_run_id"] == first_verdicts[-1], (
            f"the retry Worker of {task_id} does not chain to the verdict of attempt 1"
        )
        assert retry_entry["links"]["parent_known"] is True, (
            f"the retry Worker of {task_id} chains to a verdict the graph does not hold"
        )
        attempt_run_ids = chains[0]["run_ids"] + chains[1]["run_ids"]
        assert set(attempt_run_ids) <= included, (
            f"the retry runs of task {task_id} are missing from the manifest"
        )
        for run_id in attempt_run_ids:
            assert f"`{run_id}`" in markdown, f"the report omits the retry run {run_id}"
    assert document["completeness"]["attempt_count"] == ATTEMPT_TOTAL, (
        "the retried attempts changed the attempt count of the graph"
    )


def test_re_asked_verdicts_chain_inside_the_attempt_that_re_asked_them() -> None:
    document = _document(ARCHITECT_RUN_ID)
    for task_id in REPEAT_REVIEW_TASK_IDS:
        chains = _chains_of(document, task_id)
        assert len(chains) == 1, f"task {task_id} re-asked a verdict in a second attempt"
        verdict_ids = {
            str(run["run_id"])
            for run in FIXTURE_RUNS
            if run["role"] == "reviewer" and run["task_id"] == task_id
        }
        chain = chains[0]
        assert len(chain["reviewer_chain"]) >= 2, f"task {task_id} has no re-asked verdict"
        assert set(chain["reviewer_chain"]) == verdict_ids, (
            f"the verdicts of task {task_id} did not all chain to its attempt"
        )
        previous_run_id = chain["worker_run_id"]
        for verdict_id in chain["reviewer_chain"]:
            entry = next(
                run_entry for run_entry in document["runs"] if run_entry["run_id"] == verdict_id
            )
            assert entry["links"]["parent_run_id"] == previous_run_id, (
                f"the verdict {verdict_id} is not chained under {previous_run_id}"
            )
            previous_run_id = verdict_id


def test_parallel_branches_of_a_task_get_one_attempt_chain_each() -> None:
    runs = _parallel_runs()
    document = _document(
        PARALLEL_ARCHITECT_RUN_ID,
        _event_page,
        runs=runs,
        plan=PARALLEL_PLAN,
    )
    markdown = _markdown(
        PARALLEL_ARCHITECT_RUN_ID,
        _event_page,
        runs=runs,
        plan=PARALLEL_PLAN,
    )
    branch_run_ids = {
        run_id
        for chain in document["attempt_chains"]
        for run_id in chain["run_ids"]
    }
    assert len(branch_run_ids) == 2 * len(PARALLEL_TASK_IDS), (
        "two parallel branches share one run"
    )
    for task_id in PARALLEL_TASK_IDS:
        chains = _chains_of(document, task_id)
        assert len(chains) == 1, f"branch {task_id} of the plan has no attempt chain"
        worker_id, verdict_id = _branch_run_ids(task_id)
        chain = chains[0]
        assert chain["worker_run_id"] == worker_id, f"branch {task_id} has no Worker run"
        assert chain["reviewer_chain"] == [verdict_id], (
            f"branch {task_id} has no verdict chained to its Worker"
        )
        other_branch_ids = {
            run_id
            for other_id in PARALLEL_TASK_IDS
            for run_id in _branch_run_ids(other_id)
            if other_id != task_id
        }
        assert not set(chain["run_ids"]) & other_branch_ids, (
            f"the chain of branch {task_id} holds a run of another branch"
        )
        assert f"`{worker_id}`" in markdown, f"the report omits the Worker of {task_id}"
        assert f"`{verdict_id}`" in markdown, f"the report omits the verdict of {task_id}"
    completeness = document["completeness"]
    assert completeness["attempt_count"] == len(PARALLEL_TASK_IDS), (
        "the parallel branches changed the attempt count"
    )
    assert completeness["review_run_count"] == len(PARALLEL_TASK_IDS), (
        "the parallel branches changed the verdict count"
    )
    assert completeness["orphan_parent_refs"] == [], (
        "a parallel branch chains to a run no row provides"
    )
    assert document["manifest"]["run_ids"]["included"] == sorted(branch_run_ids), (
        "the manifest does not list the parallel branch runs as included"
    )
    assert markdown.count("- depends on: PAR01") == 2, (
        "the report lost the dependency lines of the parallel branches"
    )


def test_a_chain_of_four_session_ids_keeps_every_member_of_the_chain() -> None:
    document = _document(ARCHITECT_RUN_ID, _event_page)
    markdown = _markdown(ARCHITECT_RUN_ID, _event_page)
    chains = _chains_of(document, MIXED_SESSION_TASK_ID)
    member_run_ids = [run_id for chain in chains for run_id in chain["run_ids"]]
    assert len(member_run_ids) == 4, (
        f"task {MIXED_SESSION_TASK_ID} was retried, its chain lost a member"
    )
    resolved_ids = {str(entry["run_id"]) for entry in document["runs"]}
    assert set(member_run_ids) <= resolved_ids, (
        "a member of the mixed-session chain is missing from the resolved runs"
    )
    assert set(member_run_ids) <= set(document["run_index"]), (
        "a member of the mixed-session chain is missing from the run index"
    )
    assert set(member_run_ids) <= set(document["manifest"]["run_ids"]["included"]), (
        "a member of the mixed-session chain is missing from the manifest"
    )
    entries_by_run_id = {str(entry["run_id"]): entry for entry in document["runs"]}
    runner_sessions = {
        entries_by_run_id[run_id]["session_ids"]["runner_session_id"]
        for run_id in member_run_ids
    }
    engine_sessions = {
        entries_by_run_id[run_id]["session_ids"]["engine_session_id"]
        for run_id in member_run_ids
    }
    assert len(runner_sessions) == 4, "the chain members share a runner session id"
    assert len(engine_sessions) == 4, "the chain members share an engine session id"
    for run_id in member_run_ids:
        assert f"`{run_id}`" in markdown, f"the report omits the chain member {run_id}"
        assert entries_by_run_id[run_id]["session_ids"]["runner_session_id"], (
            f"the chain member {run_id} carries no session id in the report"
        )


def test_a_row_sharing_only_a_session_id_is_unresolved_not_placed() -> None:
    twin_row = {
        "run_id": SESSION_TWIN_RUN_ID,
        "role": "worker",
        "status": "completed",
        "created_at": "2026-11-20T09:30:00+00:00",
        "session_id": WORKER_SESSION_ID,
        "claude_session_id": WORKER_ENGINE_SESSION_ID,
    }
    runs = FIXTURE_RUNS + [twin_row]
    document = _document(ARCHITECT_RUN_ID, runs=runs)
    reasons = {
        str(entry["run_id"]): entry["reason"] for entry in document["unresolved_runs"]
    }
    assert reasons[SESSION_TWIN_RUN_ID] == (
        "the run carries no mission_id and no task_id (legacy row without lineage refs)"
    ), "the twin row was placed by its session id alone"
    resolved_ids = {str(entry["run_id"]) for entry in document["runs"]}
    assert SESSION_TWIN_RUN_ID not in resolved_ids, (
        "the twin row silently joined the resolved runs"
    )
    assert not any(
        SESSION_TWIN_RUN_ID in chain["run_ids"] for chain in document["attempt_chains"]
    ), "the twin row joined an attempt chain of the fixture graph"
    assert SESSION_TWIN_RUN_ID in document["manifest"]["run_ids"]["excluded"], (
        "the manifest lists the twin row as included"
    )
    assert document["completeness"]["unresolved_run_count"] == UNRESOLVED_TOTAL + 1, (
        "the twin row changed no unresolved count"
    )
    markdown = _markdown(ARCHITECT_RUN_ID, runs=runs)
    assert f"- `{SESSION_TWIN_RUN_ID}` (" in markdown, (
        "the report does not name the unresolved twin row"
    )


def test_a_dropped_task_link_goes_to_the_unresolved_list() -> None:
    base_document = _document(ARCHITECT_RUN_ID)
    retry_worker = _chains_of(base_document, MIXED_SESSION_TASK_ID)[1]["worker_run_id"]
    runs = [dict(run) for run in FIXTURE_RUNS]
    for run in runs:
        if run["run_id"] == retry_worker:
            run["task_id"] = None
    document = _document(ARCHITECT_RUN_ID, runs=runs)
    reasons = {
        str(entry["run_id"]): entry["reason"] for entry in document["unresolved_runs"]
    }
    expected_reason = (
        f"mission {FIXTURE_MISSION['mission_id']} referenced by a non-architect "
        "run with no task_id"
    )
    assert reasons[retry_worker] == expected_reason, (
        "the row with the dropped task link was placed silently"
    )
    resolved_ids = {str(entry["run_id"]) for entry in document["runs"]}
    assert retry_worker not in resolved_ids, "the dropped link was resolved anyway"
    assert retry_worker not in document["manifest"]["run_ids"]["included"], (
        "the manifest includes the row whose task link is missing"
    )
    assert retry_worker in document["manifest"]["run_ids"]["excluded"], (
        "the manifest does not exclude the row whose task link is missing"
    )
    verdict_ids = {
        str(run["run_id"])
        for run in FIXTURE_RUNS
        if run["role"] == "reviewer" and run["task_id"] == MIXED_SESSION_TASK_ID
    }
    kept_run_ids = {
        run_id
        for chain in _chains_of(document, MIXED_SESSION_TASK_ID)
        for run_id in chain["run_ids"]
    }
    assert retry_worker not in kept_run_ids, (
        "the row with the dropped task link still chains to its task"
    )
    assert verdict_ids <= kept_run_ids, (
        "the verdicts of the task vanished with its dropped task link"
    )
    assert document["completeness"]["unresolved_run_count"] == UNRESOLVED_TOTAL + 1, (
        "the dropped link added no unresolved record"
    )
    markdown = _markdown(ARCHITECT_RUN_ID, runs=runs)
    assert f"- `{retry_worker}` (" in markdown, (
        "the report does not name the row with the dropped task link"
    )


def test_completeness_names_a_parent_ref_no_run_row_provides() -> None:
    base_document = _document(ARCHITECT_RUN_ID)
    retry_worker = _chains_of(base_document, MIXED_SESSION_TASK_ID)[1]["worker_run_id"]
    runs = [dict(run) for run in FIXTURE_RUNS]
    for run in runs:
        if run["run_id"] == retry_worker:
            run["parent_run"] = MISSING_PARENT_RUN_ID
    document = _document(ARCHITECT_RUN_ID, runs=runs)
    entry = next(
        run_entry for run_entry in document["runs"] if run_entry["run_id"] == retry_worker
    )
    assert entry["links"]["parent_run_id"] == MISSING_PARENT_RUN_ID, (
        "the parent ref of the row was rewritten"
    )
    assert entry["links"]["parent_known"] is False, (
        "a parent ref pointing at no run was trusted"
    )
    assert entry["links"]["task_known"] is True, (
        "the task link of the row survived only by accident"
    )
    assert document["completeness"]["orphan_parent_refs"] == [MISSING_PARENT_RUN_ID], (
        "completeness does not name the parent run no row provides"
    )
    assert MISSING_PARENT_RUN_ID not in _run_ids(document), (
        "the missing parent run joined the graph"
    )


def test_pagination_counts_add_up_when_a_received_row_has_no_run_id() -> None:
    document = _document(
        ARCHITECT_RUN_ID,
        _event_page,
        runs=FIXTURE_RUNS + [RUN_ROW_WITHOUT_ID],
    )
    pagination = document["manifest"]["pagination"]
    completeness = document["completeness"]
    received_rows = TOTAL_RUN_ROWS + 1
    assert pagination["run_rows_received"] == received_rows, (
        "the manifest did not count the received run row"
    )
    assert pagination["run_rows_included"] == TOTAL_RUN_ROWS - UNRESOLVED_TOTAL
    assert pagination["run_rows_excluded"] == UNRESOLVED_TOTAL
    assert pagination["run_rows_without_run_id"] == 1, (
        "the row without a run_id is not counted as cut out"
    )
    assert (
        pagination["run_rows_included"]
        + pagination["run_rows_excluded"]
        + pagination["run_rows_without_run_id"]
        == received_rows
    ), "the pagination counts do not add up to the rows received"
    assert pagination["run_rows_all_included"] is False, (
        "the manifest calls a graph cut by the pagination bound fully included"
    )
    assert pagination["event_streams_expected"] == received_rows, (
        "the pagination did not count the event stream of the received row"
    )
    assert pagination["event_streams_read"] == received_rows, (
        "the event stream of the received row was not read"
    )
    assert pagination["event_pages_read"] == received_rows * (EVENTS_PER_RUN + 1), (
        "the pagination did not count the event pages of the received row"
    )
    assert completeness["run_count"] == received_rows, (
        "completeness dropped the received run row"
    )
    assert completeness["total_event_count"] == received_rows * EVENTS_PER_RUN, (
        "the event count of the received row is missing from completeness"
    )
    assert any(
        entry.get("reason") == "the run row has no run_id to join by"
        for entry in document["unresolved_runs"]
    ), "the row without a run_id is not reported as unresolved"


def test_one_session_holding_the_whole_graph_stays_one_attempt_chain() -> None:
    runs = _single_session_runs()
    document = _document(
        PARALLEL_ARCHITECT_RUN_ID,
        _event_page,
        runs=runs,
        plan=PARALLEL_PLAN,
    )
    chains = _chains_of(document, PARALLEL_TASK_IDS[0])
    assert len(chains) == 1, "one session split the attempt into several chains"
    chain = chains[0]
    assert chain["worker_run_id"] == SINGLE_SESSION_WORKER_RUN_ID, (
        "the single-session Worker run lost its task"
    )
    assert chain["reviewer_chain"] == list(SINGLE_SESSION_VERDICT_RUN_IDS), (
        "the single-session verdicts did not chain in the order the refs give"
    )
    assert chain["run_ids"] == [
        SINGLE_SESSION_WORKER_RUN_ID,
        *SINGLE_SESSION_VERDICT_RUN_IDS,
    ], "the single-session chain lost a member"
    completeness = document["completeness"]
    assert completeness["run_count"] == len(runs), (
        "the single-session graph counted a run twice"
    )
    assert completeness["orphan_parent_refs"] == [], (
        "the single-session chain points at a run no row provides"
    )
    assert completeness["unresolved_run_count"] == 1, (
        "the single-session Architect run was not left unresolved"
    )
    resolved_entries = [entry for entry in document["runs"]]
    assert all(
        entry["session_ids"]["runner_session_id"] == SINGLE_SESSION_ID
        for entry in resolved_entries
    ), "a run of the single-session graph carries another session id"
    assert all(
        entry["session_ids"]["engine_session_id"] == f"engine-{SINGLE_SESSION_ID}"
        for entry in resolved_entries
    ), "the engine session ids of the single-session graph differ"


def test_a_sensitive_sample_field_is_masked_and_kept_out_of_the_report() -> None:
    runs = _runs_with_sample_fields()
    document = _document(ARCHITECT_RUN_ID, runs=runs)
    entry = next(
        run_entry for run_entry in document["runs"] if run_entry["run_id"] == WORKER_RUN_ID
    )
    assert entry["sample_fields"]["sample_token"] == REDACTED_TEXT, (
        "the sensitive sample field survived the key guard"
    )
    assert entry["sample_fields"]["sample_report"] == TEST_SAMPLE_REPORT, (
        "the key guard masked a sample field whose key names no secret"
    )
    assert entry["sample_fields"]["sample_model"] == TEST_SAMPLE_MODEL, (
        "the key guard masked a sample field whose key names no secret"
    )
    dumped = json.dumps(document)
    assert TEST_SAMPLE_SECRET not in dumped, (
        "the raw sample value still sits in the document"
    )
    assert TEST_SAMPLE_REPORT in dumped, "the redaction dropped a safe sample value"
    redaction = document["manifest"]["redaction"]
    assert redaction["key_guard_redactions"] == 1, (
        "the redaction summary did not count the masked sample value"
    )
    assert redaction["sensitive_keys_hit"] == ["sample_token"], (
        "the redaction summary names a key the guard did not hit"
    )
    markdown = _markdown(ARCHITECT_RUN_ID, runs=runs)
    assert TEST_SAMPLE_SECRET not in markdown, (
        "the report prints the sample value the key guard masked"
    )
    assert "(1 by key guard, 0 in event payloads)" in markdown, (
        "the report does not count the sample field the key guard masked"
    )


def test_markdown_header_names_the_client_of_the_run_source() -> None:
    from ahawr_runner.export import run_markdown

    for source, label in (("opencode", "OpenCode"), ("codex", "Codex"), ("hermes", "Hermes"),
                          ("claude-code", "Claude Code"), ("", "Claude Code")):
        text = run_markdown({"run_id": "run_x", "source": source}, [])
        assert f"- **Source:** {label}" in text, (source, text[:200])
