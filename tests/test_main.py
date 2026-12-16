"""The entry point must start on platforms without SIGPIPE, such as Windows."""

from __future__ import annotations

import signal
from typing import TYPE_CHECKING

import spotify_mcp

if TYPE_CHECKING:
    import pytest


def test_main_runs_without_sigpipe(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delattr(signal, "SIGPIPE", raising=False)
    calls: list[bool] = []
    monkeypatch.setattr(spotify_mcp.mcp, "run", lambda: calls.append(True))

    spotify_mcp.main()

    assert calls == [True]
