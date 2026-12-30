"""Operations against a recording, where nobody is there to carry them out.

Watching a real order means waiting for Kenshi to say how it went. A recording
never answers: it holds only what became of the orders the recorded agent gave.
So an order ends as soon as it is given, and the recording moves on to where the
recorded agent chose next. What the agent does by itself, such as looking
something up, is done as ever.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace

from ...core.observation import Observation
from ...env.base import Recording
from ...operation_definitions import BoundOperation
from ..types import (
    ActiveOperation,
    OperationContext,
    OperationHandler,
    OperationResult,
    OperationStatus,
)

ObservePassing = Callable[[Observation], None]


@dataclass(frozen=True, slots=True)
class RecordedHandler:
    recording: Recording
    own: OperationHandler
    observe_passing: ObservePassing

    async def execute(
        self,
        bound: BoundOperation,
        context: OperationContext,
    ) -> OperationResult:
        if bound.definition.emits_world_command:
            if context.command is None:
                raise RuntimeError("An order in a recording has no command authority.")
            transition, passed = self.recording.rehearse(
                bound.operation, command=context.command
            )
            self._see(passed)
            return OperationResult(
                status=OperationStatus.SUCCEEDED,
                observation=transition.observation,
                reason=transition.receipt.message,
                transition=transition,
                terminated=transition.terminated,
                success=transition.success,
            )
        result = await self.own.execute(bound, context)
        if result.terminated:
            return result
        self._see(self.recording.to_next_choice(later=False))
        latest = context.world.latest or result.observation
        ended = self.recording.at_end
        return replace(
            result,
            observation=latest,
            transition=(
                result.transition.model_copy(
                    update={"observation": latest, "terminated": ended}
                )
                if result.transition is not None
                else None
            ),
            terminated=ended,
        )

    def _see(self, passed: list[Observation]) -> None:
        # What went by still happened to the squad, and the agent hears of it.
        for observation in passed:
            self.observe_passing(observation)

    async def cancel(
        self,
        active: ActiveOperation,
        context: OperationContext,
    ) -> OperationResult:
        return await self.own.cancel(active, context)


def recorded_handlers(
    handlers: Mapping[str, OperationHandler],
    recording: Recording,
    observe_passing: ObservePassing,
) -> dict[str, OperationHandler]:
    return {
        key: RecordedHandler(recording, own, observe_passing)
        for key, own in handlers.items()
    }
