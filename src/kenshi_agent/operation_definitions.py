"""The sole definition and binding authority for private runtime operations.

An operation definition owns policy, risk, terminal authority, handler identity,
and exact current-state binding. Affordance adapters invoke these definitions
directly; no second contract language reconstructs an operation's meaning.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, fields
from enum import Enum, StrEnum
from hashlib import sha256
from typing import cast

from pydantic import BaseModel

from .core.affordance import BoundAffordance
from .core.interaction import (
    AuthoredRecipientBasis,
    CompletionMilestone,
    OperationInteractionContract,
    PlaybackRequirement,
    RecipientScope,
    SelectionDependency,
    explicit_recipients_of,
    global_ui,
    ordinary_order,
    runtime_only,
    selection_mutation,
)
from .core.observation import Observation
from .core.operation import (
    GAME_SPEED_MULTIPLIER_BY_GEAR,
    Action,
    ActivateUIControlAction,
    AddSquadMemberToSelectionAction,
    ApproachDialogueTargetAction,
    AssignCharacterToPlatoonAction,
    ClearCharacterJobsAction,
    CloseActiveInterfaceAction,
    ConfirmCharacterEditorAction,
    ConsultAdvisorAction,
    ControlMode,
    ExitCurrentBuildingAction,
    GoToPlaceAction,
    IdempotencyPolicy,
    MoveInDirectionAction,
    MoveToCharacterAction,
    NoopAction,
    OpenTopicAction,
    OpenTradeWindowAction,
    PauseAction,
    PerformCharacterOrderAction,
    PerformContextAction,
    PerformObjectOrderAction,
    PointerActionClass,
    ProduceResourceOutputAction,
    ReadFieldbookAction,
    RecallMemoryAction,
    RegroupWithSquadMemberAction,
    RemoveSquadMemberFromSelectionAction,
    RespondToImmediateThreatAction,
    SelectDialogueOptionAction,
    SelectPlatoonAction,
    SelectSquadMemberExactAction,
    SetSpeedAction,
    ShiftIntoBodyAction,
    SplitCharacterToNewPlatoonAction,
    StopAction,
    SurveyLocalResourcesAction,
    TransferItemAction,
    TravelToMapDestinationAction,
    WaitAction,
)
from .core.planning import (
    Condition,
    ConditionKind,
    ConditionOperator,
    ConditionPath,
)
from .core.telemetry import ContextActionKind
from .core.world import WorldStateRevision
from .operation_binders import (
    NATIVE_RESOURCE_OPERATOR_STATE_CAPABILITY as NATIVE_RESOURCE_OPERATOR_STATE_CAPABILITY,
)
from .operation_binders import (
    SQUAD_REGROUP_ARRIVAL_DISTANCE as SQUAD_REGROUP_ARRIVAL_DISTANCE,
)
from .operation_binders import (
    BindingFailure as BindingFailure,
)
from .operation_binders import (
    BoundActor as BoundActor,
)
from .operation_binders import (
    BoundNamedOperation as BoundNamedOperation,
)
from .operation_binders import (
    BoundNamedTarget as BoundNamedTarget,
)
from .operation_binders import (
    EmptyBinding as EmptyBinding,
)
from .operation_binders import (
    OperationBinding,
    active_interface_is_open,
    add_squad_member_selection_is_currently_authorable,
    assign_character_to_platoon_is_currently_authorable,
    bind_activate_ui_control,
    bind_add_squad_member_to_selection,
    bind_approach_dialogue_target,
    bind_assign_character_to_platoon,
    bind_clear_character_jobs,
    bind_close_active_interface,
    bind_confirm_character_editor,
    bind_exit_current_building,
    bind_go_to_place,
    bind_move_in_direction,
    bind_move_to_character,
    bind_open_trade_window,
    bind_perform_character_order,
    bind_perform_context_action,
    bind_perform_object_order,
    bind_produce_resource_output,
    bind_regroup_with_squad_member,
    bind_remove_squad_member_from_selection,
    bind_respond_to_immediate_threat,
    bind_runtime_cognitive,
    bind_runtime_control,
    bind_select_dialogue_option,
    bind_select_platoon,
    bind_select_squad_member_exact,
    bind_shift_into_body,
    bind_split_character_to_new_platoon,
    bind_survey_local_resources,
    bind_transfer_item,
    bind_travel_to_map_destination,
    character_editor_is_currently_authorable,
    clear_character_jobs_is_currently_authorable,
    context_action_is_currently_authorable,
    dialogue_option_is_currently_authorable,
    exact_squad_member_selection_is_currently_authorable,
    go_to_place_is_currently_authorable,
    map_travel_is_currently_authorable,
    perform_character_order_is_currently_authorable,
    perform_object_order_is_currently_authorable,
    remove_squad_member_selection_is_currently_authorable,
    resource_production_is_currently_authorable,
    select_platoon_is_currently_authorable,
    shift_into_body_is_currently_authorable,
    split_character_to_new_platoon_is_currently_authorable,
    squad_regroup_is_currently_authorable,
    survey_local_resources_is_currently_authorable,
    threat_response_is_currently_authorable,
    trade_window_is_currently_authorable,
    transfer_item_is_currently_authorable,
    ui_control_is_currently_authorable,
)
from .operation_binders import (
    _body_is_shiftable as _body_is_shiftable,
)
from .operation_binders import (
    _immobile_selected_members as _immobile_selected_members,
)
from .operation_binders import (
    _incapacitated_selected_members as _incapacitated_selected_members,
)
from .operation_binders import (
    character_has_clearable_jobs as character_has_clearable_jobs,
)
from .operation_binders import (
    require_bound as require_bound,
)

# The installed plug-in still names this capability and wire command after the
# vendor specialization it was first built for, but the fact it authorizes is
# "the caller may issue a pathing order to a valid dialogue target". The generic
# names are the contract vocabulary; the legacy names remain accepted aliases so
# the proven DLL keeps working without a rebuild.
NATIVE_APPROACH_CAPABILITY = "control.approach_dialogue_target"
LEGACY_NATIVE_APPROACH_CAPABILITY = "control.approach_vendor"
NATIVE_APPROACH_CAPABILITY_ALIASES: frozenset[str] = frozenset(
    {NATIVE_APPROACH_CAPABILITY, LEGACY_NATIVE_APPROACH_CAPABILITY}
)
NATIVE_MOVE_CAPABILITY = "control.move_to_character"
NATIVE_SQUAD_SELECTION_CAPABILITY = "control.select_squad_member"
NATIVE_ADD_SQUAD_SELECTION_CAPABILITY = "control.add_squad_member_to_selection"
NATIVE_REMOVE_SQUAD_SELECTION_CAPABILITY = "control.remove_squad_member_from_selection"
NATIVE_SELECT_PLATOON_CAPABILITY = "control.select_platoon"
NATIVE_ASSIGN_PLATOON_CAPABILITY = "control.assign_character_to_platoon"
NATIVE_SPLIT_PLATOON_CAPABILITY = "control.split_character_to_new_platoon"
NATIVE_CLEAR_CHARACTER_JOBS_CAPABILITY = "control.clear_character_jobs"
NATIVE_SQUAD_REGROUP_CAPABILITY = "control.regroup_with_squad_member"
NATIVE_DIRECTION_CAPABILITY = "control.move_in_direction"
NATIVE_MAP_TRAVEL_CAPABILITY = "control.travel_to_map_destination"
NATIVE_MAP_DESTINATIONS_CAPABILITY = "world.known_map_destinations"
NATIVE_GO_TO_PLACE_CAPABILITY = "control.go_to_place"
NATIVE_PLACES_CAPABILITY = "world.places"
NATIVE_EXIT_BUILDING_CAPABILITY = "control.exit_current_building"
NATIVE_WALK_DESTINATION_REACHED_RESULT = "walk_destination_reached"
NATIVE_RESOURCE_OUTPUT_READY_RESULT = "resource_output_ready"
NATIVE_RESOURCE_TASK_RELEASED_RESULT = "resource_output_ready_task_released"
NATIVE_CONTEXT_ACTION_CAPABILITY = "control.perform_context_action"
NATIVE_CHARACTER_ORDER_CAPABILITY = "control.perform_character_order"
NATIVE_OBJECT_ORDER_CAPABILITY = "control.perform_object_order"
NEARBY_ORDERABLE_TASKS_CAPABILITY = "nearby.orderable_tasks"
NATIVE_SHIFT_BODY_CAPABILITY = "control.shift_into_body"
NATIVE_RESOURCE_SURVEY_CAPABILITY = "control.survey_local_resources"

NATIVE_CONTEXT_TARGETS_CAPABILITY = "world.context_targets"
NATIVE_PRODUCE_RESOURCE_CAPABILITY = "control.produce_resource_output"
NATIVE_TRANSFER_CAPABILITY = "control.transfer_item"
NATIVE_TRADE_WINDOW_CAPABILITY = "control.open_trade_window"
NATIVE_CLOSE_INTERFACE_CAPABILITY = "control.close_active_interface"
NATIVE_CONFIRM_CHARACTER_EDITOR_CAPABILITY = "control.confirm_character_editor"
NATIVE_DIALOGUE_OPTION_CAPABILITY = "control.select_dialogue_option"

# The one mapping from a control capability to the native command it authorizes.
# A capability is the permission; the command is the thing performed with it.
# This was restated in three places - an action-class chain in option
# preparation that ended in an unconditional `return "move_in_direction"`, a
# dict in the capability-consistency test, and the native parser's own name
# list - so an operation could be admitted under one name and dispatched under
# another. Names line up with the capability everywhere except the approach,
# which kept its original wire name; that exception is written down here rather
# than lived with.


# One projection per dispatching operation: the fields that make a request that
# command, and equally the fields an acknowledgement must carry to be that
# command's. Keeping them in one function is what stops a request and a matcher
# from disagreeing about what identifies an operation.
def _wire_target(field_name: str = "target_id") -> WireFieldFactory:
    def project(action: Action) -> WireFields:
        return {"target_id": getattr(action, field_name)}

    return project


def _wire_direction(action: Action) -> WireFields:
    direction = cast(MoveInDirectionAction, action)
    return {
        "bearing_degrees": direction.bearing_degrees,
        "distance_units": direction.distance_units,
    }


def _wire_nothing(action: Action) -> WireFields:
    del action
    return {}


def _wire_context_action(action: Action) -> WireFields:
    context = cast(PerformContextAction, action)
    return {
        "target_id": context.target_id,
        "context_action": str(context.context_action),
    }


def _wire_character_order(action: Action) -> WireFields:
    # The order is part of the identity, not decoration. One person can afford
    # several orders at once, so a match on target alone would let either
    # satisfy a wait for the other.
    order = cast(PerformCharacterOrderAction, action)
    return {"target_id": order.target_id, "context_action": order.order}


def _wire_object_order(action: Action) -> WireFields:
    order = cast(PerformObjectOrderAction, action)
    return {"target_id": order.target_id, "context_action": order.order}


def _wire_resource_output(action: Action) -> WireFields:
    output = cast(ProduceResourceOutputAction, action)
    return {
        "target_id": output.target_id,
        "minimum_output_quantity": output.minimum_output_quantity,
    }


def _wire_trade_window(action: Action) -> WireFields:
    window = cast(OpenTradeWindowAction, action)
    return {
        "target_id": window.first_owner_id,
        "destination_id": window.second_owner_id,
        "context_action": window.window_type,
    }


def _wire_transfer(action: Action) -> WireFields:
    transfer = cast(TransferItemAction, action)
    return {
        "target_id": transfer.source_owner_id,
        "destination_id": transfer.destination_owner_id,
        "section_name": transfer.section_name,
        "slot_x": transfer.slot_x,
        "slot_y": transfer.slot_y,
        "quantity": transfer.quantity,
        "item_name": transfer.item_name,
        "unit_price": transfer.unit_price,
    }


def _wire_dialogue_option(action: Action) -> WireFields:
    option = cast(SelectDialogueOptionAction, action)
    return {
        "target_id": option.dialogue_target_id,
        "dialogue_option_index": option.option_index,
        "dialogue_option_text": option.option_text,
    }


def _wire_assign_platoon(action: Action) -> WireFields:
    assignment = cast(AssignCharacterToPlatoonAction, action)
    return {
        "target_id": assignment.target_id,
        "destination_id": assignment.destination_platoon_id,
    }


WIRE_FIELD_DEFAULTS: WireFields = {
    "target_id": "",
    "context_action": "",
    "bearing_degrees": 0.0,
    "distance_units": 0.0,
    "minimum_output_quantity": 1,
    "destination_id": "",
    "section_name": "",
    "slot_x": 0,
    "slot_y": 0,
    "dialogue_option_index": -1,
    "dialogue_option_text": "",
    "paused": False,
    "speed_multiplier": 0.0,
    "quantity": 0,
    "item_name": "",
    "unit_price": 0,
}


def wire_fields_for(action: Action) -> WireFields:
    """Every wire field this action implies, defaults included.

    Raises rather than returning a partial answer. An operation that dispatches
    a native command and declares no projection cannot have a request built for
    it or an acknowledgement attributed to it, and saying so here is what makes
    that loud instead of a silent mismatch.
    """

    definition = definition_for(action)
    if definition is None or definition.project_wire_fields is None:
        raise ValueError(
            f"Operation {action.kind!r} declares no wire projection, so its "
            "request cannot be built and its acknowledgement cannot be matched."
        )
    fields = dict(WIRE_FIELD_DEFAULTS)
    fields.update(definition.project_wire_fields(action))
    return fields


def native_wire_command_for(definition: OperationDefinition) -> str | None:
    """The native command this operation dispatches, declared by the operation.

    This used to scan `sorted(required_capabilities)` for the first capability
    appearing in a lookup table, which made an operation's dispatch route a
    consequence of alphabetical order. For anything requiring one control
    capability that happened to be right; for anything requiring several it was
    arbitrary, and two operations were quietly wrong -- `harvest_resource`
    resolved to `open_context_inventory` and `respond_to_immediate_threat` to
    `move_in_direction`, in both cases because that capability sorted first.

    A route is not derivable from a permission set. It is a fact about the
    operation, so the operation states it.
    """

    return definition.wire_command or None


class OperationExecution(StrEnum):
    """How the executor must run an action, not what the action means."""

    ATOMIC_HANDLER = "atomic_handler"
    MONITORED_OPTION = "monitored_option"
    COMPOSITE_OPTION = "composite_option"


class TerminalOwner(StrEnum):
    """Who turns one dispatched intention into a terminal result."""

    STEP_CONDITIONS = "step_conditions"
    RUNTIME_CONDITIONS = "runtime_conditions"
    CONTROLLER_TERMINAL = "controller_terminal"
    AFFORDANCE_DELIVERY = "affordance_delivery"


@dataclass(frozen=True, slots=True)
class OperationTerminal:
    """Completion authority resolved for one action at one observation."""

    owner: TerminalOwner
    conditions: tuple[Condition, ...] = ()


CompletionConditionFactory = Callable[
    [Action, Observation],
    tuple[Condition, ...] | None,
]
TerminalFactory = Callable[[Action, Observation, bool], OperationTerminal | None]
InteractionContractFactory = Callable[
    [Action, Observation | None],
    OperationInteractionContract,
]


@dataclass(frozen=True, slots=True)
class OperationRisk:
    """What one attempt of this action spends from a plan's risk budgets."""

    pointer_actions: int = 0
    purchase_actions: int = 0
    native_assisted_actions: int = 0

    def as_tuple(self) -> tuple[int, int, int]:
        return (
            self.pointer_actions,
            self.purchase_actions,
            self.native_assisted_actions,
        )


