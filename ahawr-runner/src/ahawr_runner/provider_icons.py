"""Custom provider icons the operator attaches in the dashboard: data URLs in one JSON file
beside the provider keys, so board.providers needs no new column."""

from __future__ import annotations

import base64
import binascii
import json
import os
import tempfile
import threading
from pathlib import Path

ICONS_FILE_NAME = "provider-icons.json"
ICON_MAX_BYTES = 128 * 1024
#: media type -> the leading bytes of such a file
ICON_SIGNATURES: dict[str, tuple[bytes, ...]] = {
    "image/png": (b"\x89PNG\r\n\x1a\n",),
    "image/jpeg": (b"\xff\xd8\xff",),
    "image/webp": (b"RIFF",),
    # an SVG is only ever shown through <img>, which runs no script of it
    "image/svg+xml": (b"<",),
}


def check_icon(value: object) -> str:
    """The data URL as it may be stored, or ValueError with the reason."""
    if not isinstance(value, str) or not value.startswith("data:"):
        raise ValueError("data_url must be a data: URL of an image")
    media, separator, payload = value.removeprefix("data:").partition(";base64,")
    if not separator or media not in ICON_SIGNATURES:
        raise ValueError(f"data_url must be base64 of one of {', '.join(ICON_SIGNATURES)}")
    try:
        raw = base64.b64decode(payload, validate=True)
    except binascii.Error as exc:
        raise ValueError(f"data_url is not valid base64: {exc}") from exc
    if len(raw) > ICON_MAX_BYTES:
        raise ValueError(f"the icon must be at most {ICON_MAX_BYTES // 1024} KB")
    head = raw.lstrip() if media == "image/svg+xml" else raw
    if not head.startswith(ICON_SIGNATURES[media]):
        raise ValueError(f"the file is not {media}")
    return value


class ProviderIcons:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = threading.Lock()

    def all(self) -> dict[str, str]:
        if not self._path.exists():
            return {}
        try:
            data: dict[str, str] = json.loads(self._path.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise RuntimeError(f"icons file is not valid JSON: {self._path}") from exc
        return data

    def set(self, provider: str, data_url: object) -> None:
        checked = check_icon(data_url)
        with self._lock:
            self._save({**self.all(), provider: checked})

    def delete(self, provider: str) -> None:
        with self._lock:
            icons = self.all()
            if icons.pop(provider, None) is not None:
                self._save(icons)

    def _save(self, icons: dict[str, str]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(dir=self._path.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(icons, handle, sort_keys=True)
            os.replace(temp_name, self._path)
        except BaseException:
            Path(temp_name).unlink(missing_ok=True)
            raise
