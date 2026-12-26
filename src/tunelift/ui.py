"""How the core talks to a person. The CLI implements this now; an app can supply its own."""

from __future__ import annotations

from typing import Protocol


class UI(Protocol):
    def info(self, message: str) -> None: ...
    def warn(self, message: str) -> None: ...
    def progress(self, done: int, total: int, label: str) -> None: ...