# The wire fields one action projects onto a native request. Every key is a
# `NativeCommandRequest` field name; anything omitted keeps its default, and the
# same defaults are what an acknowledgement is checked against.
WireFields = dict[str, object]
WireFieldFactory = Callable[[Action], WireFields]

RiskFactory = Callable[[Action], OperationRisk]
PrimitiveActionBoundFactory = Callable[[Action], int]


def unresolved_terminal(*, selected_affordance: bool = False) -> OperationTerminal:
    """Return the only valid terminal when no effect witness is defined."""

    return OperationTerminal(
        owner=(
            TerminalOwner.AFFORDANCE_DELIVERY
            if selected_affordance
            else TerminalOwner.STEP_CONDITIONS
        )
    )


def runtime_control_terminal(
    action: Action,
) -> OperationTerminal | None:
    """Resolve terminals for unadapted run-control mechanics only."""

    if isinstance(action, PauseAction):
        return OperationTerminal(
            owner=TerminalOwner.RUNTIME_CONDITIONS,
            conditions=(
                Condition(
                    kind=ConditionKind.FIELD,
                    path=ConditionPath.TELEMETRY_GAME_PAUSED,
                    operator=ConditionOperator.EQUALS,
                    expected=action.paused,
                    max_age_seconds=3.0,
                ),
            ),
        )
    if isinstance(action, SetSpeedAction):
        return OperationTerminal(
            owner=TerminalOwner.RUNTIME_CONDITIONS,
            conditions=(
                Condition(
                    kind=ConditionKind.FIELD,
                    path=ConditionPath.TELEMETRY_GAME_PAUSED,
                    operator=ConditionOperator.EQUALS,
                    expected=False,
                    max_age_seconds=3.0,
                ),
                Condition(
                    kind=ConditionKind.FIELD,
                    path=ConditionPath.TELEMETRY_GAME_SPEED_MULTIPLIER,
                    operator=ConditionOperator.EQUALS,
                    expected=GAME_SPEED_MULTIPLIER_BY_GEAR[action.speed],
                    max_age_seconds=3.0,
                ),
            ),
        )
    if isinstance(action, WaitAction):
        return OperationTerminal(owner=TerminalOwner.CONTROLLER_TERMINAL)
    return None



def resolve_context_action_interaction(
    action: Action,
    observation: Observation | None = None,
) -> OperationInteractionContract:
    """Resolve the contract for one exact context semantic.

    `perform_context_action` cannot have a single contract. Every case is an
    ordinary order broadcast to the current selection, but what counts as
    success differs by semantic: `operate` succeeds when Kenshi is running the
    machine, while an unclassified order can only honestly claim that Kenshi
    accepted it. Collapsing those into one milestone would let acceptance be
    reported as achievement.

    New semantics stay at `ORDER_ACCEPTED` until evidence proves a stronger
    milestone for them specifically.
    """

    semantic = getattr(action, "context_action", None)
    milestone = (
        CompletionMilestone.ACTIVITY_RUNNING
        if semantic == ContextActionKind.OPERATE
        else CompletionMilestone.ORDER_ACCEPTED
    )
    return ordinary_order(
        recipients=RecipientScope.CURRENT_SELECTION,
        milestone=milestone,
    )



@dataclass(frozen=True, slots=True)
class OperationDefinition:
    """Everything the runtime must know to route one typed action safely."""

    kind: str
    version: str
    operation_type: type[BaseModel]
    summary: str
    argument_source: str
    allowed_control_modes: frozenset[ControlMode]
    required_capabilities: frozenset[str]
    capability_aliases: frozenset[str]
    pointer_class: PointerActionClass
    native_assisted: bool
    risk: OperationRisk
    max_primitive_actions: int
    reference_fields: tuple[str, ...]
    idempotency: IdempotencyPolicy
    execution: OperationExecution
    receipt_kind: str
    bind: Callable[[Action, Observation], OperationBinding]
    # The native command this operation dispatches, or empty when it sends none.
    # Declared rather than derived: see `native_wire_command_for`.
    wire_command: str = ""
    # How this action becomes wire fields. One mapping, used in both directions:
    # forward it is the request, backward an acknowledgement matches iff it
    # carries the same fields. They used to be separate hand-written chains, and
    # `perform_character_order` was missing from both - the request dropped its
    # order name and the matcher returned a silent False about an order the game
    # had already carried out. One function cannot be half-added.
    project_wire_fields: WireFieldFactory | None = field(
        default=None,
        repr=False,
        compare=False,
    )
    handler_key: str = ""
    emits_world_command: bool = True
    # Whether successful completion is evidence of progress for scheduler
    # liveness accounting. This is definition-owned so the coordinator never
    # needs to know which semantic operation is observe-only.
    counts_as_progress: bool = True
    requires_fresh_telemetry: bool = True
    # How this operation addresses Kenshi. Exactly one of these is populated:
    # a static contract, or a resolver for operations whose scope depends on
    # the exact action - `perform_context_action` needs different contracts for
    # different context semantics, so one contract per operation kind would be
    # a lie. The resolver receives an optional observation because authorability
    # is asked before any action exists.
    interaction: OperationInteractionContract | None = None
    resolve_interaction: InteractionContractFactory | None = field(
        default=None,
        repr=False,
        compare=False,
    )
    # A resolver's invariant recipient scope, declared once so authorability can
    # be answered before an action exists. Only meaningful with a resolver.
    _dynamic_recipient_scope: RecipientScope = RecipientScope.NONE
    derive_risk: RiskFactory | None = field(
        default=None,
        repr=False,
        compare=False,
    )
    derive_primitive_action_bound: PrimitiveActionBoundFactory | None = field(
        default=None,
        repr=False,
        compare=False,
    )
    # The handler itself returns a typed terminal verdict based on evidence it
    # owns, so a caller must not invent a redundant postcondition.
    controller_verified: bool = False
    # Atomic native actions declare their accepted terminal reasons here. The
    # executor consumes this generically, so adding a new exact native command
    # cannot succeed in the controller and then fall through as untyped.
    native_terminal_success_reasons: frozenset[str] = frozenset()
    # Reasons that prove Kenshi adopted the order without carrying it out. The
    # character holds an AI goal it can only act on while the world runs, so a
    # terminal here is acceptance and the runtime still owes it a running world.
    native_task_started_reasons: frozenset[str] = frozenset()
    # A deterministic effect derived from the action and its immediate
    # pre-dispatch observation. `None` means this operation has no effect-level
    # condition; an empty tuple means the runtime owns one but the required
    # baseline is unavailable, which fails closed before dispatch.
    derive_completion_conditions: CompletionConditionFactory | None = field(
        default=None,
        repr=False,
        compare=False,
    )
    derive_terminal: TerminalFactory | None = field(
        default=None,
        repr=False,
        compare=False,
    )
    # Optional observation-specific visibility. Capabilities answer whether an
    # action kind exists; this answers whether its declared argument source
    # contains at least one currently bindable choice.
    authorable_when: Callable[[Observation], bool] | None = field(
        default=None,
        repr=False,
        compare=False,
    )

    def __post_init__(self) -> None:
        if not self.handler_key:
            raise ValueError(f"Operation {self.kind!r} must declare one handler key.")
        if (self.interaction is None) == (self.resolve_interaction is None):
            raise ValueError(
                f"Operation {self.kind!r} must declare exactly one of a static "
                "interaction contract or a contract resolver."
            )

    def interaction_for(
        self,
        action: Action | None = None,
        observation: Observation | None = None,
    ) -> OperationInteractionContract:
        """Resolve this operation's sole interaction contract.

        The registry is the only place recipient scope is decided. Transport
        validation and native parsing consume the resolved contract; they never
        keep their own command-name exception lists.
        """

        if self.interaction is not None:
            return self.interaction
        if self.resolve_interaction is None:  # pragma: no cover - __post_init__ forbids
            raise RuntimeError(f"Operation {self.kind!r} resolves no interaction contract.")
        if action is None:
            raise ValueError(
                f"Operation {self.kind!r} resolves its interaction contract from the "
                "exact action, which was not supplied."
            )
        return self.resolve_interaction(action, observation)

    def recipient_scope_for(
        self,
        action: Action | None = None,
        observation: Observation | None = None,
    ) -> RecipientScope:
        """The scope this operation addresses, for authorability and dispatch."""

        if self.interaction is not None:
            return self.interaction.recipient_scope
        if action is None:
            # A dynamic contract cannot be resolved without its action. Every
            # current resolver keeps recipient scope fixed across its subcases
            # and varies only the milestone, so the shared scope is exact rather
            # than a guess; a resolver that varies scope must declare it here.
            return self._dynamic_recipient_scope
        return self.interaction_for(action, observation).recipient_scope

    def risk_for(self, action: Action) -> OperationRisk:
        """Resolve risk from this exact action without weakening the ceiling."""

        risk = self.derive_risk(action) if self.derive_risk is not None else self.risk
        if min(risk.as_tuple()) < 0:
            raise RuntimeError(f"Operation {self.kind!r} derived negative risk.")
        return risk

    def primitive_action_bound_for(self, action: Action) -> int:
        """Resolve the exact transaction bound under the declared maximum."""

        bound = (
            self.derive_primitive_action_bound(action)
            if self.derive_primitive_action_bound is not None
            else self.max_primitive_actions
        )
        if not 0 <= bound <= self.max_primitive_actions:
            raise RuntimeError(
                f"Operation {self.kind!r} derived {bound} primitives "
                f"outside its declared 0-{self.max_primitive_actions} bound."
            )
        return bound

    def missing_capabilities(self, capabilities: set[str] | frozenset[str]) -> list[str]:
        """Required capabilities absent from an observation, alias-aware.

        A capability with accepted aliases is satisfied by any one of them, so a
        plug-in that still emits the legacy name is not treated as incapable.
        """

        missing: list[str] = []
        for required in sorted(self.required_capabilities):
            if required in capabilities:
                continue
            if required in self.capability_aliases and (
                self.capability_aliases & set(capabilities)
            ):
                continue
            missing.append(required)
        return missing

    def allows_control_mode(self, control_mode: ControlMode) -> bool:
        return control_mode in self.allowed_control_modes

    def resolve_terminal(
        self,
        action: Action,
        observation: Observation,
        *,
        selected_affordance: bool = False,
    ) -> OperationTerminal:
        """Resolve this definition's sole terminal authority before dispatch."""

        if self.derive_terminal is not None:
            terminal = self.derive_terminal(action, observation, selected_affordance)
            if terminal is not None:
                return terminal
        if self.controller_verified:
            return OperationTerminal(owner=TerminalOwner.CONTROLLER_TERMINAL)
        if self.derive_completion_conditions is None:
            return unresolved_terminal(selected_affordance=selected_affordance)
        conditions = self.derive_completion_conditions(action, observation)
        if conditions is None:
            return unresolved_terminal(selected_affordance=selected_affordance)
        return OperationTerminal(
            owner=TerminalOwner.RUNTIME_CONDITIONS,
            conditions=conditions,
        )

    def is_currently_authorable(self, observation: Observation | None) -> bool:
        """Whether this operation could be dispatched against this observation.

        Affordance enumeration consults this, so the planner is never offered a
        choice its own definition would refuse. Before Slice 1 these were two
        authorities that disagreed: a live two-character start offered
        `harvest_resource` on an iron deposit that could not be harvested,
        because enumeration never asked.
        """

        if observation is None:
            return True
        if not self.satisfies_recipient_scope(observation):
            return False
        return self.authorable_when is None or self.authorable_when(observation)

    def satisfies_recipient_scope(
        self,
        observation: Observation,
        action: Action | None = None,
    ) -> bool:
        """Whether the current selection can supply this contract's recipients.

        `CURRENT_SELECTION` needs at least one selected character and a primary
        within that set. `PRIMARY` needs an exported primary. Crucially, neither
        demands a singleton: an order that broadcasts to the selection is not
        made invalid by a second character being selected.
        """

        scope = self.recipient_scope_for(action, observation)
        if scope is RecipientScope.NONE:
            return True
        telemetry = observation.telemetry
        if telemetry is None or observation.telemetry_stale:
            return False
        selected_ids = telemetry.selected_character_ids
        primary_id = telemetry.primary_character_id
        if scope is RecipientScope.PRIMARY:
            return bool(primary_id) and primary_id in selected_ids
        if scope is RecipientScope.CURRENT_SELECTION:
            return bool(selected_ids) and primary_id in selected_ids
        if scope is RecipientScope.NAMED_BODY:
            # Deliberately no roster and no selection requirement. This scope
            # exists for the moment both are gone: every character dead, the
            # squad empty, nothing selected. Demanding recipients here would
            # make the only recovering operation unreachable exactly when it is
            # the whole point.
            return True
        # EXPLICIT_RECIPIENTS names its own characters through the typed action
        # or binding, so it needs a roster rather than a particular selection.
        return bool(telemetry.roster)


