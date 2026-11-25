"""The tracker interface. Skills and the CLI never know which tracker they talk to."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from ..model import Change, Draft, Iteration, User, WorkItem


@dataclass
class SearchQuery:
    text: str | None = None
    service: str | None = None
    state: str | None = None
    type: str | None = None
    limit: int = 20
    include_done: bool = False


class Tracker(Protocol):
    name: str

    # reads (read-only key)
    def whoami(self) -> User: ...
    def search(self, q: SearchQuery) -> list[WorkItem]: ...
    def get(self, item_id: str) -> WorkItem: ...
    def my_items(self, state: str | None = None, iteration: str | None = None) -> list[WorkItem]: ...
    def iteration(self, which: str = "current") -> Iteration | None: ...

    # planning (read-only key): resolve and check, return a JSON-safe operation
    def plan_create(self, draft: Draft) -> dict: ...
    def plan_update(self, item_id: str, change: Change) -> dict: ...

    # writes (full-access key), only from `sre apply`
    def apply(self, op: dict) -> dict: ...

    # no delete, now or later
