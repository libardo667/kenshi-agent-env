"""Movement, selection, travel, regroup, exit, and threat handlers."""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from typing import Any, Protocol, cast

from ... import native_commands
from ... import operation_definitions as operations
from ...config import PlanningConfig
from ...core.evidence import SemanticActionReceipt
from ...core.lifecycle import MonitorDisposition
from ...core.observation import Observation
from ...core.operation import (
    Action,
    AddSquadMemberToSelectionAction,
    AssignCharacterToPlatoonAction,
    ClearCharacterJobsAction,
    ExitCurrentBuildingAction,
    GoToPlaceAction,
    MoveInDirectionAction,
    MoveToCharacterAction,
    PauseAction,
    PerformCharacterOrderAction,
    PerformObjectOrderAction,
    RegroupWithSquadMemberAction,
    RemoveSquadMemberFromSelectionAction,
    RespondToImmediateThreatAction,
    SelectPlatoonAction,
    SelectSquadMemberExactAction,
    SetSpeedAction,
    ShiftIntoBodyAction,
    SplitCharacterToNewPlatoonAction,
    SurveyLocalResourcesAction,
    ThreatResponseStrategy,
    TravelToMapDestinationAction,
)
from ...core.telemetry import (
    ContextActionKind,
    NativeCommandAcknowledgement,
    NativeWireCommand,
)
from ...core.transport import (
    ActionReceipt,
    CommandDispatchContext,
    Transition,
)
from ...input_boundary import ExecutionToken
from ...native_results import explain_native_result
from ...operation_definitions import BoundOperation
from ...options import (
    NativeMovementAction,
    OptionLifecycleError,
    OptionStatus,
    StatefulNativeMovementOption,
    StatefulThreatResponseOption,
)
from ..monitor_types import (
    MonitoredOperation,
    MonitoredOperationResult,
    MonitorFinalizer,
)
from ..types import (
    ActiveOperation,
    OperationContext,
    OperationHandler,
    OperationResult,
    OperationStatus,
)
from .kenshi_surface import KenshiControlSurface

MovementOperation = Callable[..., Coroutine[Any, Any, Transition]]
PROSPECT_SURVEY_TERMINAL_TIMEOUT_SECONDS = 35.0
CHARACTER_ORDER_TERMINAL_TIMEOUT_SECONDS = 12.0