@dataclass(frozen=True, slots=True)
class BoundOperation:
    """One current, typed operation ready for its definition's handler."""

    definition: OperationDefinition
    operation: Action
    binding: OperationBinding
    # Deterministic runtime/reflex operations have no planner offer to retain.
    # Keeping that absence explicit is more honest than forging provenance.
    affordance: BoundAffordance | None
    based_on_revision: WorldStateRevision
    identity: OperationIdentity


@dataclass(frozen=True, slots=True)
class OperationIdentity:
    """Stable semantic identity retained across fresh current-state binding.

    Rebinding is expected to advance the source revision and may move witnessed
    pointer geometry. Neither changes what was selected. Definition identity,
    authored arguments, affordance provenance, and stable domain references do.
    """

    fingerprint: str
    operation_kind: str
    definition_version: str
    handler_key: str
    operation_fingerprint: str
    affordance_fingerprint: str | None
    binding_fingerprint: str
    # Who this operation was authored to command. Identity previously covered
    # the definition, the typed action, the affordance, and the binding - none
    # of which mention who acts - so an order authored while A and B were
    # selected could be delivered to C after a lease wait without changing any
    # fingerprint.
    #
    # Deliberately outside structural equality and the fingerprint. A recipient
    # change has its own typed refusal, which names who the order would have
    # gone to instead; folding it into the fingerprint as well reported it as a
    # generic identity change and, worse, made an operation bound without an
    # observation differ from its own rebind purely because one could capture a
    # basis and the other could not.
    recipient_basis: AuthoredRecipientBasis | None = field(default=None, compare=False)


_VOLATILE_BINDING_IDENTITY_FIELDS = frozenset(
    {
        "bound",
        "reason",
        "resolved_bounds",
        "floor_up_bounds",
        "floor_down_bounds",
        "source_revision",
    }
)


def capture_recipient_basis(
    definition: OperationDefinition,
    action: Action,
    observation: Observation | None,
) -> AuthoredRecipientBasis | None:
    """Record who this operation was authored to command.

    Read from Kenshi's exported primary and selection, not from roster order:
    `primary_character_id` is the primary, and the first selected member of
    `telemetry.roster` is merely the first one the exporter happened to walk.
    """

    scope = definition.recipient_scope_for(action, observation)
    if scope is RecipientScope.NAMED_BODY:
        # The body named by the action is the recipient - it is what the order
        # acts on and what the agent becomes. `target_id` is deliberately not a
        # general recipient field: for every other operation the target is the
        # object acted upon rather than the character commanded, and conflating
        # those would make an iron deposit a recipient.
        named = getattr(action, "target_id", None)
        return AuthoredRecipientBasis.capture(
            scope,
            primary=None,
            selection=(),
            explicit_recipients=(named,) if isinstance(named, str) and named else (),
        )
    if scope is RecipientScope.EXPLICIT_RECIPIENTS:
        return AuthoredRecipientBasis.capture(
            scope,
            primary=None,
            selection=(),
            explicit_recipients=explicit_recipients_of(action),
        )
    if scope is RecipientScope.NONE:
        return AuthoredRecipientBasis.capture(scope, primary=None, selection=())
    telemetry = None if observation is None else observation.telemetry
    if telemetry is None:
        # No evidence to author against. Recording an empty basis would claim
        # the operation was authored for nobody, which a later populated basis
        # would then contradict; absent is the honest answer.
        return None
    return AuthoredRecipientBasis.capture(
        scope,
        primary=telemetry.primary_character_id,
        selection=telemetry.selected_character_ids,
    )


def _identity_json(value: object) -> object:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, tuple):
        return [_identity_json(item) for item in value]
    if isinstance(value, list):
        return [_identity_json(item) for item in value]
    return value


def _fingerprint(prefix: str, payload: object) -> str:
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
    )
    return f"{prefix}-{sha256(encoded.encode('utf-8')).hexdigest()[:20]}"


def operation_identity(
    definition: OperationDefinition,
    operation: Action,
    binding: OperationBinding,
    affordance: BoundAffordance | None,
    observation: Observation | None = None,
) -> OperationIdentity:
    """Build the one immutable identity used at scheduling and dispatch.

    `observation` supplies the evidence the recipient basis is captured from.
    Without it the basis is absent rather than empty: an empty basis would
    claim the operation was authored to command nobody, and a later populated
    basis would then read as a change that never happened.
    """

    if isinstance(binding, BindingFailure):
        raise ValueError("An unbound operation cannot have execution identity.")
    operation_payload = operation.model_dump(mode="json")
    operation_hash = _fingerprint("request", operation_payload)
    binding_payload = {
        "type": type(binding).__name__,
        **{
            item.name: _identity_json(getattr(binding, item.name))
            for item in fields(binding)
            if item.name not in _VOLATILE_BINDING_IDENTITY_FIELDS
        },
    }
    binding_hash = _fingerprint("binding", binding_payload)
    affordance_payload = (
        {
            "source": affordance.source.value,
            "semantic": affordance.semantic,
            "target": (
                affordance.target.model_dump(mode="json") if affordance.target is not None else None
            ),
            "parameters": [
                parameter.model_dump(mode="json") for parameter in affordance.parameters
            ],
            "execution": affordance.execution.value,
            "operation_kind": affordance.operation_kind,
        }
        if affordance is not None
        else None
    )
    affordance_hash = (
        _fingerprint("affordance", affordance_payload) if affordance_payload is not None else None
    )
    recipient_basis = capture_recipient_basis(definition, operation, observation)
    identity_payload = {
        "definition": {
            "kind": definition.kind,
            "version": definition.version,
            "handler_key": definition.handler_key,
        },
        "operation": operation_hash,
        "affordance": affordance_hash,
        "binding": binding_hash,
        # The resolved contract itself, so an operation whose interaction shape
        # changed between authoring and dispatch is a different operation.
        "interaction": definition.interaction_for(operation, observation).fingerprint(),
    }
    return OperationIdentity(
        fingerprint=_fingerprint("operation", identity_payload),
        operation_kind=operation.kind,
        definition_version=definition.version,
        handler_key=definition.handler_key,
        operation_fingerprint=operation_hash,
        affordance_fingerprint=affordance_hash,
        binding_fingerprint=binding_hash,
        recipient_basis=recipient_basis,
    )


def _selected_squad_member(
    action: Action,
    observation: Observation,
) -> tuple[Condition, ...] | None:
    if not isinstance(action, SelectSquadMemberExactAction):
        return ()
    return (
        Condition(
            kind=ConditionKind.FIELD,
            path=ConditionPath.TELEMETRY_UI_SELECTED_CHARACTER_ID,
            operator=ConditionOperator.EQUALS,
            expected=action.target_id,
            max_age_seconds=3.0,
            required_capabilities=["roster.basic"],
        ),
        Condition(
            kind=ConditionKind.FIELD,
            path=ConditionPath.TELEMETRY_SELECTED_CHARACTER_COUNT,
            operator=ConditionOperator.EQUALS,
            expected=1,
            max_age_seconds=3.0,
            required_capabilities=["roster.basic"],
        ),
    )



def _runtime_cognitive_definition(
    *,
    kind: str,
    operation_type: type[BaseModel],
    summary: str,
    argument_source: str,
    handler_key: str,
    idempotency: IdempotencyPolicy = IdempotencyPolicy.SAFE_TO_RETRY,
    max_primitive_actions: int = 0,
    counts_as_progress: bool = True,
) -> OperationDefinition:
    return OperationDefinition(
        kind=kind,
        version="1.0",
        # Cognition and run control reach no part of Kenshi and command nobody.
        interaction=runtime_only(),
        operation_type=operation_type,
        summary=summary,
        argument_source=argument_source,
        allowed_control_modes=frozenset(ControlMode),
        required_capabilities=frozenset(),
        capability_aliases=frozenset(),
        pointer_class=PointerActionClass.COORDINATE_INDEPENDENT,
        native_assisted=False,
        risk=OperationRisk(),
        max_primitive_actions=max_primitive_actions,
        reference_fields=(),
        idempotency=idempotency,
        execution=OperationExecution.ATOMIC_HANDLER,
        receipt_kind="runtime_control",
        bind=bind_runtime_cognitive,
        handler_key=handler_key,
        emits_world_command=False,
        counts_as_progress=counts_as_progress,
        requires_fresh_telemetry=False,
        controller_verified=True,
    )


