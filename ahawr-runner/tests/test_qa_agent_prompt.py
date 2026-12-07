"""Tests for the deterministic qa_agent prompt builder: required content, the
named size limit, the missing-screen marker, and the target section of the app."""

from __future__ import annotations

from ahawr_runner.qa_agent_prompt import (
    PROMPT_CUT_MARKER,
    PROMPT_MAX_CHARS,
    build_qa_agent_prompt,
)

CONTRACT_TEXT = """\
# Board: providers

## Providers page
- Open: route /providers, viewport 1280x800
- Layout: cards in a row
- Reference image: providers-reference.png
- C1: every provider card shows its connection name
- C2: the header has exactly one Delete provider button per card
- C3: the list shows no rows while there is no provider in the database
"""

SCHEMA = (
    "[{\"item\": \"C1\", \"verdict\": \"pass|fail|blocked\", "
    "\"evidence\": \"screenshot file name or API line\", \"reason\": \"one sentence\"}]"
)

MANIFEST = [
    {
        "screen": "Providers page",
        "png": "run/Providers page.png",
        "dom": "run/Providers page.dom.txt",
        "error": "",
    },
    {
        "screen": "Guards detail",
        "png": "run/Guards detail.png",
        "dom": "run/Guards detail.dom.txt",
        "error": "route /guards/1 failed to load",
    },
]

REFERENCE_PATHS = [
    "contracts/ahawr-providers-ui/providers-reference.png",
    "contracts/ahawr-guards-detail/guards-reference.png",
]

APP_BASE_URL = "http://127.0.0.1:8123"

APP_TARGET_SECTION = (
    "## Target\nProject: mi-find-tracker\nScreens captured from: http://127.0.0.1:8123"
)

WRONG_APP_RULE = (
    "Every screenshot must be a page of that project's app, reached at the URL above. "
    "If the page title or the landmark named in the contract is absent from the first "
    "capture, the screens are a different app (the QA stack dashboard, whose pages are "
    "a board of mission cards and a queue) and not the app under test: report the "
    "wrong-app verdict once for the whole contract, not per item: answer every item "
    "\"blocked\" with the reason \"wrong app captured\" and never answer pass."
)

# The prompt exactly as it read before the ## Target section existed, for the same inputs:
# a contract with no Project must still build this prompt, byte for byte.
DASHBOARD_CAPTURE_PROMPT = "\n".join(
    [
        "## Design contract",
        "# Board: providers",
        "",
        "## Providers page",
        "- Open: route /providers, viewport 1280x800",
        "- Layout: cards in a row",
        "- Reference image: providers-reference.png",
        "- C1: every provider card shows its connection name",
        "- C2: the header has exactly one Delete provider button per card",
        "- C3: the list shows no rows while there is no provider in the database",
        "",
        "",
        "You are the qa_agent. Check the mission's UI against its design contract and "
        "answer every check item.",
        "",
        "## Capture manifest",
        "- Screen: Providers page",
        "  Screenshot: run/Providers page.png",
        "  DOM text: run/Providers page.dom.txt",
        "- Screen: Guards detail",
        "  Screenshot: run/Guards detail.png",
        "  Screenshot missing: route /guards/1 failed to load",
        "  DOM text: run/Guards detail.dom.txt",
        "",
        "## Reference images",
        "- contracts/ahawr-providers-ui/providers-reference.png",
        "- contracts/ahawr-guards-detail/guards-reference.png",
        "",
        "## Answer schema",
        SCHEMA,
        "",
        "## Output",
        "Read the PNG files with your Read tool. Write no files and run no commands.",
        "End with exactly ONE JSON array, one element per check item, in the items' order. "
        "Each element has the keys:",
        '  "item": the item id (for example "C1")',
        '  "verdict": "pass", "fail" or "blocked"',
        '  "evidence": the screenshot file name or the API line that proves the verdict',
        '  "reason": one sentence',
    ]
)


def test_the_prompt_carries_every_item_id_screenshot_reference_and_schema() -> None:
    prompt = build_qa_agent_prompt(CONTRACT_TEXT, MANIFEST, REFERENCE_PATHS, SCHEMA)
    for item_id in ("C1", "C2", "C3"):
        assert item_id in prompt
    for entry in MANIFEST:
        assert entry["png"] in prompt
        assert entry["dom"] in prompt
    for path in REFERENCE_PATHS:
        assert path in prompt
    assert SCHEMA in prompt


def test_a_failed_screen_is_marked_as_missing() -> None:
    prompt = build_qa_agent_prompt(CONTRACT_TEXT, MANIFEST, REFERENCE_PATHS, SCHEMA)
    assert "Guards detail" in prompt
    assert "Guards detail.png" in prompt
    assert "Screenshot missing: route /guards/1 failed to load" in prompt
    # the clean screen is listed before the failing one and carries no missing marker
    clean_part = prompt.split("## Capture manifest")[1].split("Guards detail")[0]
    assert "Screenshot missing:" not in clean_part


