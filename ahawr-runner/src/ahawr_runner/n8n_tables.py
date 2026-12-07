"""The n8n Data Tables the board reads, found by their name: every install gets its own table ids,
and the workflows already look the tables up by these names."""

from __future__ import annotations

import logging
from typing import Any

log = logging.getLogger(__name__)

PHYSICAL_PREFIX = "data_table_user_"
#: role -> the names the table may carry in n8n
TABLE_NAMES: dict[str, tuple[str, ...]] = {
    "missions": ("missions",),
    "task_state": ("Autonomous Agent Task State",),
    "task_attempts": ("Autonomous Agent Task Attempts",),
    "hermes_config": ("hermes_config", "hermes config"),
    "live_state": ("Autonomous Agent Live State",),
}


def find_tables(conn: Any) -> dict[str, str]:
    """role -> physical table name, only for the roles found; a caller keeps its default for the
    others. A name carried by two tables is not guessed."""
    import psycopg

    wanted = [name for names in TABLE_NAMES.values() for name in names]
    try:
        rows = conn.execute(
            "SELECT id, name FROM public.data_table WHERE name = ANY(%s)", (wanted,)
        ).fetchall()
    except psycopg.Error as exc:
        log.warning("n8n data tables not listed: %s", exc)
        return {}
    ids: dict[str, list[str]] = {}
    for row in rows or []:
        ids.setdefault(str(row.get("name")), []).append(str(row.get("id")))
    found: dict[str, str] = {}
    for role, names in TABLE_NAMES.items():
        matches = [table_id for name in names for table_id in ids.get(name, [])]
        if len(matches) == 1:
            found[role] = PHYSICAL_PREFIX + matches[0]
        elif matches:
            log.warning("n8n data table %r: %d tables carry its name", role, len(matches))
    return found