NOOP_DEFINITION = _runtime_cognitive_definition(
    kind="noop",
    operation_type=NoopAction,
    summary="Acknowledge that the current state requires no game input.",
    argument_source="The runtime offer supplies the optional reason.",
    handler_key="runtime.noop",
    max_primitive_actions=0,
    counts_as_progress=False,
)
STOP_DEFINITION = _runtime_cognitive_definition(
    kind="stop",
    operation_type=StopAction,
    summary="End the agent run without sending game input.",
    argument_source="The runtime offer supplies the stop reason.",
    handler_key="runtime.stop",
    idempotency=IdempotencyPolicy.AT_MOST_ONCE,
    max_primitive_actions=1,
)
CONSULT_ADVISOR_DEFINITION = _runtime_cognitive_definition(
    kind="consult_advisor",
    operation_type=ConsultAdvisorAction,
    summary="Request bounded read-only strategic advice.",
    argument_source="The selected offer supplies the question and focus.",
    handler_key="cognition.advisor",
)
RECALL_MEMORY_DEFINITION = _runtime_cognitive_definition(
    kind="recall_memory",
    operation_type=RecallMemoryAction,
    summary="Read bounded continuity records without game input.",
    argument_source="The selected offer supplies the source and query.",
    handler_key="cognition.memory",
)
READ_FIELDBOOK_DEFINITION = _runtime_cognitive_definition(
    kind="read_fieldbook",
    operation_type=ReadFieldbookAction,
    summary="Read bounded fieldbook context without game input.",
    argument_source="The selected offer supplies the project or entry reference.",
    handler_key="cognition.fieldbook",
)
OPEN_TOPIC_DEFINITION = _runtime_cognitive_definition(
    kind="open_topic",
    operation_type=OpenTopicAction,
    summary="Open one topic of the guide to the game without game input.",
    argument_source="The selected offer supplies the topic.",
    handler_key="cognition.topic",
)


def _runtime_control_definition(
    *,
    kind: str,
    operation_type: type[BaseModel],
    summary: str,
    handler_key: str,
    interaction: OperationInteractionContract,
    execution: OperationExecution = OperationExecution.ATOMIC_HANDLER,
    pointer_class: PointerActionClass = PointerActionClass.COORDINATE_INDEPENDENT,
) -> OperationDefinition:
    return OperationDefinition(
        kind=kind,
        version="1.0",
        interaction=interaction,
        operation_type=operation_type,
        summary=summary,
        argument_source="Runtime-internal control authority.",
        allowed_control_modes=frozenset(ControlMode),
        required_capabilities=frozenset(),
        capability_aliases=frozenset(),
        pointer_class=pointer_class,
        native_assisted=False,
        risk=OperationRisk(),
        max_primitive_actions=1,
        reference_fields=(),
        idempotency=IdempotencyPolicy.AT_MOST_ONCE,
        execution=execution,
        receipt_kind="runtime_control",
        bind=bind_runtime_control,
        handler_key=handler_key,
        derive_terminal=lambda action, observation, selected: runtime_control_terminal(action),
        requires_fresh_telemetry=False,
    )


PAUSE_DEFINITION = _runtime_control_definition(
    kind="pause",
    operation_type=PauseAction,
    summary="Request one exact paused or running playback state.",
    handler_key="runtime.pause",
    # Playback is game-wide: it suspends every character and every retained
    # order at once. Its terminal is the observed world state, not delivery.
    interaction=global_ui(milestone=CompletionMilestone.WORLD_OUTCOME_OBSERVED),
)
SET_SPEED_DEFINITION = _runtime_control_definition(
    kind="set_speed",
    operation_type=SetSpeedAction,
    summary="Set running playback speed to gear 1 (1x), 2 (3x), or 3 (5x).",
    handler_key="runtime.set_speed",
    interaction=global_ui(milestone=CompletionMilestone.WORLD_OUTCOME_OBSERVED),
)
WAIT_DEFINITION = _runtime_control_definition(
    kind="wait",
    operation_type=WaitAction,
    summary="Observe for one bounded interval without sending input.",
    handler_key="runtime.wait",
    # Waiting sends nothing, but it is only meaningful while the world runs.
    interaction=runtime_only(playback=PlaybackRequirement.RUNNING_FOR_PROGRESS),
)
APPROACH_DIALOGUE_TARGET_DEFINITION = OperationDefinition(
    kind="approach_dialogue_target",
    wire_command="approach_confirmed_vendor",
    project_wire_fields=_wire_target(),
    version="1.0",
    interaction=ordinary_order(
        recipients=RecipientScope.CURRENT_SELECTION,
        milestone=CompletionMilestone.WORLD_OUTCOME_OBSERVED,
    ),
    operation_type=ApproachDialogueTargetAction,
    summary=(
        "Issue Kenshi's native talk-to order for the complete current selection "
        "and one exact current target. The primary selected character remains "
        "the exact monitored speaker. The native order may open nearby dialogue "
        "while paused and otherwise owns the pathing lifecycle. Do not add a "
        "separate unpause step."
    ),
    argument_source="target_id must be an exact id from the observation's dialogue_targets.",
    allowed_control_modes=frozenset({ControlMode.NATIVE_ASSISTED}),
    required_capabilities=frozenset(
        {
            NATIVE_APPROACH_CAPABILITY,
            "identity.stable_handles",
            "nearby.characters",
            "nearby.roles",
        }
    ),
    capability_aliases=NATIVE_APPROACH_CAPABILITY_ALIASES,
    pointer_class=PointerActionClass.COORDINATE_INDEPENDENT,
    native_assisted=True,
    risk=OperationRisk(native_assisted_actions=1),
    max_primitive_actions=4,
    reference_fields=("target_id",),
    idempotency=IdempotencyPolicy.AT_MOST_ONCE,
    execution=OperationExecution.MONITORED_OPTION,
    receipt_kind="semantic_approach",
    bind=bind_approach_dialogue_target,
    handler_key="dialogue.approach_dialogue_target",
    controller_verified=True,
)


SELECT_SQUAD_MEMBER_EXACT_DEFINITION = OperationDefinition(
    kind="select_squad_member_exact",
    wire_command="select_squad_member",
    project_wire_fields=_wire_target(),
    version="1.0",
    interaction=selection_mutation(),
    operation_type=SelectSquadMemberExactAction,
    summary=(
        "Select one exact current squad member by stable native identity and "
        "verify the singular resulting selection before acknowledging completion."
    ),
    argument_source="target_id is copied from one exact current squad entry.",
    allowed_control_modes=frozenset({ControlMode.NATIVE_ASSISTED}),
    required_capabilities=frozenset(
        {
            NATIVE_SQUAD_SELECTION_CAPABILITY,
            "identity.stable_handles",
            "roster.basic",
        }
    ),
    capability_aliases=frozenset(),
    pointer_class=PointerActionClass.COORDINATE_INDEPENDENT,
    native_assisted=True,
    risk=OperationRisk(native_assisted_actions=1),
    max_primitive_actions=1,
    reference_fields=("target_id",),
    idempotency=IdempotencyPolicy.AT_MOST_ONCE,
    execution=OperationExecution.ATOMIC_HANDLER,
    receipt_kind="semantic_squad_selection",
    bind=bind_select_squad_member_exact,
    handler_key="movement.select_squad_member_exact",
    derive_completion_conditions=_selected_squad_member,
    controller_verified=True,
    native_terminal_success_reasons=frozenset({"exact_squad_member_selected"}),
    authorable_when=exact_squad_member_selection_is_currently_authorable,
)


ADD_SQUAD_MEMBER_TO_SELECTION_DEFINITION = OperationDefinition(
    kind="add_squad_member_to_selection",
    wire_command="add_squad_member_to_selection",
    project_wire_fields=_wire_target(),
    version="1.0",
    interaction=selection_mutation(),
    operation_type=AddSquadMemberToSelectionAction,
    summary=(
        "Add one unselected living squad member to the current multi-character "
        "selection by stable native identity without deselecting currently "
        "selected members."
    ),
    argument_source="target_id is copied from one unselected living roster entry.",
    allowed_control_modes=frozenset({ControlMode.NATIVE_ASSISTED}),
    required_capabilities=frozenset(
        {
            NATIVE_ADD_SQUAD_SELECTION_CAPABILITY,
            "identity.stable_handles",
            "roster.basic",
            "selection.complete",
        }
    ),
    capability_aliases=frozenset(),
    pointer_class=PointerActionClass.COORDINATE_INDEPENDENT,
    native_assisted=True,
    risk=OperationRisk(native_assisted_actions=1),
    max_primitive_actions=1,
    reference_fields=("target_id",),
    idempotency=IdempotencyPolicy.AT_MOST_ONCE,
    execution=OperationExecution.ATOMIC_HANDLER,
    receipt_kind="semantic_squad_selection",
    bind=bind_add_squad_member_to_selection,
    handler_key="movement.add_squad_member_to_selection",
    controller_verified=True,
    native_terminal_success_reasons=frozenset({"squad_member_added_to_selection"}),
    authorable_when=add_squad_member_selection_is_currently_authorable,
)


REMOVE_SQUAD_MEMBER_FROM_SELECTION_DEFINITION = OperationDefinition(
    kind="remove_squad_member_from_selection",
    wire_command="remove_squad_member_from_selection",
    project_wire_fields=_wire_target(),
    version="1.0",
    interaction=selection_mutation(),
    operation_type=RemoveSquadMemberFromSelectionAction,
    summary=(
        "Remove one currently selected squad member from a multi-character "
        "selection while preserving a valid primary character among the "
        "remaining selected members."
    ),
    argument_source="target_id is copied from one currently selected roster entry.",
    allowed_control_modes=frozenset({ControlMode.NATIVE_ASSISTED}),
    required_capabilities=frozenset(
        {
            NATIVE_REMOVE_SQUAD_SELECTION_CAPABILITY,
            "identity.stable_handles",
            "roster.basic",
            "selection.complete",
        }
    ),
    capability_aliases=frozenset(),
    pointer_class=PointerActionClass.COORDINATE_INDEPENDENT,
    native_assisted=True,
    risk=OperationRisk(native_assisted_actions=1),
    max_primitive_actions=1,
    reference_fields=("target_id",),
    idempotency=IdempotencyPolicy.AT_MOST_ONCE,
    execution=OperationExecution.ATOMIC_HANDLER,
    receipt_kind="semantic_squad_selection",
    bind=bind_remove_squad_member_from_selection,
    handler_key="movement.remove_squad_member_from_selection",
    controller_verified=True,
    native_terminal_success_reasons=frozenset({"squad_member_removed_from_selection"}),
    authorable_when=remove_squad_member_selection_is_currently_authorable,
)


SELECT_PLATOON_DEFINITION = OperationDefinition(
    kind="select_platoon",
    wire_command="select_platoon",
    project_wire_fields=_wire_target(),
    version="1.0",
    interaction=selection_mutation(),
    operation_type=SelectPlatoonAction,
    summary=(
        "Switch Kenshi's active squad tab to one exact player platoon and "
        "select all of its living members together."
    ),
    argument_source="target_id is copied from one exact telemetry.platoons entry.",
    allowed_control_modes=frozenset({ControlMode.NATIVE_ASSISTED}),
    required_capabilities=frozenset(
        {
            NATIVE_SELECT_PLATOON_CAPABILITY,
            "identity.stable_handles",
            "roster.basic",
            "selection.complete",
            "platoons.membership",
            "platoons.active",
        }
    ),
    capability_aliases=frozenset(),
    pointer_class=PointerActionClass.COORDINATE_INDEPENDENT,
    native_assisted=True,
    risk=OperationRisk(native_assisted_actions=1),
    max_primitive_actions=1,
    reference_fields=("target_id",),
    idempotency=IdempotencyPolicy.AT_MOST_ONCE,
    execution=OperationExecution.ATOMIC_HANDLER,
    receipt_kind="semantic_squad_selection",
    bind=bind_select_platoon,
    handler_key="movement.select_platoon",
    controller_verified=True,
    native_terminal_success_reasons=frozenset({"platoon_selected"}),
    authorable_when=select_platoon_is_currently_authorable,
)


