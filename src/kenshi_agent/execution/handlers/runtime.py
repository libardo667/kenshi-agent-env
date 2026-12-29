"""Zero-input runtime operation handlers."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol, cast

from ...core.observation import Observation
from ...core.operation import (
    Action,
    NoopAction,
    PauseAction,
    SetSpeedAction,
    StopAction,
    WaitAction,
)
from ...core.transport import (
    ActionReceipt,
    CommandDispatchContext,
    Transition,
)
from ...input_boundary import ExecutionToken
from ...operation_definitions import BoundOperation
from ...squad_alarm import squad_alarm
from ..types import (
    ActiveOperation,
    OperationContext,
    OperationHandler,
    OperationResult,
    OperationStatus,
)
from .kenshi_surface import KenshiControlSurface


class RuntimeMechanicsPort(Protocol):
    async def pause(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition: ...

    async def control_pause(
        self, action: PauseAction, *, command: CommandDispatchContext
    ) -> Transition:
        """Pause or resume under supervisor/control-ownership authority."""
        ...

    async def set_speed(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition: ...

    async def wait(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition: ...


@dataclass(frozen=True, slots=True)
class NoopHandler:
    async def execute(
        self,
        bound: BoundOperation,
        context: OperationContext,
    ) -> OperationResult:
        action = cast(NoopAction, bound.operation)
        observation = context.world.latest
        if observation is None:
            raise RuntimeError("No current observation is available for noop.")
        return OperationResult(
            status=OperationStatus.SUCCEEDED,
            observation=observation,
            reason=action.reason,
            transition=_transition(
                action,
                observation,
                executed=True,
                terminated=False,
            ),
        )

    async def cancel(
        self,
        active: ActiveOperation,
        context: OperationContext,
    ) -> OperationResult:
        return _cancelled(active, context, "Noop was cancelled before completion.")


@dataclass(frozen=True, slots=True)
class StopHandler:
    async def execute(
        self,
        bound: BoundOperation,
        context: OperationContext,
    ) -> OperationResult:
        action = cast(StopAction, bound.operation)
        observation = context.world.latest
        if observation is None:
            raise RuntimeError("No current observation is available for stop.")
        return OperationResult(
            status=OperationStatus.SUCCEEDED,
            observation=observation,
            reason=action.reason,
            transition=_transition(
                action,
                observation,
                executed=False,
                terminated=True,
            ),
            terminated=True,
        )

    async def cancel(
        self,
        active: ActiveOperation,
        context: OperationContext,
    ) -> OperationResult:
        return _cancelled(active, context, "Stop was cancelled before completion.")


@dataclass(frozen=True, slots=True)
class RuntimeControlHandler:
    operation: Callable[..., Awaitable[Transition]]

    async def execute(
        self,
        bound: BoundOperation,
        context: OperationContext,
    ) -> OperationResult:
        action = cast(PauseAction | SetSpeedAction | WaitAction, bound.operation)
        if context.command is None:
            raise RuntimeError("Runtime control has no command authority.")
        transition = await self.operation(
            action,
            command=context.command,
            token=context.token,
        )
        accepted = transition.receipt.accepted or transition.receipt.executed
        return OperationResult(
            status=(OperationStatus.SUCCEEDED if accepted else OperationStatus.REJECTED),
            observation=transition.observation,
            reason=transition.receipt.message,
            transition=transition,
            terminated=transition.terminated,
            success=transition.success,
        )

    async def cancel(
        self,
        active: ActiveOperation,
        context: OperationContext,
    ) -> OperationResult:
        return _cancelled(active, context, "Runtime control was cancelled.")


@dataclass(frozen=True, slots=True)
class WaitHandler:
    """Let time pass, but not while the squad is being beaten up."""

    operation: Callable[..., Awaitable[Transition]]

    async def execute(
        self,
        bound: BoundOperation,
        context: OperationContext,
    ) -> OperationResult:
        waiting = asyncio.ensure_future(
            RuntimeControlHandler(self.operation).execute(bound, context)
        )
        started = datetime.now(UTC)
        subscription = context.world.subscribe()
        update = asyncio.ensure_future(subscription.get())
        try:
            while not waiting.done():
                alarm = self._alarm(context)
                if alarm is not None:
                    return self._cut_short(bound, context, started, alarm)
                await asyncio.wait({waiting, update}, return_when=asyncio.FIRST_COMPLETED)
                if update.done():
                    if update.exception() is not None:
                        # The store closed; nothing further can be learned.
                        break
                    update = asyncio.ensure_future(subscription.get())
            return await waiting
        finally:
            subscription.close()
            for task in (waiting, update):
                task.cancel()
            await asyncio.gather(waiting, update, return_exceptions=True)

    @staticmethod
    def _alarm(context: OperationContext) -> str | None:
        decided_from = context.world.decided_from
        latest = context.world.latest
        if decided_from is None or latest is None:
            return None
        return squad_alarm(decided_from, latest)

    @staticmethod
    def _cut_short(
        bound: BoundOperation,
        context: OperationContext,
        started: datetime,
        alarm: str,
    ) -> OperationResult:
        action = cast(WaitAction, bound.operation)
        latest = context.world.latest
        assert latest is not None
        finished = datetime.now(UTC)
        reason = (
            f"Stopped waiting after {(finished - started).total_seconds():.0f} of "
            f"{action.seconds:g} seconds because {alarm}."
        )
        return OperationResult(
            status=OperationStatus.FAILED,
            observation=latest,
            reason=reason,
            transition=Transition(
                receipt=ActionReceipt(
                    action=action,
                    control_mode=latest.control_mode,
                    accepted=True,
                    executed=True,
                    dry_run=False,
                    started_at=started,
                    finished_at=finished,
                    primitive_actions=0,
                    message=reason,
                ),
                observation=latest,
                terminated=False,
                success=None,
                events=latest.events,
            ),
            pause_before_replan=(
                latest.telemetry is not None and latest.telemetry.game.paused is False
            ),
        )

    async def cancel(
        self,
        active: ActiveOperation,
        context: OperationContext,
    ) -> OperationResult:
        return _cancelled(active, context, "Waiting was cancelled.")


def _cancelled(
    active: ActiveOperation,
    context: OperationContext,
    reason: str,
) -> OperationResult:
    observation = context.world.latest or active.started_observation
    return OperationResult(
        status=OperationStatus.CANCELLED,
        observation=observation,
        reason=reason,
    )


def _transition(
    action: NoopAction | StopAction,
    observation: Observation,
    *,
    executed: bool,
    terminated: bool,
) -> Transition:
    now = datetime.now(UTC)
    return Transition(
        receipt=ActionReceipt(
            action=action,
            control_mode=observation.control_mode,
            accepted=True,
            executed=executed,
            dry_run=False,
            started_at=now,
            finished_at=now,
            primitive_actions=0,
            message=action.reason,
        ),
        observation=observation,
        terminated=terminated,
        success=None,
        events=observation.events,
    )


def runtime_handlers(port: RuntimeMechanicsPort) -> dict[str, OperationHandler]:
    return {
        "runtime.noop": NoopHandler(),
        "runtime.stop": StopHandler(),
        "runtime.pause": RuntimeControlHandler(port.pause),
        "runtime.set_speed": RuntimeControlHandler(port.set_speed),
        "runtime.wait": WaitHandler(port.wait),
    }


class KenshiRuntimeMechanics:
    """Pause, speed, and wait mechanics against a live Kenshi process."""

    _surface: KenshiControlSurface

    def __init__(self, surface: KenshiControlSurface) -> None:
        self._surface = surface

    async def pause(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition:
        return await self._surface.run_exact(
            action, command=command, token=token, receipt=self._execute_runtime_pause
        )

    async def control_pause(
        self,
        action: PauseAction,
        *,
        command: CommandDispatchContext,
    ) -> Transition:
        """Deliver the narrow pause path owned by supervision or handback."""

        return await self._surface.run_control_pause(
            action,
            command=command,
            receipt=self._execute_control_pause,
        )

    async def set_speed(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition:
        return await self._surface.run_exact(
            action, command=command, token=token, receipt=self._execute_runtime_speed
        )

    async def wait(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition:
        del token
        return await self._surface.run_without_input(
            action, command=command, receipt=self._execute_runtime_wait
        )

    async def _execute_runtime_wait(
        self, action: Action, started: datetime, command: CommandDispatchContext | None
    ) -> ActionReceipt:
        del command
        typed = cast(WaitAction, action)
        await asyncio.sleep(typed.seconds)
        return ActionReceipt(
            action=typed,
            accepted=True,
            executed=True,
            dry_run=False,
            started_at=started,
            finished_at=datetime.now(UTC),
            primitive_actions=0,
            message=f"Observed without input for {typed.seconds:.2f} seconds.",
        )

    async def _execute_runtime_pause(
        self, action: Action, started: datetime, command: CommandDispatchContext | None
    ) -> ActionReceipt:
        del command
        return await self._pause_receipt(
            cast(PauseAction, action),
            started,
            safety=False,
        )

    async def _execute_control_pause(
        self, action: Action, started: datetime, command: CommandDispatchContext | None
    ) -> ActionReceipt:
        del command
        return await self._pause_receipt(
            cast(PauseAction, action),
            started,
            safety=True,
        )

    async def _pause_receipt(
        self,
        action: PauseAction,
        started: datetime,
        *,
        safety: bool,
    ) -> ActionReceipt:
        paused = (
            self._surface.last_observation.telemetry.game.paused
            if self._surface.last_observation is not None
            and self._surface.last_observation.telemetry is not None
            else None
        )
        if paused is action.paused:
            return ActionReceipt(
                action=action,
                accepted=True,
                executed=True,
                dry_run=False,
                started_at=started,
                finished_at=datetime.now(UTC),
                primitive_actions=0,
                message=f"Kenshi already reports paused={action.paused}.",
            )
        if paused is None:
            raise RuntimeError(
                "Refusing to change Kenshi pause because the current pause state is unknown."
            )
        primitive_count, pause_control = await self._surface.apply_pause_request(
            action.paused,
            safety=safety,
        )
        return ActionReceipt(
            action=action,
            accepted=True,
            executed=True,
            dry_run=False,
            started_at=started,
            finished_at=datetime.now(UTC),
            primitive_actions=primitive_count,
            message=(
                f"Used {pause_control} to request paused={action.paused}. "
                "A later observation must confirm the state."
            ),
        )

    async def _execute_runtime_speed(
        self, action: Action, started: datetime, command: CommandDispatchContext | None
    ) -> ActionReceipt:
        del command
        typed = cast(SetSpeedAction, action)
        return await self._surface.apply_playback_speed(typed, started)
