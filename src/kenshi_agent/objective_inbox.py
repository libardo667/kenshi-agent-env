"""New objectives for a run that is already going.

``./dev objective`` leaves one in the run's folder, and this picks it up. A file
works from the other side of WSL and from another computer without the agent
having to listen for connections.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path

from pydantic import Field, ValidationError

from .core.base import StrictModel

OBJECTIVE_FILE = "objective.json"


class NewObjective(StrictModel):
    request_id: str = Field(min_length=1, max_length=64)
    objective: str = Field(min_length=1, max_length=1000)


class ObjectiveInbox:
    def __init__(self, run_dir: Path, *, poll_seconds: float = 1.0) -> None:
        self.path = run_dir / OBJECTIVE_FILE
        self.poll_seconds = poll_seconds
        self._taken: str | None = None

    def take(self) -> NewObjective | None:
        """The objective that is waiting, once for each time one is sent."""

        try:
            waiting = NewObjective.model_validate_json(self.path.read_bytes())
        except (OSError, ValidationError):
            # Nothing is there, or it cannot be read just now. The sender waits
            # to hear that it was taken, and says so if it was not.
            return None
        if waiting.request_id == self._taken:
            return None
        self._taken = waiting.request_id
        return waiting

    async def follow(self, deliver: Callable[[NewObjective], None]) -> None:
        while True:
            # The file is on the far side of WSL, which can be slow to answer.
            waiting = await asyncio.to_thread(self.take)
            if waiting is not None:
                deliver(waiting)
            await asyncio.sleep(self.poll_seconds)
