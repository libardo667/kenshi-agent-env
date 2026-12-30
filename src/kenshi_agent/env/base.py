from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Protocol

from ..core.observation import Observation
from ..core.operation import Action
from ..core.transport import CommandDispatchContext, Transition
from ..final_safe_state import FinalSafeStateOutcome


class Recording(Protocol):
    """A world that already happened, and moves only when the agent has chosen."""

    @property
    def at_end(self) -> bool: ...

    @property
    def choices_passed(self) -> int: ...

    def to_next_choice(self, *, later: bool) -> list[Observation]:
        """Move on to where the recorded agent chose next; return all it saw on the way."""
        ...

    def rehearse(
        self, action: Action, *, command: CommandDispatchContext
    ) -> tuple[Transition, list[Observation]]:
        """Give an order nobody carries out, and move on; return all seen on the way."""
        ...


class AgentEnvironment(ABC):
    @property
    def recording(self) -> Recording | None:
        """The recording this world is played from; None if it moves by itself."""

        return None

    @abstractmethod
    async def reset(self, *, seed: int | None = None) -> Observation:
        raise NotImplementedError

    @abstractmethod
    async def observe(self) -> Observation:
        raise NotImplementedError

    async def observe_without_capture(self) -> Observation:
        """Read current state without requesting a new visual frame when supported."""

        return await self.observe()

    def input_boundary_observation(self) -> Observation | None:
        """Return current synchronous authority for a real input lease, if any."""

        return None

    def input_boundary_max_telemetry_age_seconds(self) -> float | None:
        """Return the freshness ceiling enforced by a real input lease, if any."""

        return None

    @abstractmethod
    async def close(self) -> FinalSafeStateOutcome | None:
        raise NotImplementedError
