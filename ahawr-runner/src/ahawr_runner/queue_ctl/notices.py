"""Notice helpers of data-tables/ops/notify.py: the mission tag, the tag line, the Markdown escape.

Copied with the same texts. Sending goes through an injected sender callable; the transport
(n8n webhook, token, chat id) belongs to the caller, so nothing is read from the environment here.
No existing runner helper fits as the transport: Notifier.send (guards.py) is async and posts to
the Telegram bot API with its own variables, while notify.py posts {chat_id, text} to the n8n
webhook "AHAWR Queue Alert".
"""

from __future__ import annotations

import contextlib
import logging
import re
from collections.abc import Callable, Iterable, Mapping
from typing import Any

logger = logging.getLogger("ahawr_runner.queue_ctl.notices")

TAG_PREFIX = "📌 "
TAG_SEPARATOR = " · "
STARTED_RE = re.compile(r"started (\S+) \(run \d+")
# the Telegram node parses Markdown: a stray mark makes Telegram answer 400 and the notice is lost
MARKDOWN_ESCAPE = str.maketrans({"_": "-", "*": "", "`": "'", "[": "(", "]": ")"})

Sender = Callable[[str], bool]


def tag_from_row(row: Mapping[str, Any]) -> str:
    """"📌 mission · Txxx" of the active state row (keys: k = state key, i = task index)."""
    task = ""
    with contextlib.suppress(KeyError, TypeError, ValueError):
        task = f"{TAG_SEPARATOR}T{int(row['i']) + 1:03d}"
    return TAG_PREFIX + str(row["k"]) + task


def tag_from_log(lines: Iterable[str]) -> str:
    """Fallback without the database: the last "started <mission>" line of real_queue.log."""
    last = ""
    for line in lines:
        found = STARTED_RE.search(line)
        if found:
            last = found.group(1)
    return TAG_PREFIX + last if last else ""


def compose_notice(text: str, tag: str) -> str:
    """Prepend the tag line unless the mission is already named in the text."""
    if tag and tag.split(TAG_SEPARATOR)[0][2:] not in text:
        text = tag + "\n" + text
    return text.translate(MARKDOWN_ESCAPE)


def send_notice(sender: Sender, text: str, tag: str = "") -> bool:
    """Send the composed notice through the sender. Never raises: a failed notice returns False."""
    try:
        return bool(sender(compose_notice(text, tag)))
    except Exception:
        logger.exception("notice sender failed")
        return False