ASSIGN_CHARACTER_TO_PLATOON_DEFINITION = OperationDefinition(
    kind="assign_character_to_platoon",
    wire_command="assign_character_to_platoon",
    project_wire_fields=_wire_assign_platoon,
    version="1.0",
    interaction=selection_mutation(),
    operation_type=AssignCharacterToPlatoonAction,
    summary=(
        "Reassign one living player character into an existing player platoon, "
        "preserving selection handles across container migration and switching "
        "the active squad tab if the previous platoon becomes empty."
    ),
    argument_source=(
        "target_id is copied from telemetry.roster and destination_platoon_id "
        "from a distinct telemetry.platoons entry."
    ),
    allowed_control_modes=frozenset({ControlMode.NATIVE_ASSISTED}),
    required_capabilities=frozenset(
        {
            NATIVE_ASSIGN_PLATOON_CAPABILITY,
            "identity.stable_handles",
            "roster.basic",
            "platoons.membership",
            "platoons.active",
        }
    ),
    capability_aliases=frozenset(),
    pointer_class=PointerActionClass.COORDINATE_INDEPENDENT,
    native_assisted=True,
    risk=OperationRisk(native_assisted_actions=1),
    max_primitive_actions=1,
    reference_fields=("target_id", "destination_platoon_id"),
    idempotency=IdempotencyPolicy.AT_MOST_ONCE,
    execution=OperationExecution.ATOMIC_HANDLER,
    receipt_kind="semantic_platoon_management",
    bind=bind_assign_character_to_platoon,
    handler_key="movement.assign_character_to_platoon",
    controller_verified=True,
    native_terminal_success_reasons=frozenset({"character_assigned_to_platoon"}),
    authorable_when=assign_character_to_platoon_is_currently_authorable,
)


SPLIT_CHARACTER_TO_NEW_PLATOON_DEFINITION = OperationDefinition(
    kind="split_character_to_new_platoon",
    wire_command="split_character_to_new_platoon",
    project_wire_fields=_wire_target(),
    version="1.0",
    interaction=selection_mutation(),
    operation_type=SplitCharacterToNewPlatoonAction,
    summary=(
        "Create a new player squad and move one living player character out of "
        "a multi-member platoon into that newly created platoon."
    ),
    argument_source=(
        "target_id is copied from a living telemetry.roster entry whose "
        "current platoon has at least two members."
    ),
    allowed_control_modes=frozenset({ControlMode.NATIVE_ASSISTED}),
    required_capabilities=frozenset(
        {
            NATIVE_SPLIT_PLATOON_CAPABILITY,
            "identity.stable_handles",
            "roster.basic",
            "platoons.membership",
            "platoons.active",
        }
    ),
    capability_aliases=frozenset(),
    pointer_class=PointerActionClass.COORDINATE_INDEPENDENT,
    native_assisted=True,
    risk=OperationRisk(native_assisted_actions=1),
    max_primitive_actions=1,
    reference_fields=("target_id",),
    idempotency=IdempotencyPolicy.AT_MOST_ONCE,
    execution=OperationExecution.ATOMIC_HANDLER,
    receipt_kind="semantic_platoon_management",
    bind=bind_split_character_to_new_platoon,
    handler_key="movement.split_character_to_new_platoon",
    controller_verified=True,
    native_terminal_success_reasons=frozenset({"character_split_to_new_platoon"}),
    authorable_when=split_character_to_new_platoon_is_currently_authorable,
)


CLEAR_CHARACTER_JOBS_DEFINITION = OperationDefinition(
    kind="clear_character_jobs",
    wire_command="clear_character_jobs",
    project_wire_fields=_wire_target(),
    version="1.0",
    interaction=global_ui(
        milestone=CompletionMilestone.WORLD_OUTCOME_OBSERVED,
        recipients=RecipientScope.EXPLICIT_RECIPIENTS,
    ),
    operation_type=ClearCharacterJobsAction,
    summary=(
        "Clear standing player jobs and non-slave permanent jobs on one living "
        "squad member so retained assignments stop overriding new orders, while "
        "preserving engine-enforced _SLAVE_OBEDIENCE."
    ),
    argument_source=(
        "target_id is copied from a living telemetry.roster entry holding "
        "clearable standing jobs or non-slave permanent jobs."
    ),
    allowed_control_modes=frozenset({ControlMode.NATIVE_ASSISTED}),
    required_capabilities=frozenset(
        {
            NATIVE_CLEAR_CHARACTER_JOBS_CAPABILITY,
            "identity.stable_handles",
            "roster.basic",
            "roster.work_channels",
        }
    ),
    capability_aliases=frozenset(),
    pointer_class=PointerActionClass.COORDINATE_INDEPENDENT,
    native_assisted=True,
    risk=OperationRisk(native_assisted_actions=1),
    max_primitive_actions=1,
    reference_fields=("target_id",),
    idempotency=IdempotencyPolicy.AT_MOST_ONCE,
    execution=OperationExecution.ATOMIC_HANDLER,
    receipt_kind="semantic_job_management",
    bind=bind_clear_character_jobs,
    handler_key="movement.clear_character_jobs",
    controller_verified=True,
    native_terminal_success_reasons=frozenset({"character_jobs_cleared"}),
    authorable_when=clear_character_jobs_is_currently_authorable,
)


PERFORM_CONTEXT_ACTION_DEFINITION = OperationDefinition(
    kind="perform_context_action",
    wire_command="perform_context_action",
    project_wire_fields=_wire_context_action,
    version="1.0",
    resolve_interaction=resolve_context_action_interaction,
    _dynamic_recipient_scope=RecipientScope.CURRENT_SELECTION,
    operation_type=PerformContextAction,
    summary=(
        "Attempt one exact contextual action advertised by a current world object. "
        "The native controller rechecks the target and reviewed semantic task, then "
        "owns execution until Kenshi reports acceptance at the target. For a natural "
        "resource, operate assigns a standing background mining job that completes "
        "once an exact selected identity enters the engine's current-operator set "
        "and continues until cleared via clear_character_jobs."
    ),
    argument_source=(
        "target_id and context_action must be copied as an exact pair from the "
        "observation's context_targets."
    ),
    # Kept as a compatibility-level "issue the task" primitive. Planning uses
    # produce_resource_output, whose terminal is actual output rather than the
    # first observed AI goal.
    # Kenshi reports this the moment the character adopts the goal, which is why
    # it is a started reason rather than a success one.
    native_task_started_reasons=frozenset(
        {"context_task_started", "resource_operator_accepted"}
    ),
    allowed_control_modes=frozenset({ControlMode.NATIVE_ASSISTED}),
    required_capabilities=frozenset(
        {
            NATIVE_CONTEXT_ACTION_CAPABILITY,
            NATIVE_CONTEXT_TARGETS_CAPABILITY,
            "game.pause",
            "identity.stable_handles",
        }
    ),
    capability_aliases=frozenset(),
    pointer_class=PointerActionClass.COORDINATE_INDEPENDENT,
    native_assisted=True,
    risk=OperationRisk(native_assisted_actions=1),
    max_primitive_actions=4,
    reference_fields=("target_id", "context_action"),
    idempotency=IdempotencyPolicy.AT_MOST_ONCE,
    execution=OperationExecution.MONITORED_OPTION,
    receipt_kind="semantic_context_action",
    bind=bind_perform_context_action,
    handler_key="resources.perform_context_action",
    controller_verified=True,
    authorable_when=context_action_is_currently_authorable,
)

PRODUCE_RESOURCE_OUTPUT_DEFINITION = OperationDefinition(
    kind="produce_resource_output",
    wire_command="produce_resource_output",
    project_wire_fields=_wire_resource_output,
    version="1.0",
    interaction=ordinary_order(
        recipients=RecipientScope.CURRENT_SELECTION,
        milestone=CompletionMilestone.WORLD_OUTCOME_OBSERVED,
    ),
    operation_type=ProduceResourceOutputAction,
    summary=(
        "Keep one exact natural-resource order under option ownership until the "
        "resource output inventory reaches its requested exact threshold. Current "
        "operators come only from "
        "Kenshi's accepted-operator set; selection and queued work are not acceptance. "
        "Preserves the current running playback speed gear (or resumes a paused "
        "world at 1x). "
        "Work issued by this option is fully cleared before its terminal; an already "
        "accepted selected operator is adopted and left player-owned."
    ),
    argument_source=(
        "target_id must be copied from one natural_resource entry in "
        "context_targets that advertises operate."
    ),
    allowed_control_modes=frozenset({ControlMode.NATIVE_ASSISTED}),
    required_capabilities=frozenset(
        {
            NATIVE_PRODUCE_RESOURCE_CAPABILITY,
            NATIVE_CONTEXT_TARGETS_CAPABILITY,
            NATIVE_RESOURCE_OPERATOR_STATE_CAPABILITY,
            "game.pause",
            "game.speed",
            "identity.stable_handles",
        }
    ),
    capability_aliases=frozenset(),
    pointer_class=PointerActionClass.COORDINATE_INDEPENDENT,
    native_assisted=True,
    risk=OperationRisk(native_assisted_actions=1),
    max_primitive_actions=7,
    reference_fields=("target_id",),
    idempotency=IdempotencyPolicy.AT_MOST_ONCE,
    execution=OperationExecution.MONITORED_OPTION,
    receipt_kind="semantic_resource_production",
    bind=bind_produce_resource_output,
    handler_key="resources.produce_resource_output",
    controller_verified=True,
    # Adopting the job is progress; only stock in the output inventory proves
    # the operation itself finished.
    native_terminal_success_reasons=frozenset(
        {
            NATIVE_RESOURCE_OUTPUT_READY_RESULT,
            NATIVE_RESOURCE_TASK_RELEASED_RESULT,
        }
    ),
    authorable_when=resource_production_is_currently_authorable,
)


PERFORM_CHARACTER_ORDER_DEFINITION = OperationDefinition(
    kind="perform_character_order",
    wire_command="perform_character_order",
    project_wire_fields=_wire_character_order,
    version="1.0",
    interaction=ordinary_order(
        recipients=RecipientScope.CURRENT_SELECTION,
        milestone=CompletionMilestone.ORDER_ACCEPTED,
    ),
    operation_type=PerformCharacterOrderAction,
    summary=(
        "Issue one order Kenshi already advertises on one exact nearby person. "
        "Which orders a person affords is the game's own answer, published per "
        "target, so attacking, looting, and aiding are this one operation under "
        "different names rather than separate verbs with separate fences."
    ),
    argument_source=(
        "target_id must be an exact currently observed nearby character whose "
        "advertised tasks were probed this observation; order must be one of that "
        "person's advertised task names, lowercased, exactly as telemetry reported it."
    ),
    allowed_control_modes=frozenset({ControlMode.NATIVE_ASSISTED}),
    required_capabilities=frozenset(
        {
            "nearby.characters",
            NEARBY_ORDERABLE_TASKS_CAPABILITY,
            NATIVE_CHARACTER_ORDER_CAPABILITY,
        }
    ),
    capability_aliases=frozenset(),
    pointer_class=PointerActionClass.COORDINATE_INDEPENDENT,
    native_assisted=True,
    risk=OperationRisk(native_assisted_actions=1),
    max_primitive_actions=1,
    reference_fields=("target_id", "order"),
    idempotency=IdempotencyPolicy.AT_MOST_ONCE,
    execution=OperationExecution.MONITORED_OPTION,
    receipt_kind="semantic_character_order",
    bind=bind_perform_character_order,
    handler_key="movement.perform_character_order",
    controller_verified=True,
    # Kenshi has accepted the ordinary order, but an order such as
    # PLAYER_TALK_TO still needs world time before its visible outcome can
    # occur. Native dispatch owns the 1x resume and Python waits for this
    # terminal without sending a playback key.
    native_task_started_reasons=frozenset({"context_task_started"}),
    authorable_when=perform_character_order_is_currently_authorable,
)