class MovementMechanicsPort(Protocol):
    async def select_squad_member_exact(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition: ...

    async def add_squad_member_to_selection(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition: ...

    async def remove_squad_member_from_selection(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition: ...

    async def select_platoon(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition: ...

    async def assign_character_to_platoon(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition: ...

    async def split_character_to_new_platoon(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition: ...

    async def clear_character_jobs(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition: ...

    async def move_to_character(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition: ...

    async def move_in_direction(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition: ...

    async def travel_to_map_destination(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition: ...

    async def go_to_place(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition: ...

    async def regroup_with_squad_member(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition: ...

    async def exit_current_building(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition: ...

    async def survey_local_resources(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition: ...

    async def shift_into_body(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition: ...

    async def respond_to_immediate_threat(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition: ...

    async def perform_character_order(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition: ...

    async def perform_object_order(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition: ...

    async def pause(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition: ...


@dataclass(frozen=True, slots=True)
class AtomicMovementHandler:
    operation: MovementOperation
    verify_native_terminal: bool = False

    async def execute(
        self,
        bound: BoundOperation,
        context: OperationContext,
    ) -> OperationResult:
        transition = await _execute(self.operation, bound.operation, context)
        if self.verify_native_terminal:
            acknowledgement = transition.receipt.native_acknowledgement
            succeeded = bool(
                acknowledgement is not None
                and acknowledgement.reason in bound.definition.native_terminal_success_reasons
            )
            context.progress(
                "Checked the definition's exact native terminal.",
                transition.observation,
                evidence={
                    "controller_verified": True,
                    "status": (
                        acknowledgement.status.value if acknowledgement is not None else "missing"
                    ),
                    "terminal_reason": (
                        acknowledgement.reason if acknowledgement is not None else "missing"
                    ),
                    "accepted_terminal_reasons": sorted(
                        bound.definition.native_terminal_success_reasons
                    ),
                },
            )
            return _transition_result(
                transition,
                status=(OperationStatus.SUCCEEDED if succeeded else OperationStatus.FAILED),
                reason=(
                    "Native action reached its definition-declared exact terminal."
                    if succeeded
                    else _unconfirmed_ending(acknowledgement)
                ),
            )
        accepted = transition.receipt.accepted or transition.receipt.executed
        return _transition_result(
            transition,
            status=(OperationStatus.SUCCEEDED if accepted else OperationStatus.REJECTED),
            reason=transition.receipt.message,
        )

    async def cancel(
        self,
        active: ActiveOperation,
        context: OperationContext,
    ) -> OperationResult:
        return _cancelled(active, context)


def _unconfirmed_ending(
    acknowledgement: NativeCommandAcknowledgement | None,
) -> str:
    """Say how the mod answered, not only that it was not the hoped-for answer."""

    if acknowledgement is None:
        return "The mod gave no final answer for this action."
    return (
        f"The mod answered {acknowledgement.status.value!r}: "
        f"{acknowledgement.reason}.{explain_native_result(acknowledgement.reason)}"
    )


@dataclass(frozen=True, slots=True)
class NativeMovementHandler:
    operation: MovementOperation
    planning_config: PlanningConfig

    async def execute(
        self,
        bound: BoundOperation,
        context: OperationContext,
    ) -> OperationResult:
        observation = context.world.latest
        if observation is None:
            raise RuntimeError("No current observation is available for movement.")
        action = cast(NativeMovementAction, bound.operation)
        option = StatefulNativeMovementOption(
            option_id=(
                f"native-movement-{context.scope.plan_id}-"
                f"{context.scope.plan_version}-{context.scope.step_id}"
            ),
            action=action,
            operation=partial(self.operation, action),
            require_paused_start=self.planning_config.require_paused_between_actions,
        )
        return await run_prepared_option(option, observation, context)

    async def cancel(
        self,
        active: ActiveOperation,
        context: OperationContext,
    ) -> OperationResult:
        return _cancelled(active, context)


@dataclass(frozen=True, slots=True)
class ThreatResponseHandler:
    operation: MovementOperation
    withdrawal_operation: MovementOperation
    pause_operation: MovementOperation

    async def execute(
        self,
        bound: BoundOperation,
        context: OperationContext,
    ) -> OperationResult:
        observation = context.world.latest
        if observation is None:
            raise RuntimeError("No current observation is available for threat response.")
        action = cast(RespondToImmediateThreatAction, bound.operation)
        option = StatefulThreatResponseOption(
            option_id=(
                f"threat-response-{context.scope.plan_id}-"
                f"{context.scope.plan_version}-{context.scope.step_id}"
            ),
            action=action,
            operation=partial(self.operation, action),
            withdrawal_operation=self.withdrawal_operation,
            pause_operation=partial(self.pause_operation, PauseAction(paused=True)),
        )
        try:
            return await run_prepared_option(
                option,
                observation,
                context,
                allow_concurrent=False,
                # It is the answer to a fight, and it watches the squad itself.
                heed_squad_alarm=False,
                finalize=option.finish,
            )
        finally:
            context.world.squad.fight_was_answered(action.actor_id)

    async def cancel(
        self,
        active: ActiveOperation,
        context: OperationContext,
    ) -> OperationResult:
        return _cancelled(active, context)


async def run_prepared_option(
    option: MonitoredOperation,
    observation: Observation,
    context: OperationContext,
    *,
    allow_concurrent: bool = True,
    heed_squad_alarm: bool = True,
    finalize: MonitorFinalizer | None = None,
) -> OperationResult:
    try:
        prepared = option.prepare(observation)
    except OptionLifecycleError as exc:
        return OperationResult(
            status=OperationStatus.REJECTED,
            observation=observation,
            reason=f"Monitored operation preparation failed: {exc}",
        )
    context.progress(
        prepared.reason,
        observation,
        event_type="option_prepared",
        evidence={
            "option_id": prepared.option_id,
            "option_status": prepared.status.value,
            "start_revision": prepared.revision.model_dump(mode="json"),
        },
    )
    if context.monitor is None or context.command is None:
        raise RuntimeError("Monitored operation has no lifecycle or command authority.")
    monitored = await context.monitor.run(
        option,
        command=context.command,
        token=context.token,
        allow_concurrent_planning=allow_concurrent,
        heed_squad_alarm=heed_squad_alarm,
        finalize=finalize,
        observation=observation,
    )
    return monitored_operation_result(monitored)


def monitored_operation_result(monitored: MonitoredOperationResult) -> OperationResult:
    succeeded = monitored.terminal.status is OptionStatus.SUCCEEDED
    interrupted = monitored.interrupted and monitored.staged_patch is not None
    # Whether to stop the clock over the news is for whoever asks the agent.
    handed_back = monitored.lifecycle is not None and monitored.lifecycle.monitor in {
        MonitorDisposition.DETACHED_ON_SQUAD_ALARM,
        MonitorDisposition.DETACHED_ON_NEW_OBJECTIVE,
    }
    transition = monitored.transition
    if succeeded:
        # The receipt was written when Kenshi took the order. What the agent reads
        # next has to say how it ended; the kernel does the same for a failure.
        transition = transition.model_copy(
            update={
                "receipt": transition.receipt.model_copy(
                    update={"message": monitored.terminal.reason}
                )
            }
        )
    return _transition_result(
        transition,
        status=(
            OperationStatus.INTERRUPTED
            if interrupted
            else OperationStatus.SUCCEEDED
            if succeeded
            else OperationStatus.FAILED
        ),
        reason=monitored.terminal.reason,
        staged_patch=monitored.staged_patch,
        pause_before_replan=(
            not succeeded
            and not handed_back
            and monitored.transition.observation.telemetry is not None
            and monitored.transition.observation.telemetry.game.paused is False
        ),
        handed_back=handed_back,
    )


async def _execute(
    operation: MovementOperation,
    action: Action,
    context: OperationContext,
) -> Transition:
    if context.command is None:
        raise RuntimeError("Movement operation has no command authority.")
    return await operation(action, command=context.command, token=context.token)


def _transition_result(
    transition: Transition,
    *,
    status: OperationStatus,
    reason: str,
    staged_patch: object | None = None,
    pause_before_replan: bool = False,
    handed_back: bool = False,
) -> OperationResult:
    return OperationResult(
        status=status,
        observation=transition.observation,
        reason=reason,
        transition=transition,
        terminated=transition.terminated,
        success=transition.success,
        monitoring_started=True,
        staged_patch=staged_patch,
        pause_before_replan=pause_before_replan,
        handed_back=handed_back,
    )


def _cancelled(
    active: ActiveOperation,
    context: OperationContext,
) -> OperationResult:
    return OperationResult(
        status=OperationStatus.CANCELLED,
        observation=context.world.latest or active.started_observation,
        reason="Movement operation was cancelled.",
    )


def movement_handlers(
    port: MovementMechanicsPort,
    planning_config: PlanningConfig,
) -> dict[str, OperationHandler]:
    return {
        "movement.select_squad_member_exact": AtomicMovementHandler(
            port.select_squad_member_exact,
            verify_native_terminal=True,
        ),
        "movement.add_squad_member_to_selection": AtomicMovementHandler(
            port.add_squad_member_to_selection,
            verify_native_terminal=True,
        ),
        "movement.remove_squad_member_from_selection": AtomicMovementHandler(
            port.remove_squad_member_from_selection,
            verify_native_terminal=True,
        ),
        "movement.select_platoon": AtomicMovementHandler(
            port.select_platoon,
            verify_native_terminal=True,
        ),
        "movement.assign_character_to_platoon": AtomicMovementHandler(
            port.assign_character_to_platoon,
            verify_native_terminal=True,
        ),
        "movement.split_character_to_new_platoon": AtomicMovementHandler(
            port.split_character_to_new_platoon,
            verify_native_terminal=True,
        ),
        "movement.clear_character_jobs": AtomicMovementHandler(
            port.clear_character_jobs,
            verify_native_terminal=True,
        ),
        "movement.move_to_character": NativeMovementHandler(
            port.move_to_character, planning_config
        ),
        "movement.move_in_direction": NativeMovementHandler(
            port.move_in_direction, planning_config
        ),
        "movement.travel_to_map_destination": NativeMovementHandler(
            port.travel_to_map_destination, planning_config
        ),
        "movement.go_to_place": NativeMovementHandler(
            port.go_to_place, planning_config
        ),
        "movement.regroup_with_squad_member": NativeMovementHandler(
            port.regroup_with_squad_member, planning_config
        ),
        "movement.exit_current_building": NativeMovementHandler(
            port.exit_current_building, planning_config
        ),
        "movement.shift_into_body": AtomicMovementHandler(
            port.shift_into_body,
            verify_native_terminal=True,
        ),
        "movement.survey_local_resources": NativeMovementHandler(
            port.survey_local_resources, planning_config
        ),
        "movement.perform_character_order": NativeMovementHandler(
            port.perform_character_order, planning_config
        ),
        "movement.perform_object_order": NativeMovementHandler(
            port.perform_object_order, planning_config
        ),
        "movement.respond_to_immediate_threat": ThreatResponseHandler(
            port.respond_to_immediate_threat,
            port.move_in_direction,
            port.pause,
        ),
    }


class KenshiMovementMechanics:
    """Selection, native movement, and threat-response mechanics."""

    _surface: KenshiControlSurface

    def __init__(self, surface: KenshiControlSurface) -> None:
        self._surface = surface

    async def respond_to_immediate_threat(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition:
        return await self._surface.run_exact(
            action, command=command, token=token, receipt=self._execute_runtime_threat
        )

    async def perform_character_order(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition:
        return await self._surface.run_exact(
            action, command=command, token=token, receipt=self._execute_character_order_operation
        )

    async def _execute_character_order_operation(
        self, action: Action, started: datetime, command: CommandDispatchContext | None
    ) -> ActionReceipt:
        return await self._execute_character_order(
            cast(PerformCharacterOrderAction, action),
            started,
            await self._surface.require_command(command),
        )

    async def _execute_character_order(
        self,
        action: PerformCharacterOrderAction,
        started: datetime,
        command: CommandDispatchContext,
    ) -> ActionReceipt:
        """Issue one Kenshi-advertised order against one exact nearby person."""

        semantic = SemanticActionReceipt(
            action_kind=action.kind,
            contract_version=operations.PERFORM_CHARACTER_ORDER_DEFINITION.version,
            target_id=action.target_id,
            resolved_label=action.order,
            source_revision=command.based_on_revision,
            revalidation=(
                "Re-bound the exact nearby person and asked Kenshi again whether it "
                "still advertises this order on them; native code owns the issued "
                "task and its terminal proof."
            ),
        )
        return await self._surface.run_native_order(
            action,
            started,
            command,
            target_id=action.target_id,
            pulse_seconds=self._surface.controls_config.native_movement_pulse_seconds,
            require_vendor_role=False,
            wire_fields=operations.wire_fields_for(action),
            semantic=semantic,
            continue_until_terminal=True,
            wire_command=native_commands.NATIVE_CHARACTER_ORDER_WIRE_COMMAND,
            context_action=ContextActionKind(action.order),
            # An order is not a conversation. Refusing non-talkable targets here
            # would exclude exactly the people an order is for: hostiles, the
            # unconscious, and the dead.
            require_dialogue_target=False,
            task_started_reasons=(
                operations.PERFORM_CHARACTER_ORDER_DEFINITION.native_task_started_reasons
            ),
            # Native dispatch resumes the world itself so goal adoption can be
            # observed. Wait for that keyed command's terminal; do not race a
            # keyboard playback primitive against the next game update.
            await_terminal_without_playback=True,
            deferred_terminal_timeout_seconds=CHARACTER_ORDER_TERMINAL_TIMEOUT_SECONDS,
        )

    async def perform_object_order(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition:
        return await self._surface.run_exact(
            action, command=command, token=token, receipt=self._execute_object_order_operation
        )

    async def _execute_object_order_operation(
        self, action: Action, started: datetime, command: CommandDispatchContext | None
    ) -> ActionReceipt:
        return await self._execute_object_order(
            cast(PerformObjectOrderAction, action),
            started,
            await self._surface.require_command(command),
        )

    async def _execute_object_order(
        self,
        action: PerformObjectOrderAction,
        started: datetime,
        command: CommandDispatchContext,
    ) -> ActionReceipt:
        """Issue one Kenshi-advertised order against one exact world object."""

        semantic = SemanticActionReceipt(
            action_kind=action.kind,
            contract_version=operations.PERFORM_OBJECT_ORDER_DEFINITION.version,
            target_id=action.target_id,
            resolved_label=action.order,
            source_revision=command.based_on_revision,
            revalidation=(
                "Re-bound the exact non-character world object and asked Kenshi "
                "again whether it still advertises this order on it; native code "
                "owns the issued task and its terminal proof."
            ),
        )
        return await self._surface.run_native_order(
            action,
            started,
            command,
            target_id=action.target_id,
            pulse_seconds=self._surface.controls_config.native_movement_pulse_seconds,
            require_vendor_role=False,
            wire_fields=operations.wire_fields_for(action),
            semantic=semantic,
            continue_until_terminal=True,
            wire_command=native_commands.NATIVE_OBJECT_ORDER_WIRE_COMMAND,
            context_action=ContextActionKind(action.order),
            require_dialogue_target=False,
            task_started_reasons=(
                operations.PERFORM_OBJECT_ORDER_DEFINITION.native_task_started_reasons
            ),
            await_terminal_without_playback=True,
            deferred_terminal_timeout_seconds=CHARACTER_ORDER_TERMINAL_TIMEOUT_SECONDS,
        )


    async def select_squad_member_exact(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition:
        return await self._surface.run_exact(
            action, command=command, token=token, receipt=self._execute_select_exact_operation
        )

    async def add_squad_member_to_selection(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition:
        return await self._surface.run_exact(
            action,
            command=command,
            token=token,
            receipt=self._execute_add_squad_selection_operation,
        )

    async def remove_squad_member_from_selection(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition:
        return await self._surface.run_exact(
            action,
            command=command,
            token=token,
            receipt=self._execute_remove_squad_selection_operation,
        )

    async def select_platoon(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition:
        return await self._surface.run_exact(
            action,
            command=command,
            token=token,
            receipt=self._execute_select_platoon_operation,
        )

    async def assign_character_to_platoon(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition:
        return await self._surface.run_exact(
            action,
            command=command,
            token=token,
            receipt=self._execute_assign_platoon_operation,
        )

    async def split_character_to_new_platoon(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition:
        return await self._surface.run_exact(
            action,
            command=command,
            token=token,
            receipt=self._execute_split_platoon_operation,
        )

    async def clear_character_jobs(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition:
        return await self._surface.run_exact(
            action,
            command=command,
            token=token,
            receipt=self._execute_clear_character_jobs_operation,
        )

    async def move_in_direction(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition:
        return await self._surface.run_exact(
            action, command=command, token=token, receipt=self._execute_direction_operation
        )

    async def travel_to_map_destination(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition:
        return await self._surface.run_exact(
            action, command=command, token=token, receipt=self._execute_travel_operation
        )

    async def go_to_place(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition:
        return await self._surface.run_exact(
            action, command=command, token=token, receipt=self._execute_place_operation
        )

    async def regroup_with_squad_member(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition:
        return await self._surface.run_exact(
            action, command=command, token=token, receipt=self._execute_regroup_operation
        )

    async def exit_current_building(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition:
        return await self._surface.run_exact(
            action, command=command, token=token, receipt=self._execute_exit_operation
        )

    async def move_to_character(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition:
        return await self._surface.run_exact(
            action, command=command, token=token, receipt=self._execute_move_operation
        )

    async def survey_local_resources(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition:
        return await self._surface.run_exact(
            action, command=command, token=token, receipt=self._execute_survey_operation
        )

    async def shift_into_body(
        self, action: Action, *, command: CommandDispatchContext, token: ExecutionToken | None
    ) -> Transition:
        return await self._surface.run_exact(
            action, command=command, token=token, receipt=self._execute_body_shift
        )

    async def _execute_runtime_threat(
        self, action: Action, started: datetime, command: CommandDispatchContext | None
    ) -> ActionReceipt:
        del command
        typed = cast(RespondToImmediateThreatAction, action)
        if typed.strategy is not ThreatResponseStrategy.ENGAGE:
            raise RuntimeError("Withdrawal must be compiled to runtime-owned native movement.")
        playback = await self._surface.apply_playback_speed(SetSpeedAction(speed=1), started)
        return playback.model_copy(
            update={
                "action": typed,
                "message": (
                    "Runtime established normal-speed playback for the chosen "
                    "engagement; threat and squad-health monitoring now own the "
                    "terminal. " + playback.message
                ),
                "semantic": SemanticActionReceipt(
                    action_kind=typed.kind,
                    contract_version="1.0",
                    target_id=typed.actor_id,
                    revalidation=(
                        "The exact selected actor and immediate hostile state were "
                        "revalidated inside the input lease."
                    ),
                ),
            }
        )


    async def _execute_select_squad_member_exact(
        self,
        action: SelectSquadMemberExactAction,
        started: datetime,
        command: CommandDispatchContext,
    ) -> ActionReceipt:
        """Select and verify one exact squad identity through native code."""

        pulse_seconds = self._surface.controls_config.native_movement_pulse_seconds
        semantic = SemanticActionReceipt(
            action_kind=action.kind,
            contract_version=operations.SELECT_SQUAD_MEMBER_EXACT_DEFINITION.version,
            target_id=action.target_id,
            source_revision=command.based_on_revision,
            revalidation=(
                "Re-bound the exact current squad target and singular selection "
                "basis; native code owns selection and terminal verification."
            ),
        )
        return await self._surface.run_native_order(
            action,
            started,
            command,
            target_id=action.target_id,
            pulse_seconds=pulse_seconds,
            require_vendor_role=False,
            wire_fields=operations.wire_fields_for(action),
            semantic=semantic,
            wire_command=native_commands.NATIVE_SQUAD_SELECTION_WIRE_COMMAND,
            require_dialogue_target=False,
            accepted_is_terminal_error=True,
        )


    async def _execute_select_exact_operation(
        self, action: Action, started: datetime, command: CommandDispatchContext | None
    ) -> ActionReceipt:
        return await self._execute_select_squad_member_exact(
            cast(SelectSquadMemberExactAction, action),
            started,
            await self._surface.require_command(command),
        )

    async def _execute_atomic_squad_command(
        self,
        action: (
            AddSquadMemberToSelectionAction
            | RemoveSquadMemberFromSelectionAction
            | SelectPlatoonAction
            | AssignCharacterToPlatoonAction
            | SplitCharacterToNewPlatoonAction
            | ClearCharacterJobsAction
        ),
        started: datetime,
        command: CommandDispatchContext,
        *,
        wire_command: NativeWireCommand,
        contract_version: str,
        revalidation: str,
    ) -> ActionReceipt:
        pulse_seconds = self._surface.controls_config.native_movement_pulse_seconds
        semantic = SemanticActionReceipt(
            action_kind=action.kind,
            contract_version=contract_version,
            target_id=action.target_id,
            source_revision=command.based_on_revision,
            revalidation=revalidation,
        )
        return await self._surface.run_native_order(
            action,
            started,
            command,
            target_id=action.target_id,
            pulse_seconds=pulse_seconds,
            require_vendor_role=False,
            wire_fields=operations.wire_fields_for(action),
            semantic=semantic,
            wire_command=wire_command,
            require_dialogue_target=False,
            accepted_is_terminal_error=True,
        )

    async def _execute_add_squad_selection_operation(
        self, action: Action, started: datetime, command: CommandDispatchContext | None
    ) -> ActionReceipt:
        return await self._execute_atomic_squad_command(
            cast(AddSquadMemberToSelectionAction, action),
            started,
            await self._surface.require_command(command),
            wire_command=native_commands.NATIVE_ADD_SQUAD_SELECTION_WIRE_COMMAND,
            contract_version=operations.ADD_SQUAD_MEMBER_TO_SELECTION_DEFINITION.version,
            revalidation=(
                "Re-bound the unselected living squad member and complete "
                "selection basis; native code owns multi-selection addition."
            ),
        )

    async def _execute_remove_squad_selection_operation(
        self, action: Action, started: datetime, command: CommandDispatchContext | None
    ) -> ActionReceipt:
        return await self._execute_atomic_squad_command(
            cast(RemoveSquadMemberFromSelectionAction, action),
            started,
            await self._surface.require_command(command),
            wire_command=native_commands.NATIVE_REMOVE_SQUAD_SELECTION_WIRE_COMMAND,
            contract_version=operations.REMOVE_SQUAD_MEMBER_FROM_SELECTION_DEFINITION.version,
            revalidation=(
                "Re-bound the selected squad member within a multi-character "
                "selection; native code owns removal and primary-selection repair."
            ),
        )

    async def _execute_select_platoon_operation(
        self, action: Action, started: datetime, command: CommandDispatchContext | None
    ) -> ActionReceipt:
        return await self._execute_atomic_squad_command(
            cast(SelectPlatoonAction, action),
            started,
            await self._surface.require_command(command),
            wire_command=native_commands.NATIVE_SELECT_PLATOON_WIRE_COMMAND,
            contract_version=operations.SELECT_PLATOON_DEFINITION.version,
            revalidation=(
                "Re-bound the exact player platoon and its living members; "
                "native code owns active-tab switching and whole-platoon selection."
            ),
        )

    async def _execute_assign_platoon_operation(
        self, action: Action, started: datetime, command: CommandDispatchContext | None
    ) -> ActionReceipt:
        return await self._execute_atomic_squad_command(
            cast(AssignCharacterToPlatoonAction, action),
            started,
            await self._surface.require_command(command),
            wire_command=native_commands.NATIVE_ASSIGN_PLATOON_WIRE_COMMAND,
            contract_version=operations.ASSIGN_CHARACTER_TO_PLATOON_DEFINITION.version,
            revalidation=(
                "Re-bound the living squad member and distinct destination "
                "platoon; native code owns platoon reassignment and handle repair."
            ),
        )

    async def _execute_split_platoon_operation(
        self, action: Action, started: datetime, command: CommandDispatchContext | None
    ) -> ActionReceipt:
        return await self._execute_atomic_squad_command(
            cast(SplitCharacterToNewPlatoonAction, action),
            started,
            await self._surface.require_command(command),
            wire_command=native_commands.NATIVE_SPLIT_PLATOON_WIRE_COMMAND,
            contract_version=operations.SPLIT_CHARACTER_TO_NEW_PLATOON_DEFINITION.version,
            revalidation=(
                "Re-bound the living squad member inside a multi-member platoon; "
                "native code owns squad creation, container migration, and handle repair."
            ),
        )

    async def _execute_clear_character_jobs_operation(
        self, action: Action, started: datetime, command: CommandDispatchContext | None
    ) -> ActionReceipt:
        return await self._execute_atomic_squad_command(
            cast(ClearCharacterJobsAction, action),
            started,
            await self._surface.require_command(command),
            wire_command=native_commands.NATIVE_CLEAR_CHARACTER_JOBS_WIRE_COMMAND,
            contract_version=operations.CLEAR_CHARACTER_JOBS_DEFINITION.version,
            revalidation=(
                "Re-bound the living squad member holding clearable standing jobs "
                "or non-slave permanent jobs; native code clears player jobs while "
                "preserving _SLAVE_OBEDIENCE."
            ),
        )

    async def _execute_direction_operation(
        self, action: Action, started: datetime, command: CommandDispatchContext | None
    ) -> ActionReceipt:
        return await self._execute_directional_move(
            cast(MoveInDirectionAction, action),
            started,
            await self._surface.require_command(command),
        )

    async def _execute_travel_operation(
        self, action: Action, started: datetime, command: CommandDispatchContext | None
    ) -> ActionReceipt:
        return await self._execute_map_travel(
            cast(TravelToMapDestinationAction, action),
            started,
            await self._surface.require_command(command),
        )

    async def _execute_place_operation(
        self, action: Action, started: datetime, command: CommandDispatchContext | None
    ) -> ActionReceipt:
        return await self._execute_go_to_place(
            cast(GoToPlaceAction, action),
            started,
            await self._surface.require_command(command),
        )

    async def _execute_regroup_operation(
        self, action: Action, started: datetime, command: CommandDispatchContext | None
    ) -> ActionReceipt:
        return await self._execute_squad_regroup(
            cast(RegroupWithSquadMemberAction, action),
            started,
            await self._surface.require_command(command),
        )

    async def _execute_exit_operation(
        self, action: Action, started: datetime, command: CommandDispatchContext | None
    ) -> ActionReceipt:
        return await self._execute_exit_current_building(
            cast(ExitCurrentBuildingAction, action),
            started,
            await self._surface.require_command(command),
        )

    async def _execute_survey_operation(
        self, action: Action, started: datetime, command: CommandDispatchContext | None
    ) -> ActionReceipt:
        return await self._execute_resource_survey(
            cast(SurveyLocalResourcesAction, action),
            started,
            await self._surface.require_command(command),
        )

    async def _execute_move_operation(
        self, action: Action, started: datetime, command: CommandDispatchContext | None
    ) -> ActionReceipt:
        return await self._execute_semantic_move(
            cast(MoveToCharacterAction, action),
            started,
            await self._surface.require_command(command),
        )


    async def _execute_directional_move(
        self,
        action: MoveInDirectionAction,
        started: datetime,
        command: CommandDispatchContext,
    ) -> ActionReceipt:
        """Walk a bearing and distance from wherever the character stands.

        The one movement that names nobody, so the one that still works
        somewhere empty. Everything else about the lifecycle - the bounded
        primitives, the acknowledgement, the monitored walk - is the approach's.
        """

        pulse_seconds = self._surface.controls_config.native_movement_pulse_seconds
        semantic = SemanticActionReceipt(
            action_kind=action.kind,
            contract_version=operations.MOVE_IN_DIRECTION_DEFINITION.version,
            source_revision=command.based_on_revision,
            revalidation=(
                f"Ordered a walk of {action.distance_units:.0f} units on bearing "
                f"{action.bearing_degrees:.0f} from the selected character's own "
                "position."
            ),
        )
        return await self._surface.run_native_order(
            action,
            started,
            command,
            target_id="",
            pulse_seconds=pulse_seconds,
            require_vendor_role=False,
            wire_fields=operations.wire_fields_for(action),
            semantic=semantic,
            continue_until_terminal=True,
            wire_command=native_commands.NATIVE_DIRECTION_WIRE_COMMAND,
            require_dialogue_target=False,
            bearing_degrees=action.bearing_degrees,
            distance_units=action.distance_units,
        )

    async def _execute_map_travel(
        self,
        action: TravelToMapDestinationAction,
        started: datetime,
        command: CommandDispatchContext,
    ) -> ActionReceipt:
        """Issue one exact long-distance order to a discovered settlement."""

        pulse_seconds = self._surface.controls_config.native_movement_pulse_seconds
        semantic = SemanticActionReceipt(
            action_kind=action.kind,
            contract_version=operations.TRAVEL_TO_MAP_DESTINATION_DEFINITION.version,
            target_id=action.destination_id,
            source_revision=command.based_on_revision,
            revalidation=(
                "Re-bound one exact currently discovered settlement marker; "
                "native code owns its waypoint, route, camera, and arrival."
            ),
        )
        return await self._surface.run_native_order(
            action,
            started,
            command,
            target_id=action.destination_id,
            pulse_seconds=pulse_seconds,
            require_vendor_role=False,
            wire_fields=operations.wire_fields_for(action),
            semantic=semantic,
            continue_until_terminal=True,
            wire_command=native_commands.NATIVE_MAP_TRAVEL_WIRE_COMMAND,
            require_dialogue_target=False,
        )

    async def _execute_go_to_place(
        self,
        action: GoToPlaceAction,
        started: datetime,
        command: CommandDispatchContext,
    ) -> ActionReceipt:
        """Issue one order to walk into an exact building."""

        semantic = SemanticActionReceipt(
            action_kind=action.kind,
            contract_version=operations.GO_TO_PLACE_DEFINITION.version,
            target_id=action.place_id,
            source_revision=command.based_on_revision,
            revalidation=(
                "Found the exact building again; native code owns the door, the "
                "route and when everybody is inside."
            ),
        )
        return await self._surface.run_native_order(
            action,
            started,
            command,
            target_id=action.place_id,
            pulse_seconds=self._surface.controls_config.native_movement_pulse_seconds,
            require_vendor_role=False,
            wire_fields=operations.wire_fields_for(action),
            semantic=semantic,
            continue_until_terminal=True,
            wire_command=native_commands.NATIVE_GO_TO_PLACE_WIRE_COMMAND,
            require_dialogue_target=False,
        )

    async def _execute_squad_regroup(
        self,
        action: RegroupWithSquadMemberAction,
        started: datetime,
        command: CommandDispatchContext,
    ) -> ActionReceipt:
        """Issue one global, exact order from the selected actor to a squadmate."""

        pulse_seconds = self._surface.controls_config.native_movement_pulse_seconds
        semantic = SemanticActionReceipt(
            action_kind=action.kind,
            contract_version=operations.REGROUP_WITH_SQUAD_MEMBER_DEFINITION.version,
            target_id=action.target_id,
            source_revision=command.based_on_revision,
            revalidation=(
                "Re-bound the exact selected actor and distinct current squadmate; "
                "native code owns global lookup, pathing, playback, and arrival."
            ),
        )
        return await self._surface.run_native_order(
            action,
            started,
            command,
            target_id=action.target_id,
            pulse_seconds=pulse_seconds,
            require_vendor_role=False,
            wire_fields=operations.wire_fields_for(action),
            semantic=semantic,
            continue_until_terminal=True,
            wire_command=native_commands.NATIVE_SQUAD_REGROUP_WIRE_COMMAND,
            require_dialogue_target=False,
            expected_actor_id=action.actor_id,
        )

    async def _execute_exit_current_building(
        self,
        action: ExitCurrentBuildingAction,
        started: datetime,
        command: CommandDispatchContext,
    ) -> ActionReceipt:
        """Ask native code to resolve and traverse the current building's door."""

        pulse_seconds = self._surface.controls_config.native_movement_pulse_seconds
        semantic = SemanticActionReceipt(
            action_kind=action.kind,
            contract_version=operations.EXIT_CURRENT_BUILDING_DEFINITION.version,
            source_revision=command.based_on_revision,
            revalidation=(
                "Re-proved one selected character indoors, then delegated door "
                "choice, outdoor destination, and terminal judgment to native code."
            ),
        )
        return await self._surface.run_native_order(
            action,
            started,
            command,
            target_id="",
            pulse_seconds=pulse_seconds,
            require_vendor_role=False,
            wire_fields=operations.wire_fields_for(action),
            semantic=semantic,
            continue_until_terminal=True,
            wire_command=native_commands.NATIVE_EXIT_BUILDING_WIRE_COMMAND,
            require_dialogue_target=False,
        )

    async def _execute_resource_survey(
        self,
        action: SurveyLocalResourcesAction,
        started: datetime,
        command: CommandDispatchContext,
    ) -> ActionReceipt:
        """Ask native code to read the resource field where the actor stands.

        No controller playback pulse: native code owns the temporary 1x clock
        resume required by Kenshi's progress bar, waits until the concrete
        Prospecting widget appears, captures and closes it, restores pause,
        then publishes the terminal.
        """

        semantic = SemanticActionReceipt(
            action_kind=action.kind,
            contract_version=operations.SURVEY_LOCAL_RESOURCES_DEFINITION.version,
            source_revision=command.based_on_revision,
            revalidation=(
                "Re-proved an exported primary character, then delegated the "
                "resource-field reading and its bounds to native code."
            ),
        )
        return await self._surface.run_native_order(
            action,
            started,
            command,
            target_id="",
            pulse_seconds=0.0,
            require_vendor_role=False,
            wire_fields=operations.wire_fields_for(action),
            semantic=semantic,
            continue_until_terminal=True,
            wire_command=native_commands.NATIVE_RESOURCE_SURVEY_WIRE_COMMAND,
            require_dialogue_target=False,
            await_terminal_without_playback=True,
            deferred_terminal_timeout_seconds=PROSPECT_SURVEY_TERMINAL_TIMEOUT_SECONDS,
        )

    async def _execute_body_shift(
        self, action: Action, started: datetime, command: CommandDispatchContext | None
    ) -> ActionReceipt:
        """Become one exact observed body.

        A single native order with no pulse: the plug-in joins the body to the
        player faction, gives it its own squad, and makes it the selected
        primary in one pass. There is nothing to walk toward and nothing to keep
        nudging, so unlike a movement order this neither pulses nor continues
        until a terminal - it either happened or it did not.
        """

        typed = cast(ShiftIntoBodyAction, action)
        authority = await self._surface.require_command(command)
        semantic = SemanticActionReceipt(
            action_kind=typed.kind,
            contract_version=operations.SHIFT_INTO_BODY_DEFINITION.version,
            target_id=typed.target_id,
            source_revision=authority.based_on_revision,
            revalidation=(
                "Bound to the exact stable nearby body and issued one native shift "
                "order; the plug-in refuses a dead, unconscious, or hostile body."
            ),
        )
        return await self._surface.run_native_order(
            typed,
            started,
            authority,
            target_id=typed.target_id,
            pulse_seconds=0.0,
            require_vendor_role=False,
            wire_fields=operations.wire_fields_for(action),
            semantic=semantic,
            continue_until_terminal=False,
            wire_command=native_commands.NATIVE_SHIFT_BODY_WIRE_COMMAND,
            require_dialogue_target=False,
        )

    async def _execute_semantic_move(
        self,
        action: MoveToCharacterAction,
        started: datetime,
        command: CommandDispatchContext,
    ) -> ActionReceipt:
        """Walk to one exact observed character without opening dialogue.

        Shares the approach's bounded primitives and pulse timing, which are
        proven, and differs in exactly two ways: the destination need not be
        talkable, and the native order is a move rather than a talk-to, so
        arriving starts no conversation.
        """

        pulse_seconds = self._surface.controls_config.native_movement_pulse_seconds
        semantic = SemanticActionReceipt(
            action_kind=action.kind,
            contract_version=operations.MOVE_TO_CHARACTER_DEFINITION.version,
            target_id=action.target_id,
            source_revision=command.based_on_revision,
            revalidation=(
                "Bound to the exact stable nearby character and issued at most one "
                "native move order for this option lifecycle."
            ),
        )
        return await self._surface.run_native_order(
            action,
            started,
            command,
            target_id=action.target_id,
            pulse_seconds=pulse_seconds,
            require_vendor_role=False,
            wire_fields=operations.wire_fields_for(action),
            semantic=semantic,
            continue_until_terminal=True,
            wire_command=native_commands.NATIVE_MOVE_WIRE_COMMAND,
            require_dialogue_target=False,
        )
