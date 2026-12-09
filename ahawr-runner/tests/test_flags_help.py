"""Every feature flag has the text the Flags tab shows for it.

The tab lists the flags of features_defaults.json by itself; the description under a flag is the
i18n key ``flags.help.<name>``.  A flag without it would show "No description yet.", so a new
flag is not complete until the key exists in both languages and in BUNDLED_EN."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

SOURCE = Path(__file__).parent.parent / "src" / "ahawr_runner"
FLAGS = sorted(json.loads((SOURCE / "features_defaults.json").read_text("utf-8"))["features"])
BUNDLED = (SOURCE / "board_i18n.js").read_text("utf-8")


def _table(language: str) -> dict[str, str]:
    table: dict[str, str] = json.loads((SOURCE / f"board_i18n_{language}.json").read_text("utf-8"))
    return table


@pytest.mark.parametrize("flag", FLAGS)
def test_flag_has_a_description_in_both_languages(flag: str) -> None:
    key = f"flags.help.{flag}"
    for language in ("en", "ru"):
        assert _table(language).get(key, "").strip(), (
            f"{key} is missing in board_i18n_{language}.json: the Flags tab needs a description "
            "of every flag"
        )
    assert f'"{key}"' in BUNDLED, f"{key} is missing in BUNDLED_EN of board_i18n.js"


@pytest.mark.parametrize("key", [f"flags.group.{name}" for name in
                                  ("plan", "engines", "ui", "stats", "ops", "other", "count")])
def test_group_titles_exist_in_both_languages(key: str) -> None:
    for language in ("en", "ru"):
        assert _table(language).get(key, "").strip(), (
            f"{key} is missing in board_i18n_{language}.json"
        )
    assert f'"{key}"' in BUNDLED