PERFORM_OBJECT_ORDER_DEFINITION = OperationDefinition(
    kind="perform_object_order",
    wire_command="perform_object_order",
    project_wire_fields=_wire_object_order,
    version="1.0",
    interaction=ordinary_order(
        recipients=RecipientScope.CURRENT_SELECTION,
        milestone=CompletionMilestone.ORDER_ACCEPTED,
    ),
    operation_type=PerformObjectOrderAction,
    summary=(
        "Issue one order Kenshi currently advertises on one exact non-character "
        "world object (beds, chests, locked doors, cages, campfires, crafting "
        "benches, turrets, training dummies, ground items). Which orders an "
        "object affords is Kenshi's own context-menu answer per target, routed "
        "through newPlayerTaskSelectedCharacters rather than curated verb lists."
    ),
    argument_source=(
        "target_id must be an exact currently observed non-character entry in "
        "discovered_objects, or natural resource in world_targets, whose "
        "advertised tasks were probed this observation; "
        "order must be one of that object's advertised task names, lowercased, "
        "exactly as telemetry reported it."
    ),
    allowed_control_modes=frozenset({ControlMode.NATIVE_ASSISTED}),
    required_capabilities=frozenset(
        {
            NATIVE_OBJECT_ORDER_CAPABILITY,
            "identity.stable_handles",
        }
    ),
    capability_aliases=frozenset(),
    pointer_class=PointerActionClass.COORDINATE_INDEPENDENT,
    native_assisted=True,
    risk=OperationRisk(native_assisted_actions=1),
    max_primitive_actions=1,
    reference_fields=("target_id", "order"),
    idempotency=IdempotencyPolicy.AT_MOST_ONCE,
    execution=OperationExecution.MONITORED_OPTION,
    receipt_kind="semantic_object_order",
    bind=bind_perform_object_order,
    handler_key="movement.perform_object_order",
    controller_verified=True,
    native_task_started_reasons=frozenset({"context_task_started"}),
    authorable_when=perform_object_order_is_currently_authorable,
)

RESPOND_TO_IMMEDIATE_THREAT_DEFINITION = OperationDefinition(
    kind="respond_to_immediate_threat",
    wire_command="move_in_direction",
    project_wire_fields=_wire_direction,
    version="1.0",
    interaction=ordinary_order(
        recipients=RecipientScope.EXPLICIT_RECIPIENTS,
        milestone=CompletionMilestone.ORDER_ACCEPTED,
    ),
    operation_type=RespondToImmediateThreatAction,
    summary=(
        "Choose whether the exact selected actor engages or withdraws from an "
        "immediate threat. The runtime owns normal-speed playback, withdrawal "
        "geometry and pathing, threat and health monitoring, timeout, interruption, "
        "and a confirmed terminal pause."
    ),
    argument_source=(
        "actor_id must be the exact currently selected squad member; strategy is "
        "'engage' or 'withdraw'. This action appears only from a fresh paused "
        "immediate-threat state with grounded positions and safe squad health."
    ),
    allowed_control_modes=frozenset({ControlMode.NATIVE_ASSISTED}),
    required_capabilities=frozenset(
        {
            "game.pause",
            "game.speed",
            "nearby.visible_entities",
            "roster.health",
            NATIVE_DIRECTION_CAPABILITY,
        }
    ),
    capability_aliases=frozenset(),
    pointer_class=PointerActionClass.COORDINATE_INDEPENDENT,
    native_assisted=True,
    risk=OperationRisk(native_assisted_actions=1),
    # Withdrawal may spend the complete four-primitive native movement budget;
    # the wrapper then owns one additional terminal pause.
    max_primitive_actions=5,
    reference_fields=("actor_id", "strategy"),
    idempotency=IdempotencyPolicy.AT_MOST_ONCE,
    execution=OperationExecution.MONITORED_OPTION,
    receipt_kind="semantic_threat_response",
    bind=bind_respond_to_immediate_threat,
    handler_key="movement.respond_to_immediate_threat",
    controller_verified=True,
    authorable_when=threat_response_is_currently_authorable,
)


OPEN_TRADE_WINDOW_DEFINITION = OperationDefinition(
    kind="open_trade_window",
    wire_command="open_trade_window",
    project_wire_fields=_wire_trade_window,
    version="1.0",
    interaction=global_ui(
        recipients=RecipientScope.NONE,
        milestone=CompletionMilestone.WORLD_OUTCOME_OBSERVED,
        selection=SelectionDependency.NONE,
        playback=PlaybackRequirement.PAUSED_TRANSACTION,
    ),
    operation_type=OpenTradeWindowAction,
    summary=(
        "Open two inventories side by side, which is the state a transfer acts "
        "in, only after the other owner is inside a conservative local "
        "interaction fence. Kenshi's own window types are money_trading, looting and auto; the "
        "single-inventory opener shows a character's personal gear instead, "
        "which is the stealing view and cannot host a transfer. After opening, "
        "Kenshi's exact trade-range predicate is still the terminal authority."
    ),
    argument_source=(
        "first_owner_id and second_owner_id are copied from any observed squad "
        "member, nearby character, or world target."
    ),
    allowed_control_modes=frozenset({ControlMode.NATIVE_ASSISTED}),
    required_capabilities=frozenset(
        {NATIVE_TRADE_WINDOW_CAPABILITY, "identity.stable_handles"}
    ),
    capability_aliases=frozenset(),
    pointer_class=PointerActionClass.COORDINATE_INDEPENDENT,
    native_assisted=True,
    risk=OperationRisk(native_assisted_actions=1),
    max_primitive_actions=4,
    reference_fields=("first_owner_id", "second_owner_id", "window_type"),
    idempotency=IdempotencyPolicy.AT_MOST_ONCE,
    execution=OperationExecution.ATOMIC_HANDLER,
    receipt_kind="semantic_context_inventory",
    bind=bind_open_trade_window,
    handler_key="resources.open_trade_window",
    controller_verified=True,
    native_terminal_success_reasons=frozenset({"trade_window_open"}),
    # Kenshi records the pairing and opens both windows on a later GUI update,
    # so acceptance is not the outcome: the terminal is two windows observed.
    native_task_started_reasons=frozenset({"trade_window_requested"}),
    authorable_when=trade_window_is_currently_authorable,
)


CLOSE_ACTIVE_INTERFACE_DEFINITION = OperationDefinition(
    kind="close_active_interface",
    wire_command="close_active_interface",
    project_wire_fields=_wire_nothing,
    version="1.0",
    interaction=global_ui(milestone=CompletionMilestone.WORLD_OUTCOME_OBSERVED),
    operation_type=CloseActiveInterfaceAction,
    summary=(
        "Return from the current blocking interface to the world through Kenshi's "
        "own close methods. This covers Prospecting, dialogue, message boxes, "
        "trade and inventory windows, and ordinary GUI windows."
    ),
    argument_source="No arguments; current UI telemetry is the exact binding.",
    allowed_control_modes=frozenset({ControlMode.NATIVE_ASSISTED}),
    required_capabilities=frozenset({NATIVE_CLOSE_INTERFACE_CAPABILITY}),
    capability_aliases=frozenset(),
    pointer_class=PointerActionClass.COORDINATE_INDEPENDENT,
    native_assisted=True,
    risk=OperationRisk(native_assisted_actions=1),
    max_primitive_actions=1,
    reference_fields=(),
    idempotency=IdempotencyPolicy.SAFE_TO_RETRY,
    execution=OperationExecution.ATOMIC_HANDLER,
    receipt_kind="semantic_interface_close",
    bind=bind_close_active_interface,
    handler_key="resources.close_active_interface",
    controller_verified=True,
    native_terminal_success_reasons=frozenset({"active_interface_closed"}),
    authorable_when=active_interface_is_open,
)


CONFIRM_CHARACTER_EDITOR_DEFINITION = OperationDefinition(
    kind="confirm_character_editor",
    wire_command="confirm_character_editor",
    project_wire_fields=_wire_nothing,
    version="1.0",
    interaction=global_ui(
        milestone=CompletionMilestone.WORLD_OUTCOME_OBSERVED,
        playback=PlaybackRequirement.PAUSED_TRANSACTION,
    ),
    operation_type=ConfirmCharacterEditorAction,
    summary=(
        "Accept the character currently held in Kenshi's mandatory appearance "
        "editor by invoking its exact native CONFIRM control. Completion belongs "
        "to a later engine frame in which character-editor mode is absent."
    ),
    argument_source="No arguments; current character-editor telemetry is the binding.",
    allowed_control_modes=frozenset({ControlMode.NATIVE_ASSISTED}),
    required_capabilities=frozenset({NATIVE_CONFIRM_CHARACTER_EDITOR_CAPABILITY}),
    capability_aliases=frozenset(),
    pointer_class=PointerActionClass.COORDINATE_INDEPENDENT,
    native_assisted=True,
    risk=OperationRisk(native_assisted_actions=1),
    max_primitive_actions=1,
    reference_fields=(),
    idempotency=IdempotencyPolicy.AT_MOST_ONCE,
    execution=OperationExecution.ATOMIC_HANDLER,
    receipt_kind="semantic_character_editor_confirmation",
    bind=bind_confirm_character_editor,
    handler_key="resources.confirm_character_editor",
    controller_verified=True,
    native_terminal_success_reasons=frozenset({"character_editor_confirmed"}),
    native_task_started_reasons=frozenset({"character_editor_confirmation_requested"}),
    authorable_when=character_editor_is_currently_authorable,
)


ACTIVATE_UI_CONTROL_DEFINITION = OperationDefinition(
    kind="activate_ui_control",
    wire_command="activate_ui_control",
    project_wire_fields=_wire_target("widget_name"),
    version="1.0",
    interaction=global_ui(milestone=CompletionMilestone.WORLD_OUTCOME_OBSERVED),
    operation_type=ActivateUIControlAction,
    summary=(
        "Activate an exact visible enabled MyGUI button control in an open window "
        "by invoking its native click handler."
    ),
    argument_source=(
        "widget_name, control_label, and window_name are copied from an open "
        "window's currently visible and enabled button control."
    ),
    allowed_control_modes=frozenset({ControlMode.NATIVE_ASSISTED}),
    required_capabilities=frozenset({"ui.visible_controls"}),
    capability_aliases=frozenset(),
    pointer_class=PointerActionClass.COORDINATE_INDEPENDENT,
    native_assisted=True,
    risk=OperationRisk(native_assisted_actions=1),
    max_primitive_actions=1,
    reference_fields=("widget_name",),
    idempotency=IdempotencyPolicy.AT_MOST_ONCE,
    execution=OperationExecution.ATOMIC_HANDLER,
    receipt_kind="semantic_ui_control_activation",
    bind=bind_activate_ui_control,
    handler_key="resources.activate_ui_control",
    controller_verified=True,
    native_terminal_success_reasons=frozenset({"ui_control_activated"}),
    authorable_when=ui_control_is_currently_authorable,
)


SELECT_DIALOGUE_OPTION_DEFINITION = OperationDefinition(
    kind="select_dialogue_option",
    wire_command="select_dialogue_option",
    project_wire_fields=_wire_dialogue_option,
    version="1.0",
    interaction=global_ui(
        milestone=CompletionMilestone.WORLD_OUTCOME_OBSERVED,
        playback=PlaybackRequirement.PAUSED_TRANSACTION,
    ),
    operation_type=SelectDialogueOptionAction,
    summary=(
        "Choose one exact current dialogue reply through Kenshi's dialogue model. "
        "The conversation target, displayed index, and exact caption are all "
        "revalidated on the game thread before the reply is selected."
    ),
    argument_source=(
        "dialogue_target_id, option_index, and option_text are copied exactly from "
        "the currently open dialogue and its complete ordered option list."
    ),
    allowed_control_modes=frozenset({ControlMode.NATIVE_ASSISTED}),
    required_capabilities=frozenset(
        {NATIVE_DIALOGUE_OPTION_CAPABILITY, "ui.dialogue.options", "ui.dialogue.target"}
    ),
    capability_aliases=frozenset(),
    pointer_class=PointerActionClass.COORDINATE_INDEPENDENT,
    native_assisted=True,
    risk=OperationRisk(native_assisted_actions=1),
    max_primitive_actions=1,
    reference_fields=("dialogue_target_id", "option_index", "option_text"),
    idempotency=IdempotencyPolicy.AT_MOST_ONCE,
    execution=OperationExecution.ATOMIC_HANDLER,
    receipt_kind="semantic_dialogue_reply",
    bind=bind_select_dialogue_option,
    handler_key="resources.select_dialogue_option",
    controller_verified=True,
    native_terminal_success_reasons=frozenset(
        {"dialogue_closed", "dialogue_target_changed", "dialogue_options_changed"}
    ),
    native_task_started_reasons=frozenset({"dialogue_option_selected"}),
    authorable_when=dialogue_option_is_currently_authorable,
)


