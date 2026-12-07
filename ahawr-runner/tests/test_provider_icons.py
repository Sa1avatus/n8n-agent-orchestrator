from __future__ import annotations

import base64
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ahawr_runner.board import InMemoryBoardStore
from ahawr_runner.board_api import add_board_routes
from ahawr_runner.board_providers_api import add_provider_routes
from ahawr_runner.features_config import FEATURE_DEFAULTS
from ahawr_runner.provider_icons import ICON_MAX_BYTES, ProviderIcons, check_icon
from ahawr_runner.provider_secrets import ProviderSecrets

HEADERS = {"X-AHAWR-Dashboard": "1"}
URL = "/api/board/providers"


def data_url(media: str, raw: bytes) -> str:
    return f"data:{media};base64," + base64.b64encode(raw).decode("ascii")


PNG = data_url("image/png", b"\x89PNG\r\n\x1a\nrest")


def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, ProviderIcons]:
    # the engine list would be asked from a runner this board does not have
    monkeypatch.setitem(FEATURE_DEFAULTS, "runner_engines", {"enabled": False})
    app = FastAPI()
    app.state.board_store = InMemoryBoardStore()
    add_board_routes(app, SimpleNamespace(providers={}))
    icons = ProviderIcons(tmp_path / "provider-icons.json")
    add_provider_routes(app, ProviderSecrets(tmp_path / "keys.json"), icons=icons)
    api = TestClient(app)
    body = {"name": "alpha", "api_type": "anthropic", "base_url": "https://a.example"}
    assert api.post(URL, json=body, headers=HEADERS).status_code == 200
    return api, icons


@pytest.mark.parametrize(
    "value",
    [
        "https://a.example/icon.png",
        data_url("text/html", b"<html>"),
        data_url("image/png", b"not a png"),
        data_url("image/png", b"\x89PNG\r\n\x1a\n" + b"0" * ICON_MAX_BYTES),
        "data:image/png;base64,***",
    ],
    ids=["url", "html", "wrong-bytes", "too-large", "bad-base64"],
)
def test_only_a_small_image_is_an_icon(value: str) -> None:
    with pytest.raises(ValueError):
        check_icon(value)


def test_with_the_flag_off_the_list_has_no_icons_and_the_routes_answer_404(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(FEATURE_DEFAULTS, "provider_cards", {"enabled": False})
    api, _ = client(tmp_path, monkeypatch)
    answer = api.get(URL).json()
    assert "cards" not in answer and "icon" not in answer["providers"][0]
    put = api.put(f"{URL}/alpha/icon", json={"data_url": PNG}, headers=HEADERS)
    assert put.status_code == 404


def test_an_icon_is_saved_listed_and_removed_with_its_provider(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    api, icons = client(tmp_path, monkeypatch)
    assert api.put(f"{URL}/alpha/icon", json={"data_url": PNG}).status_code == 403
    assert api.put(f"{URL}/alpha/icon", json={"data_url": PNG}, headers=HEADERS).status_code == 200
    listed = api.get(URL).json()
    assert listed["cards"] is True and listed["providers"][0]["icon"] == PNG
    version = listed["providers"][0]["version"]
    gone = api.delete(f"{URL}/alpha", params={"expected_version": version}, headers=HEADERS)
    assert gone.status_code == 200
    assert icons.all() == {}
