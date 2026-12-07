"""Secret redaction in the run and session Markdown export.

The fixtures carry fake values for every category the export has to mask:
env assignments, provider API keys, loose tokens, auth headers, bearer
values, password assignments, DSNs and cookie values. Each test asserts the
fake value is gone, the placeholder is there, and ordinary prompt, answer
and command data survive. No real credential appears in the fixtures or in
any expected output string.
"""

from __future__ import annotations

from typing import Any

from ahawr_runner import export
from ahawr_runner.provider_secrets import REDACTED_TEXT

FAKE_API_KEY = "sk-fake-export-key-0123456789"
FAKE_GITHUB_TOKEN = "ghp_fakeexporttoken0123456789"
FAKE_PASSWORD = "fake-pass-0002"
FAKE_BEARER = "fake.token-value-0123"
FAKE_COOKIE = "fake-cookie-value-01"
FAKE_DSN = f"postgresql://appuser:{FAKE_PASSWORD}@db.internal.test/mission"

FAKE_SECRETS = (FAKE_API_KEY, FAKE_GITHUB_TOKEN, FAKE_PASSWORD, FAKE_BEARER, FAKE_COOKIE)

BENIGN_PROMPT = (
    "Fix the flaky export test, run the targeted pytest check and quote the "
    "diff lines changed; keep the queue untouched."
)
BENIGN_RESULT = "3 tests pass, no regressions, the report is written."

CATEGORY_TRACES = [
    ("env assignment", f"OPENAI_API_KEY={FAKE_API_KEY} exported on stderr"),
    ("provider api key", f"the mock runner echoed {FAKE_API_KEY} in the notes"),
    ("loose token", f"worker stored {FAKE_GITHUB_TOKEN} in the notes"),
    ("password assignment", f"worker stored password={FAKE_PASSWORD}"),
    ("dsn", FAKE_DSN),
    ("auth header", f"request rejected Authorization: Bearer {FAKE_BEARER}"),
    ("cookie value", f"response sent Set-Cookie: session={FAKE_COOKIE}; Path=/"),
]


def _fixture_run(run_id: str) -> dict[str, Any]:
    return {
        "run_id": run_id,
        "title": "Secret fixture run",
        "role": "worker",
        "source": "claude-code",
        "status": "failed",
        "error": {"code": "env", "message": f"DATABASE_URL={FAKE_DSN}"},
    }


def _fixture_entries() -> list[dict[str, Any]]:
    return [
        {"kind": "prompt", "text": BENIGN_PROMPT, "step": 1, "seq": 1},
        {
            "kind": "tool_use",
            "id": "tu-1",
            "name": "Bash",
            "input": {
                "command": (
                    f"export OPENAI_API_KEY={FAKE_API_KEY} && curl -s -H "
                    f"'Authorization: Bearer {FAKE_BEARER}' https://api.internal.test/v1"
                )
            },
        },
        {
            "kind": "tool_result",
            "id": "tu-1",
            "text": f"HTTP 200 OK\nSet-Cookie: session={FAKE_COOKIE}; Path=/",
            "is_error": False,
        },
        {
            "kind": "thinking",
            "step": 1,
            "text": f"do not paste password={FAKE_PASSWORD} into the report",
        },
        {"kind": "text", "text": BENIGN_RESULT, "step": 1},
        {
            "kind": "retry",
            "attempt": 1,
            "max_retries": 3,
            "status": 401,
            "error": f"Authorization: Bearer {FAKE_BEARER} rejected",
        },
        {
            "kind": "result",
            "subtype": "error",
            "is_error": True,
            "text": f"auth failed: {FAKE_GITHUB_TOKEN} revoked",
            "num_turns": 2,
        },
        {
            "kind": "end",
            "status": "failed",
            "error_code": "auth",
            "error": f"password={FAKE_PASSWORD} rejected",
            "stderr_tail": f"provider echoed {FAKE_API_KEY} on stderr",
        },
    ]


def test_named_function_masks_every_secret_category() -> None:
    for label, trace in CATEGORY_TRACES:
        redacted = export.redact_export_text(trace)
        for secret in FAKE_SECRETS:
            assert secret not in redacted, f"{label}: {secret!r} survived"
        assert REDACTED_TEXT in redacted, f"{label}: no placeholder"
    leaked = f"OPENAI_API_KEY={FAKE_API_KEY} exported on stderr"
    expected = f"OPENAI_API_KEY={REDACTED_TEXT} exported on stderr"
    assert export.redact_export_text(leaked) == expected


def test_named_function_keeps_ordinary_text_untouched() -> None:
    ordinary = (
        BENIGN_PROMPT,
        BENIGN_RESULT,
        "Step 1 · 250 ms · in 20.0K · out 30 · stop",
        "python -m pytest tests/test_export.py -q --no-cov",
        "**Tool `Bash`** — 12 ms ✕ error",
    )
    for line in ordinary:
        assert export.redact_export_text(line) == line


def test_run_markdown_scrubs_events_errors_and_commands() -> None:
    markdown = export.run_markdown(_fixture_run("r-secret-fixture"), _fixture_entries())
    for secret in FAKE_SECRETS:
        assert secret not in markdown, f"run report leaked {secret!r}"
    assert REDACTED_TEXT in markdown
    assert BENIGN_PROMPT in markdown, "ordinary prompt data was dropped"
    assert BENIGN_RESULT in markdown, "ordinary answer data was dropped"
    assert "HTTP 200 OK" in markdown, "the plain status line was dropped"
    assert "https://api.internal.test/v1" in markdown, "the plain URL was dropped"
    assert "OPENAI_API_KEY=" in markdown, "the env name must stay visible"
    assert "DATABASE_URL=" in markdown, "the run error key name must stay visible"
    assert "Authorization: Bearer [REDACTED]" in markdown
    assert "## Turn 1" in markdown


def test_session_markdown_scrubs_the_same_values() -> None:
    session = export.session_markdown(
        "s-secret-fixture",
        [
            {"run": _fixture_run("r-secret-a"), "events": _fixture_entries()},
            {"run": _fixture_run("r-secret-b"), "events": _fixture_entries()},
        ],
    )
    for secret in FAKE_SECRETS:
        assert secret not in session, f"session report leaked {secret!r}"
    assert REDACTED_TEXT in session
    assert BENIGN_PROMPT in session