TRANSFER_ITEM_DEFINITION = OperationDefinition(
    kind="transfer_item",
    wire_command="transfer_item",
    project_wire_fields=_wire_transfer,
    version="1.0",
    interaction=global_ui(
        recipients=RecipientScope.NONE,
        milestone=CompletionMilestone.WORLD_OUTCOME_OBSERVED,
        selection=SelectionDependency.NONE,
        playback=PlaybackRequirement.PAUSED_TRANSACTION,
    ),
    operation_type=TransferItemAction,
    summary=(
        "Move a chosen number of one kind of goods between two open inventories, "
        "whatever owns them. "
        "Looting a body, buying from a shop, handing something to a squadmate "
        "and emptying a crate are one inventory-model act with different owners. "
        "Open both inventories first, then name the source slot and how many. "
        "Native code takes them from that slot and then from others in the same "
        "section holding the same goods, and adds them to the destination; when a "
        "shop trade is open, the project charges a simplified buy or sell value "
        "from Item::getValueSingle, without haggling. Taking what belongs to "
        "somebody else is theft by Kenshi's own rules: for every slot the owner "
        "may notice, as a buyer may notice stolen goods, and that ends the trade "
        "and closes every inventory. Success requires an observed move, not "
        "merely a returned call."
    ),
    argument_source=(
        "Copy source_owner_id and destination_owner_id from open_inventories, "
        "and section_name, slot_x, slot_y, item_name from one item in the "
        "source's own sections. quantity is how many of those goods to move, up "
        "to all that section holds. unit_price is what the receiver pays for one: "
        "item_base_value from an inventory that asks payment, item_sell_value to "
        "one, and 0 otherwise."
    ),
    allowed_control_modes=frozenset({ControlMode.NATIVE_ASSISTED}),
    required_capabilities=frozenset(
        {
            NATIVE_TRANSFER_CAPABILITY,
            "ui.inventory",
            "identity.stable_handles",
        }
    ),
    capability_aliases=frozenset(),
    # No pointer at all. The five operations this replaces spent twenty-three
    # pointer actions between them, twelve of those in `harvest_resource`.
    pointer_class=PointerActionClass.COORDINATE_INDEPENDENT,
    native_assisted=True,
    risk=OperationRisk(native_assisted_actions=1),
    max_primitive_actions=4,
    reference_fields=(
        "source_owner_id",
        "destination_owner_id",
        "section_name",
        "slot_x",
        "slot_y",
        "item_name",
        "unit_price",
    ),
    idempotency=IdempotencyPolicy.AT_MOST_ONCE,
    execution=OperationExecution.ATOMIC_HANDLER,
    receipt_kind="semantic_item_transfer",
    bind=bind_transfer_item,
    handler_key="resources.transfer_item",
    controller_verified=True,
    native_terminal_success_reasons=frozenset(
        {"item_transferred", "item_partly_transferred"}
    ),
    authorable_when=transfer_item_is_currently_authorable,
)


REGROUP_WITH_SQUAD_MEMBER_DEFINITION = OperationDefinition(
    kind="regroup_with_squad_member",
    wire_command="regroup_with_squad_member",
    project_wire_fields=_wire_target(),
    version="1.0",
    interaction=ordinary_order(
        recipients=RecipientScope.CURRENT_SELECTION,
        milestone=CompletionMilestone.WORLD_OUTCOME_OBSERVED,
    ),
    operation_type=RegroupWithSquadMemberAction,
    summary=(
        "Bring the currently selected mobile squad member(s) to one distinct "
        "current squadmate. Native code owns global squad lookup, container-stable "
        "identity, pathing at the active playback speed, moving-target tracking, "
        "group arrival, and preserving the active running playback speed gear."
    ),
    argument_source=(
        "actor_id must be Kenshi's current primary character inside the selection "
        "and target_id must be a distinct unselected current squad entry. The "
        "target may be down or unconscious."
    ),
    allowed_control_modes=frozenset({ControlMode.NATIVE_ASSISTED}),
    required_capabilities=frozenset(
        {
            NATIVE_SQUAD_REGROUP_CAPABILITY,
            "game.pause",
            "game.speed",
            "identity.stable_handles",
            "roster.basic",
            "roster.health",
        }
    ),
    capability_aliases=frozenset({NATIVE_SQUAD_REGROUP_CAPABILITY}),
    pointer_class=PointerActionClass.COORDINATE_INDEPENDENT,
    native_assisted=True,
    risk=OperationRisk(native_assisted_actions=1),
    max_primitive_actions=5,
    reference_fields=("actor_id", "target_id"),
    idempotency=IdempotencyPolicy.AT_MOST_ONCE,
    execution=OperationExecution.MONITORED_OPTION,
    receipt_kind="semantic_squad_regroup",
    bind=bind_regroup_with_squad_member,
    handler_key="movement.regroup_with_squad_member",
    controller_verified=True,
    # Only exact arrival proves the regroup; any other terminal reason is a
    # completion claim without arrival evidence.
    native_terminal_success_reasons=frozenset({"squad_member_reached"}),
    authorable_when=squad_regroup_is_currently_authorable,
)


MOVE_IN_DIRECTION_DEFINITION = OperationDefinition(
    kind="move_in_direction",
    wire_command="move_in_direction",
    project_wire_fields=_wire_direction,
    version="1.0",
    interaction=ordinary_order(
        recipients=RecipientScope.CURRENT_SELECTION,
        milestone=CompletionMilestone.WORLD_OUTCOME_OBSERVED,
    ),
    operation_type=MoveInDirectionAction,
    summary=(
        "Walk a bearing and distance from where the character stands, ordering "
        "a walk to a bare point rather than toward anyone. One monitored option "
        "owns the targetless native order through its exact command vector. "
        "Native completion is reported as walk_destination_reached."
        "A character who is down but conscious is crawling, not immobilised: in Kenshi only "
        "unconsciousness stops movement, and legs damaged past the knockout point make a "
        "character crawl until bandaged rather than stop. Crawling is slow, and it is still "
        "movement - waiting to heal before moving is a choice, not a requirement. "
    ),
    argument_source=(
        "bearing_degrees is clockwise from north (0 N, 90 E, 180 S, 270 W); "
        "distance_units is how far to walk. Neither is read from the "
        "observation - they are chosen."
    ),
    allowed_control_modes=frozenset({ControlMode.NATIVE_ASSISTED}),
    required_capabilities=frozenset({NATIVE_DIRECTION_CAPABILITY, "roster.health"}),
    capability_aliases=frozenset({NATIVE_DIRECTION_CAPABILITY}),
    pointer_class=PointerActionClass.COORDINATE_INDEPENDENT,
    native_assisted=True,
    risk=OperationRisk(native_assisted_actions=1),
    max_primitive_actions=4,
    reference_fields=(),
    idempotency=IdempotencyPolicy.AT_MOST_ONCE,
    execution=OperationExecution.MONITORED_OPTION,
    receipt_kind="semantic_move",
    bind=bind_move_in_direction,
    handler_key="movement.move_in_direction",
    controller_verified=True,
)

TRAVEL_TO_MAP_DESTINATION_DEFINITION = OperationDefinition(
    kind="travel_to_map_destination",
    wire_command="travel_to_map_destination",
    project_wire_fields=_wire_target("destination_id"),
    version="1.0",
    interaction=ordinary_order(
        recipients=RecipientScope.CURRENT_SELECTION,
        milestone=CompletionMilestone.WORLD_OUTCOME_OBSERVED,
    ),
    operation_type=TravelToMapDestinationAction,
    summary=(
        "Travel to one exact settlement marker the player has already "
        "discovered. Native code re-resolves the marker, selects Kenshi's "
        "direction-dependent gate waypoint, continues through a gated entrance, "
        "aligns the follow camera behind the route, and owns arrival until exact "
        "current-town evidence is usable. Preserves the current running playback "
        "speed gear (or resumes a paused world at 1x)."
    ),
    argument_source=(
        "destination_id must be copied exactly from a known_map_destinations "
        "entry whose travel_available is true. Coordinates are neither exposed "
        "nor accepted."
    ),
    allowed_control_modes=frozenset({ControlMode.NATIVE_ASSISTED}),
    required_capabilities=frozenset(
        {
            NATIVE_MAP_TRAVEL_CAPABILITY,
            NATIVE_MAP_DESTINATIONS_CAPABILITY,
            "game.pause",
            "game.speed",
            "identity.stable_handles",
            "roster.health",
        }
    ),
    capability_aliases=frozenset({NATIVE_MAP_TRAVEL_CAPABILITY}),
    pointer_class=PointerActionClass.COORDINATE_INDEPENDENT,
    native_assisted=True,
    risk=OperationRisk(native_assisted_actions=1),
    max_primitive_actions=5,
    reference_fields=("destination_id",),
    idempotency=IdempotencyPolicy.AT_MOST_ONCE,
    execution=OperationExecution.MONITORED_OPTION,
    receipt_kind="semantic_map_travel",
    bind=bind_travel_to_map_destination,
    handler_key="movement.travel_to_map_destination",
    controller_verified=True,
    authorable_when=map_travel_is_currently_authorable,
)

GO_TO_PLACE_DEFINITION = OperationDefinition(
    kind="go_to_place",
    wire_command="go_to_place",
    project_wire_fields=_wire_target("place_id"),
    version="1.0",
    interaction=ordinary_order(
        recipients=RecipientScope.CURRENT_SELECTION,
        milestone=CompletionMilestone.WORLD_OUTCOME_OBSERVED,
    ),
    operation_type=GoToPlaceAction,
    summary=(
        "Walk everybody selected into one building nearby: a shop, a bar, "
        "somebody's home, any building with an inside. Native code picks the "
        "door and finishes once all of them are in. When every door is locked "
        "it walks them up to the nearest one instead. Going in is how the "
        "people and goods inside become visible."
    ),
    argument_source=(
        "place_id must be copied exactly from a places entry that somebody "
        "selected is not already inside."
    ),
    allowed_control_modes=frozenset({ControlMode.NATIVE_ASSISTED}),
    required_capabilities=frozenset(
        {
            NATIVE_GO_TO_PLACE_CAPABILITY,
            NATIVE_PLACES_CAPABILITY,
            "game.pause",
            "identity.stable_handles",
        }
    ),
    capability_aliases=frozenset({NATIVE_GO_TO_PLACE_CAPABILITY}),
    pointer_class=PointerActionClass.COORDINATE_INDEPENDENT,
    native_assisted=True,
    risk=OperationRisk(native_assisted_actions=1),
    max_primitive_actions=5,
    reference_fields=("place_id",),
    idempotency=IdempotencyPolicy.AT_MOST_ONCE,
    execution=OperationExecution.MONITORED_OPTION,
    receipt_kind="semantic_move",
    bind=bind_go_to_place,
    handler_key="movement.go_to_place",
    controller_verified=True,
    native_terminal_success_reasons=frozenset(
        {"place_entered", "place_door_reached"}
    ),
    authorable_when=go_to_place_is_currently_authorable,
)