def test_the_same_input_gives_the_same_prompt() -> None:
    first = build_qa_agent_prompt(CONTRACT_TEXT, MANIFEST, REFERENCE_PATHS, SCHEMA)
    second = build_qa_agent_prompt(CONTRACT_TEXT, MANIFEST, REFERENCE_PATHS, SCHEMA)
    assert first == second


def test_the_prompt_stays_within_the_named_size_limit() -> None:
    manifest = [
        {"screen": "Screen", "png": "run/Screen.png", "dom": "run/Screen.dom.txt", "error": ""}
    ]
    huge_contract = "# Board\n" + "\n".join(f"- C{i}: item {i}" for i in range(1, 4000))
    prompt = build_qa_agent_prompt(huge_contract, manifest, REFERENCE_PATHS, SCHEMA)
    assert len(prompt) <= PROMPT_MAX_CHARS
    assert PROMPT_CUT_MARKER in prompt


def test_the_target_section_names_the_project_and_the_captured_app() -> None:
    prompt = build_qa_agent_prompt(
        CONTRACT_TEXT,
        MANIFEST,
        REFERENCE_PATHS,
        SCHEMA,
        project="mi-find-tracker",
        base_url="http://127.0.0.1:8123",
    )
    assert APP_TARGET_SECTION in prompt
    # the target comes after the header and before the screens it applies to
    assert prompt.index("## Target") < prompt.index("## Capture manifest")


def test_the_target_section_carries_the_wrong_app_landmark_rule() -> None:
    prompt = build_qa_agent_prompt(
        CONTRACT_TEXT,
        MANIFEST,
        REFERENCE_PATHS,
        SCHEMA,
        project="audio-translation",
        base_url="http://127.0.0.1:8123",
    )
    assert "Every screenshot must be a page of that project's app" in prompt
    assert '"wrong app captured"' in prompt
    assert "never answer pass" in prompt
    # the rule is tied to the first capture and applied once for the whole contract
    assert "page title or the landmark named in the contract is absent from the first" in prompt
    assert "wrong-app verdict once for the whole contract, not per item" in prompt
    # the rule sits in the target section, before the screens it guards
    assert prompt.index("wrong app captured") < prompt.index("## Capture manifest")


def test_a_prompt_without_a_target_is_the_prompt_of_the_dashboard_capture() -> None:
    plain = build_qa_agent_prompt(CONTRACT_TEXT, MANIFEST, REFERENCE_PATHS, SCHEMA)
    with_empty_target = build_qa_agent_prompt(
        CONTRACT_TEXT,
        MANIFEST,
        REFERENCE_PATHS,
        SCHEMA,
        project="",
        base_url="",
    )
    assert plain == with_empty_target
    assert "## Target" not in plain
    assert "wrong app" not in plain


def test_a_project_contract_names_the_project_and_its_base_url_in_the_prompt() -> None:
    prompt = build_qa_agent_prompt(
        CONTRACT_TEXT,
        MANIFEST,
        REFERENCE_PATHS,
        SCHEMA,
        project="audio-translation",
        base_url=APP_BASE_URL,
    )
    assert f"Project: audio-translation\nScreens captured from: {APP_BASE_URL}" in prompt
    # the target section sits between the header and the manifest it guards
    assert prompt.index("## Target") < prompt.index("## Capture manifest")


def test_the_wrong_app_rule_is_given_exactly_once_in_the_prompt() -> None:
    prompt = build_qa_agent_prompt(
        CONTRACT_TEXT,
        MANIFEST,
        REFERENCE_PATHS,
        SCHEMA,
        project="audio-translation",
        base_url=APP_BASE_URL,
    )
    assert prompt.count(WRONG_APP_RULE) == 1
    assert prompt.count("wrong app captured") == 1
    assert prompt.count("wrong-app") == 1
    assert prompt.count("## Target") == 1


def test_a_contract_without_a_project_builds_the_pinned_dashboard_capture_prompt() -> None:
    prompt = build_qa_agent_prompt(CONTRACT_TEXT, MANIFEST, REFERENCE_PATHS, SCHEMA)
    assert prompt == DASHBOARD_CAPTURE_PROMPT
    assert "## Target" not in prompt
    assert "wrong app" not in prompt


def test_a_target_needs_both_the_project_and_the_base_url() -> None:
    plain = build_qa_agent_prompt(CONTRACT_TEXT, MANIFEST, REFERENCE_PATHS, SCHEMA)
    project_only = build_qa_agent_prompt(
        CONTRACT_TEXT,
        MANIFEST,
        REFERENCE_PATHS,
        SCHEMA,
        project="audio-translation",
        base_url="",
    )
    url_only = build_qa_agent_prompt(
        CONTRACT_TEXT,
        MANIFEST,
        REFERENCE_PATHS,
        SCHEMA,
        project="",
        base_url=APP_BASE_URL,
    )
    assert project_only == plain
    assert url_only == plain
    assert "## Target" not in project_only
    assert "## Target" not in url_only
