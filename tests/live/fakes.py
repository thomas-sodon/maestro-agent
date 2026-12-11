"""Remote-free VCS and recording notifier for the live suite."""

from __future__ import annotations

from typing import Any

from maestro.notifications.base import NullNotifier
from tests.component.mock_vcs import MockVCS


class FullMockVCS(MockVCS):
    """:class:`MockVCS` plus the ancestry/remote reads the loop paths need."""

    def is_ancestor(self, candidate: str, descendant: str) -> bool:
        return self._real.is_ancestor(candidate, descendant)

    def local_main_ahead_commits(self, remote: str = "origin") -> list[str]:
        return []

    def remote_refs_containing(self, commit: str, remote: str = "origin") -> list[str]:
        return []


class RecordingNotifier(NullNotifier):
    """Records plan-review and plain notifications instead of sending them."""

    def __init__(self) -> None:
        self.plans: list[dict[str, str]] = []
        self.messages: list[dict[str, Any]] = []

    async def notify_plan_for_review(
        self, plan_id: str, message: str, content_hash: str,
    ) -> None:
        self.plans.append(
            {"plan_id": plan_id, "message": message, "content_hash": content_hash},
        )

    async def notify(self, message: str, parse_mode: str | None = None) -> None:
        self.messages.append({"message": message, "parse_mode": parse_mode})