SURVEY_LOCAL_RESOURCES_DEFINITION = OperationDefinition(
    kind="survey_local_resources",
    wire_command="survey_local_resources",
    project_wire_fields=_wire_nothing,
    version="1.0",
    # A survey reads the world; it commands nobody, so it has no recipients.
    #
    # It was declared PRIMARY, which makes the authority demand a singleton
    # selection - and a live run rejected every survey the pair attempted with
    # "requires one exact primary selected character". Reading the resource
    # field where a character stands needs an exported primary to locate the
    # centre, which the binder proves, and needs nothing at all about how many
    # others happen to be selected. Demanding at bind time what no phase uses
    # is exactly the defect section 19.4 recorded against harvest.
    interaction=global_ui(
        milestone=CompletionMilestone.WORLD_OUTCOME_OBSERVED,
    ),
    operation_type=SurveyLocalResourcesAction,
    summary=(
        "Survey Kenshi's resource field around the primary character and return "
        "it as a grid. This is the reading the game's Prospecting window is "
        "built from, without that window's averaging: a single area-wide number "
        "reports 0 for a discrete deposit, while a grid keeps which direction "
        "the deposit lies in. Surveying is an action with a position, so the "
        "agent learns what it surveyed rather than what exists everywhere."
    ),
    argument_source=(
        "No arguments. The primary character's current position is the survey "
        "centre."
    ),
    allowed_control_modes=frozenset({ControlMode.NATIVE_ASSISTED}),
    # The survey dispatches a native command, so it must declare the control
    # capability that command needs. It previously declared none, and option
    # preparation's private capability map silently fell back to the direction
    # capability - so a survey was admitted by a capability it never used, and
    # would have kept being admitted had the plug-in stopped implementing it.
    required_capabilities=frozenset(
        {
            "roster.basic",
            "identity.stable_handles",
            NATIVE_RESOURCE_SURVEY_CAPABILITY,
        }
    ),
    capability_aliases=frozenset(),
    pointer_class=PointerActionClass.COORDINATE_INDEPENDENT,
    native_assisted=True,
    # Reading the resource field changes no durable world state, so a repeated
    # survey is safe. It is nevertheless a monitored option: Kenshi advances a
    # progress bar before rendering the result window, and the native command
    # owns that temporal lifecycle through capture, close, and re-pause.
    risk=OperationRisk(native_assisted_actions=1),
    max_primitive_actions=0,
    reference_fields=(),
    idempotency=IdempotencyPolicy.SAFE_TO_RETRY,
    execution=OperationExecution.MONITORED_OPTION,
    receipt_kind="resource_survey",
    bind=bind_survey_local_resources,
    handler_key="movement.survey_local_resources",
    controller_verified=True,
    native_terminal_success_reasons=frozenset({"resource_survey_published"}),
    authorable_when=survey_local_resources_is_currently_authorable,
)

EXIT_CURRENT_BUILDING_DEFINITION = OperationDefinition(
    kind="exit_current_building",
    wire_command="exit_current_building",
    project_wire_fields=_wire_nothing,
    version="1.0",
    interaction=ordinary_order(
        recipients=RecipientScope.CURRENT_SELECTION,
        milestone=CompletionMilestone.WORLD_OUTCOME_OBSERVED,
    ),
    operation_type=ExitCurrentBuildingAction,
    summary=(
        "Leave the selected character's current building. The planner supplies "
        "no direction or coordinates; native code resolves an unlocked door, "
        "issues one order to its outdoor point, and owns completion or bounded "
        "failure. Completion accepts either stable outdoor membership or tightly "
        "reaching that resolved outside-door destination because Kenshi can "
        "retain a stale indoor handle after visible traversal."
    ),
    argument_source=(
        "No arguments. Availability requires one exact selected character with "
        "selected.indoors=true in current telemetry."
    ),
    allowed_control_modes=frozenset({ControlMode.NATIVE_ASSISTED}),
    required_capabilities=frozenset(
        {
            NATIVE_EXIT_BUILDING_CAPABILITY,
            "game.pause",
            "identity.stable_handles",
            "roster.indoors",
        }
    ),
    capability_aliases=frozenset({NATIVE_EXIT_BUILDING_CAPABILITY}),
    pointer_class=PointerActionClass.COORDINATE_INDEPENDENT,
    native_assisted=True,
    risk=OperationRisk(native_assisted_actions=1),
    max_primitive_actions=4,
    reference_fields=(),
    idempotency=IdempotencyPolicy.AT_MOST_ONCE,
    execution=OperationExecution.MONITORED_OPTION,
    receipt_kind="semantic_move",
    bind=bind_exit_current_building,
    handler_key="movement.exit_current_building",
    controller_verified=True,
)

SHIFT_INTO_BODY_DEFINITION = OperationDefinition(
    kind="shift_into_body",
    wire_command="shift_into_body",
    project_wire_fields=_wire_target(),
    version="1.0",
    interaction=ordinary_order(
        recipients=RecipientScope.NAMED_BODY,
        milestone=CompletionMilestone.WORLD_OUTCOME_OBSERVED,
    ),
    operation_type=ShiftIntoBodyAction,
    summary=(
        "Become one exact currently observed conscious, non-hostile character. "
        "Control follows selection rather than roster membership, so entering a "
        "body means joining the player faction and becoming the selected "
        "primary; the body is placed in its own squad, so the bodies left "
        "behind stay their own unit instead of accumulating as followers. This "
        "is what makes losing every character survivable rather than terminal."
    ),
    argument_source=(
        "target_id must be an exact id from the observation's telemetry.nearby_entities, "
        "naming a conscious non-animal character who is not hostile."
    ),
    allowed_control_modes=frozenset({ControlMode.NATIVE_ASSISTED}),
    required_capabilities=frozenset(
        {
            NATIVE_SHIFT_BODY_CAPABILITY,
            "identity.stable_handles",
            "nearby.characters",
        }
    ),
    capability_aliases=frozenset(),
    pointer_class=PointerActionClass.COORDINATE_INDEPENDENT,
    native_assisted=True,
    risk=OperationRisk(native_assisted_actions=1),
    max_primitive_actions=4,
    reference_fields=("target_id",),
    # Entering a body is not repeatable against the same evidence: once it
    # succeeds the observation that authorized it describes a world the agent is
    # no longer standing in.
    idempotency=IdempotencyPolicy.AT_MOST_ONCE,
    execution=OperationExecution.ATOMIC_HANDLER,
    receipt_kind="semantic_body_shift",
    # What Kenshi says when a body has actually been entered. Declaring these is
    # what lets the handler tell a completed shift from a dispatched one: the
    # first live run switched bodies three times and recorded three failures,
    # because the terminal check had nothing to match and correctly refused to
    # call an unnamed outcome a success.
    native_terminal_success_reasons=frozenset(
        {
            "shift_body_recruited",
            "shift_body_recruited_forced",
            "shift_body_already_held",
        }
    ),
    bind=bind_shift_into_body,
    handler_key="movement.shift_into_body",
    controller_verified=True,
    authorable_when=shift_into_body_is_currently_authorable,
)

MOVE_TO_CHARACTER_DEFINITION = OperationDefinition(
    kind="move_to_character",
    wire_command="move_to_character",
    project_wire_fields=_wire_target(),
    version="1.0",
    interaction=ordinary_order(
        recipients=RecipientScope.CURRENT_SELECTION,
        milestone=CompletionMilestone.WORLD_OUTCOME_OBSERVED,
    ),
    operation_type=MoveToCharacterAction,
    summary=(
        "Walk the complete current selection to one exact currently observed "
        "nearby character without talking to them. This is how the agent goes "
        "somewhere: nearby characters are reported within four hundred units, "
        "so someone standing where you want to be is a destination. One "
        "monitored option owns the whole group walk."
        "A character who is down but conscious is crawling, not immobilised: in Kenshi only "
        "unconsciousness stops movement, and legs damaged past the knockout point make a "
        "character crawl until bandaged rather than stop. Crawling is slow, and it is still "
        "movement - waiting to heal before moving is a choice, not a requirement. "
    ),
    argument_source=(
        "target_id must be an exact id from the observation's telemetry.nearby_entities."
    ),
    allowed_control_modes=frozenset({ControlMode.NATIVE_ASSISTED}),
    required_capabilities=frozenset(
        {
            NATIVE_MOVE_CAPABILITY,
            "identity.stable_handles",
            "nearby.characters",
        }
    ),
    capability_aliases=frozenset({NATIVE_MOVE_CAPABILITY}),
    pointer_class=PointerActionClass.COORDINATE_INDEPENDENT,
    native_assisted=True,
    risk=OperationRisk(native_assisted_actions=1),
    max_primitive_actions=4,
    reference_fields=("target_id",),
    idempotency=IdempotencyPolicy.AT_MOST_ONCE,
    execution=OperationExecution.MONITORED_OPTION,
    receipt_kind="semantic_move",
    bind=bind_move_to_character,
    handler_key="movement.move_to_character",
    controller_verified=True,
)


OPERATION_DEFINITION_LIST: tuple[OperationDefinition, ...] = (
    NOOP_DEFINITION,
    STOP_DEFINITION,
    CONSULT_ADVISOR_DEFINITION,
    RECALL_MEMORY_DEFINITION,
    READ_FIELDBOOK_DEFINITION,
    OPEN_TOPIC_DEFINITION,
    PAUSE_DEFINITION,
    SET_SPEED_DEFINITION,
    WAIT_DEFINITION,
    APPROACH_DIALOGUE_TARGET_DEFINITION,
    SELECT_SQUAD_MEMBER_EXACT_DEFINITION,
    ADD_SQUAD_MEMBER_TO_SELECTION_DEFINITION,
    REMOVE_SQUAD_MEMBER_FROM_SELECTION_DEFINITION,
    SELECT_PLATOON_DEFINITION,
    ASSIGN_CHARACTER_TO_PLATOON_DEFINITION,
    SPLIT_CHARACTER_TO_NEW_PLATOON_DEFINITION,
    CLEAR_CHARACTER_JOBS_DEFINITION,
    PERFORM_CONTEXT_ACTION_DEFINITION,
    PRODUCE_RESOURCE_OUTPUT_DEFINITION,
    PERFORM_CHARACTER_ORDER_DEFINITION,
    PERFORM_OBJECT_ORDER_DEFINITION,
    RESPOND_TO_IMMEDIATE_THREAT_DEFINITION,
    OPEN_TRADE_WINDOW_DEFINITION,
    CLOSE_ACTIVE_INTERFACE_DEFINITION,
    CONFIRM_CHARACTER_EDITOR_DEFINITION,
    ACTIVATE_UI_CONTROL_DEFINITION,
    SELECT_DIALOGUE_OPTION_DEFINITION,
    TRANSFER_ITEM_DEFINITION,
    REGROUP_WITH_SQUAD_MEMBER_DEFINITION,
    MOVE_TO_CHARACTER_DEFINITION,
    SHIFT_INTO_BODY_DEFINITION,
    MOVE_IN_DIRECTION_DEFINITION,
    TRAVEL_TO_MAP_DESTINATION_DEFINITION,
    GO_TO_PLACE_DEFINITION,
    EXIT_CURRENT_BUILDING_DEFINITION,
    SURVEY_LOCAL_RESOURCES_DEFINITION,
)


def _build_definition_registry(
    definitions: tuple[OperationDefinition, ...],
) -> dict[str, OperationDefinition]:
    registry: dict[str, OperationDefinition] = {}
    for definition in definitions:
        if definition.kind in registry:
            raise RuntimeError(f"Operation {definition.kind!r} is multiply defined.")
        if not definition.handler_key:
            raise RuntimeError(f"Operation {definition.kind!r} has no handler key.")
        registry[definition.kind] = definition
    return registry


OPERATION_DEFINITIONS = _build_definition_registry(OPERATION_DEFINITION_LIST)


def definition_for(action: Action) -> OperationDefinition | None:
    """Return the sole definition for an adapted private operation, if any."""

    return OPERATION_DEFINITIONS.get(action.kind)


def operations_count_as_progress(actions: Iterable[Action]) -> bool:
    """Whether any action's sole definition classifies it as progress."""

    for action in actions:
        definition = definition_for(action)
        # An unknown operation is never safe to classify as observe-only.
        if definition is None or definition.counts_as_progress:
            return True
    return False


def risk_for_operation(action: Action) -> OperationRisk | None:
    """Return one definition-owned risk declaration for plan accounting."""

    definition = definition_for(action)
    return definition.risk_for(action) if definition is not None else None
