"""Current-state binders and authorability predicates for runtime operations.

Every operation definition in ``operation_definitions`` delegates its current-state
binding and observation-specific authorability check to the functions defined here.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, TypeAlias, TypeVar

from .core.observation import Observation
from .core.operation import (
    Action,
    ActivateUIControlAction,
    ApproachDialogueTargetAction,
    CloseActiveInterfaceAction,
    ConfirmCharacterEditorAction,
    ConsultAdvisorAction,
    ExitCurrentBuildingAction,
    MoveInDirectionAction,
    MoveToCharacterAction,
    NoopAction,
    OpenTradeWindowAction,
    PauseAction,
    PerformCharacterOrderAction,
    PerformContextAction,
    ProduceResourceOutputAction,
    ReadFieldbookAction,
    RecallMemoryAction,
    RegroupWithSquadMemberAction,
    RespondToImmediateThreatAction,
    SelectDialogueOptionAction,
    SelectSquadMemberExactAction,
    SetSpeedAction,
    ShiftIntoBodyAction,
    StopAction,
    SurveyLocalResourcesAction,
    ThreatResponseStrategy,
    TransferItemAction,
    TravelToMapDestinationAction,
    WaitAction,
)
from .core.telemetry import (
    TRADE_WINDOW_AUTHORING_DISTANCE,
    ContextActionKind,
    Disposition,
    NearbyEntity,
    WorldTarget,
    dialogue_targets,
    inventory_owner_distance_from_primary,
    inventory_owner_is_within_trade_authoring_distance,
    map_destination_already_reached,
    map_destination_travel_available,
)
from .core.world import WorldStateRevision
from .threat_response import threat_response_authority_error

NATIVE_RESOURCE_OPERATOR_STATE_CAPABILITY = "world.resource_operators"
SQUAD_REGROUP_ARRIVAL_DISTANCE = 12.0


@dataclass(frozen=True, slots=True, kw_only=True)
class BindingFailure:
    """A fail-closed attempt to bind one operation to current state."""

    reason: str
    bound: Literal[False] = field(default=False, init=False)


@dataclass(frozen=True, slots=True, kw_only=True)
class EmptyBinding:
    """A current revision is sufficient; the operation owns no domain reference."""

    reason: str
    source_revision: WorldStateRevision
    bound: Literal[True] = field(default=True, init=False)


@dataclass(frozen=True, slots=True, kw_only=True)
class BoundActor:
    reason: str
    target_id: str
    source_revision: WorldStateRevision
    bound: Literal[True] = field(default=True, init=False)


@dataclass(frozen=True, slots=True, kw_only=True)
class BoundNamedTarget(BoundActor):
    resolved_label: str


@dataclass(frozen=True, slots=True, kw_only=True)
class BoundNamedOperation:
    reason: str
    resolved_label: str
    source_revision: WorldStateRevision
    bound: Literal[True] = field(default=True, init=False)

OperationBinding: TypeAlias = (
    BindingFailure
    | EmptyBinding
    | BoundActor
    | BoundNamedTarget
    | BoundNamedOperation
)


def _unbound(reason: str) -> BindingFailure:
    return BindingFailure(reason=reason)


BindingT = TypeVar("BindingT")


def require_bound(
    binding: OperationBinding,
    binding_type: type[BindingT],
    *,
    context: str = "No input was sent",
) -> BindingT:
    """Narrow one definition result or fail before mechanics receive it."""

    if isinstance(binding, BindingFailure):
        raise RuntimeError(f"{context}: {binding.reason}")
    if not isinstance(binding, binding_type):
        raise RuntimeError(f"{context}: the operation definition returned the wrong binding type.")
    return binding



def _world_interface_error(observation: Observation) -> str | None:
    telemetry = observation.telemetry
    if telemetry is None:
        return "No telemetry is available to confirm the world interface."
    if (
        telemetry.ui.active_screen != "world"
        or telemetry.ui.modal_open is not False
        or telemetry.ui.dialogue_open is not False
    ):
        return (
            "The unobstructed world interface is not confirmed current; close "
            "the active modal or dialogue before issuing a world action."
        )
    return None


def active_interface_is_open(observation: Observation) -> bool:
    telemetry = observation.telemetry
    if telemetry is None or observation.telemetry_stale:
        return False
    ui = telemetry.ui
    return bool(
        ui.dialogue_open is True
        or ui.character_editor_open is True
        or ui.modal_open is True
        or (ui.open_inventory_windows or 0) > 0
        or ui.stats_window_open is True
        or ui.prospecting_window_open is True
        or ui.management_screen_open is True
        or (ui.active_screen is not None and ui.active_screen != "world")
    )


def character_editor_is_currently_authorable(observation: Observation) -> bool:
    telemetry = observation.telemetry
    return bool(
        telemetry is not None
        and not observation.telemetry_stale
        and telemetry.game.loaded is True
        and telemetry.ui.character_editor_open is True
        and telemetry.ui.active_screen == "character_editor"
    )


def bind_confirm_character_editor(
    action: Action,
    observation: Observation,
) -> BoundNamedOperation | BindingFailure:
    if not isinstance(action, ConfirmCharacterEditorAction):
        return _unbound("Action is not a confirm_character_editor action.")
    if not character_editor_is_currently_authorable(observation):
        return _unbound("No exact current character editor is open.")
    return BoundNamedOperation(
        reason=(
            "Bound to Kenshi's current mandatory character editor; native "
            "dispatch must activate its exact CONFIRM control and later prove "
            "that editor mode ended."
        ),
        resolved_label="CONFIRM",
        source_revision=observation.world_revision,
    )


def ui_control_is_currently_authorable(observation: Observation) -> bool:
    telemetry = observation.telemetry
    if telemetry is None or observation.telemetry_stale:
        return False
    if telemetry.game.loaded is not True:
        return False
    if telemetry.ui.character_editor_open is True:
        return False
    controls = telemetry.ui.visible_controls or []
    return any(
        control.role == "button"
        and control.enabled
        and bool(control.window)
        and bool(control.widget_name)
        for control in controls
    )


def bind_activate_ui_control(
    action: Action,
    observation: Observation,
) -> BoundNamedTarget | BindingFailure:
    if not isinstance(action, ActivateUIControlAction):
        return _unbound("Action is not an activate_ui_control action.")
    telemetry = observation.telemetry
    if telemetry is None:
        return _unbound("No telemetry is available to bind the UI control.")
    if observation.telemetry_stale:
        return _unbound("Telemetry is stale, so the UI control cannot be bound.")
    if telemetry.game.loaded is not True:
        return _unbound("No loaded world has an open window control to activate.")
    if telemetry.ui.character_editor_open is True:
        return _unbound(
            "Character editor controls are owned by confirm_character_editor."
        )
    controls = telemetry.ui.visible_controls or []
    matches = [
        control
        for control in controls
        if control.widget_name == action.widget_name
        and control.role == "button"
        and bool(control.window)
    ]
    if not matches:
        return _unbound(
            f"UI button control {action.widget_name!r} is not currently visible in an open window."
        )
    if len(matches) > 1:
        return _unbound(
            f"UI button control {action.widget_name!r} is ambiguous in visible_controls."
        )
    control = matches[0]
    if not control.enabled:
        return _unbound(
            f"UI button control {action.widget_name!r} is currently disabled."
        )
    if action.window_name and control.window != action.window_name:
        return _unbound(
            f"UI button control {action.widget_name!r} belongs to window "
            f"{control.window!r}, not {action.window_name!r}."
        )
    display_label = (
        control.layout_widget_name
        if control.label == control.widget_name and control.layout_widget_name
        else control.label
    )
    if action.control_label and display_label != action.control_label:
        return _unbound(
            f"UI button control {action.widget_name!r} has label "
            f"{display_label!r}, not {action.control_label!r}."
        )
    return BoundNamedTarget(
        reason=(
            f"Bound to visible enabled button control {display_label!r} in open "
            f"window {control.window!r}."
        ),
        target_id=control.widget_name,
        resolved_label=display_label,
        source_revision=observation.world_revision,
    )


def bind_close_active_interface(
    action: Action,
    observation: Observation,
) -> BoundNamedOperation | BindingFailure:
    if not isinstance(action, CloseActiveInterfaceAction):
        return _unbound("Action is not a close_active_interface action.")
    telemetry = observation.telemetry
    if telemetry is None:
        return _unbound("No telemetry is available to bind interface cleanup.")
    if observation.telemetry_stale:
        return _unbound("Telemetry is stale, so interface cleanup cannot be bound.")
    if telemetry.game.loaded is not True:
        return _unbound("No loaded world has an interface to close.")
    if not active_interface_is_open(observation):
        return _unbound("The world interface is already unobstructed.")
    return BoundNamedOperation(
        reason=(
            "Bound to the current blocking interface state; native cleanup must "
            "return dialogue, modal, inventory, and management signals to world."
        ),
        resolved_label=telemetry.ui.active_screen or "blocking_interface",
        source_revision=observation.world_revision,
    )


def dialogue_option_is_currently_authorable(observation: Observation) -> bool:
    telemetry = observation.telemetry
    if telemetry is None or observation.telemetry_stale:
        return False
    ui = telemetry.ui
    return bool(
        ui.dialogue_open is True
        and ui.dialogue_target_id
        and ui.dialogue_options is not None
        and ui.dialogue_options
    )


def bind_select_dialogue_option(
    action: Action,
    observation: Observation,
) -> BoundNamedTarget | BindingFailure:
    if not isinstance(action, SelectDialogueOptionAction):
        return _unbound("Action is not a select_dialogue_option action.")
    telemetry = observation.telemetry
    if telemetry is None:
        return _unbound("No telemetry is available to bind the dialogue reply.")
    if observation.telemetry_stale:
        return _unbound("Telemetry is stale, so the dialogue reply cannot be bound.")
    ui = telemetry.ui
    if ui.dialogue_open is not True or ui.active_screen != "dialogue":
        return _unbound("No current dialogue interface is open.")
    if ui.dialogue_target_id != action.dialogue_target_id:
        return _unbound("The current dialogue target does not match the offered reply.")
    if ui.dialogue_options is None:
        return _unbound("Current dialogue options are unavailable rather than empty.")
    if action.option_index >= len(ui.dialogue_options):
        return _unbound("The offered dialogue reply index is no longer present.")
    current_text = ui.dialogue_options[action.option_index]
    if current_text != action.option_text:
        return _unbound(
            "The dialogue reply list changed; the exact offered caption no longer "
            "occupies its observed index."
        )
    return BoundNamedTarget(
        reason=(
            f"Bound exact dialogue reply {action.option_index} for target "
            f"{action.dialogue_target_id}: {action.option_text!r}."
        ),
        target_id=action.dialogue_target_id,
        resolved_label=action.option_text,
        source_revision=observation.world_revision,
    )


def bind_approach_dialogue_target(
    action: Action,
    observation: Observation,
) -> BoundActor | BindingFailure:
    """Bind an approach to one exact current dialogue target.

    Deliberately target-generic: the only question asked is whether the exact
    stable id is, right now, one of the people telemetry already says the agent
    could talk to. Vendor status is not consulted, so a shopkeeper and a
    wandering civilian bind identically.
    """

    if not isinstance(action, ApproachDialogueTargetAction):
        return _unbound("Action is not an approach_dialogue_target action.")
    telemetry = observation.telemetry
    if telemetry is None:
        return _unbound("No telemetry is available to bind the approach target.")
    if observation.telemetry_stale:
        return _unbound("Telemetry is stale, so the target cannot be bound.")
    ui = telemetry.ui
    if ui.dialogue_open:
        if ui.dialogue_target_id == action.target_id:
            return _unbound(
                "Dialogue with the requested target is already open; the approach "
                "is already satisfied and must not be dispatched again."
            )
        return _unbound(
            "A dialogue with a different target is open and blocks a new approach; "
            "finish or close that dialogue first."
        )
    if ui.modal_open:
        return _unbound("A modal interface is open and blocks a new approach; close it first.")
    matches = [
        target
        for target in dialogue_targets(telemetry.nearby_entities)
        if target.id == action.target_id
    ]
    if not matches:
        return _unbound(f"Target {action.target_id!r} is not a current valid dialogue target.")
    if len(matches) > 1:
        return _unbound(
            f"Target {action.target_id!r} matches {len(matches)} current entities; "
            "an ambiguous reference fails closed."
        )
    target = matches[0]
    return BoundActor(
        reason=(
            f"Bound to current dialogue target {target.name!r} ({target.id}) at "
            f"distance {target.distance if target.distance is not None else 'unknown'}."
        ),
        target_id=target.id,
        source_revision=observation.world_revision,
    )


def bind_move_to_character(
    action: Action,
    observation: Observation,
) -> BoundActor | BindingFailure:
    """Bind a walk to one exact currently observed nearby character.

    Deliberately looser than the approach binding in one respect and no other:
    the destination need not be talkable, because going somewhere is not the
    same as talking to someone, and requiring talkability is what confined the
    agent to whichever room it started in. Everything else holds - the id must
    match exactly one current entity, and an ambiguous or absent one fails
    closed.
    """

    if not isinstance(action, MoveToCharacterAction):
        return _unbound("Action is not a move_to_character action.")
    telemetry = observation.telemetry
    if telemetry is None:
        return _unbound("No telemetry is available to bind the destination.")
    if observation.telemetry_stale:
        return _unbound("Telemetry is stale, so the destination cannot be bound.")
    if failure := _world_interface_error(observation):
        return _unbound(failure)
    matches = [entity for entity in telemetry.nearby_entities if entity.id == action.target_id]
    if not matches:
        return _unbound(
            f"Destination {action.target_id!r} is not a currently observed nearby character."
        )
    if len(matches) > 1:
        return _unbound(
            f"Destination {action.target_id!r} matches {len(matches)} current "
            "entities; an ambiguous reference fails closed."
        )
    target = matches[0]
    return BoundActor(
        reason=(
            f"Bound to current nearby character {target.name!r} ({target.id}) at "
            f"distance {target.distance if target.distance is not None else 'unknown'}."
        ),
        target_id=target.id,
        source_revision=observation.world_revision,
    )


def shift_into_body_is_currently_authorable(observation: Observation) -> bool:
    """Whether any body is currently observable to shift into."""

    telemetry = observation.telemetry
    if telemetry is None or observation.telemetry_stale:
        return False
    if telemetry.ui.active_screen != "world":
        return False
    return any(_body_is_shiftable(entity) for entity in telemetry.nearby_entities)


def _body_is_shiftable(entity: NearbyEntity) -> bool:
    """Whether one observed character could be entered right now.

    Refuses hostiles deliberately. A hostile body is the case most likely to
    have consequences nobody has measured - the faction it is being taken from
    is already fighting - and the plug-in refuses it too, so offering it would
    only manufacture a rejected plan.
    """

    return bool(
        entity.kind == "character"
        and entity.is_animal is False
        and entity.conscious is True
        and entity.disposition is not Disposition.HOSTILE
        and entity.id
    )


def bind_shift_into_body(
    action: Action,
    observation: Observation,
) -> BoundNamedTarget | BindingFailure:
    """Bind the shift to one exact currently observed body.

    The same exactness every other target binding holds to: the id must match
    one current entity, and an absent or ambiguous one fails closed. Becoming
    the wrong person is not a recoverable mistake - there is no undo that
    restores a faction you were pulled out of.
    """

    if not isinstance(action, ShiftIntoBodyAction):
        return _unbound("Action is not a shift_into_body action.")
    telemetry = observation.telemetry
    if telemetry is None:
        return _unbound("No telemetry is available to bind the body.")
    if observation.telemetry_stale:
        return _unbound("Telemetry is stale, so the body cannot be bound.")
    if failure := _world_interface_error(observation):
        return _unbound(failure)
    matches = [entity for entity in telemetry.nearby_entities if entity.id == action.target_id]
    if not matches:
        return _unbound(
            f"Body {action.target_id!r} is not a currently observed nearby character."
        )
    if len(matches) > 1:
        return _unbound(
            f"Body {action.target_id!r} matches {len(matches)} current entities; "
            "an ambiguous reference fails closed."
        )
    target = matches[0]
    if not _body_is_shiftable(target):
        return _unbound(
            f"Body {target.name!r} ({target.id}) is not currently enterable: it must be "
            "a conscious, non-animal, non-hostile character."
        )
    return BoundNamedTarget(
        reason=(
            f"Bound a body shift to current {target.faction or 'unaffiliated'} character "
            f"{target.name!r} ({target.id}) at distance "
            f"{target.distance if target.distance is not None else 'unknown'}."
        ),
        target_id=target.id,
        resolved_label=target.name,
        source_revision=observation.world_revision,
    )


def bind_perform_character_order(
    action: Action,
    observation: Observation,
) -> BoundNamedTarget | BindingFailure:
    """Bind one order to one exact person Kenshi currently offers it on.

    Eligibility is not re-derived here. Kenshi already answered it per target -
    chiefly by building the context menu it would build for a right-click, with
    its renderer muted - and the answer travelled in `advertised_tasks`; this
    binding only proves the named order is among them.

    An unprobed entity fails closed. Probing is budgeted, so an empty list from
    an unprobed target is silence rather than a denial, and reading silence as
    permission is exactly how a refused order becomes an unexplained failure
    mid-run.
    """

    if not isinstance(action, PerformCharacterOrderAction):
        return _unbound("Action is not a perform_character_order action.")
    telemetry = observation.telemetry
    if telemetry is None:
        return _unbound("No telemetry is available to bind the order.")
    if observation.telemetry_stale:
        return _unbound("Telemetry is stale, so the order cannot be bound.")
    if failure := _world_interface_error(observation):
        return _unbound(failure)
    matches = [entity for entity in telemetry.nearby_entities if entity.id == action.target_id]
    if not matches:
        return _unbound(
            f"Person {action.target_id!r} is not a currently observed nearby character."
        )
    if len(matches) > 1:
        return _unbound(
            f"Person {action.target_id!r} matches {len(matches)} current entities; "
            "an ambiguous reference fails closed."
        )
    target = matches[0]
    if not target.advertised_tasks_probed:
        return _unbound(
            f"{target.name!r} ({target.id}) was not probed this observation, so what it "
            "affords is unknown rather than empty."
        )
    offered = target.orderable_task_names()
    if action.order not in offered:
        return _unbound(
            f"Kenshi does not currently offer {action.order!r} on {target.name!r} "
            f"({target.id}). Offered: {', '.join(offered) if offered else 'nothing'}."
        )
    # The authority travels into the reason. A receipt therefore proves the
    # game's own context menu offered the order rather than merely saying
    # "Kenshi advertised it" without naming the reader.
    sources = ", ".join(sorted(target.order_evidence(action.order)))
    return BoundNamedTarget(
        reason=(
            f"Bound the order {action.order!r} to current "
            f"{target.faction or 'unaffiliated'} character {target.name!r} ({target.id}) "
            f"at distance {target.distance if target.distance is not None else 'unknown'}, "
            f"which Kenshi currently advertises it on (evidence: {sources})."
        ),
        target_id=target.id,
        resolved_label=f"{action.order} on {target.name}",
        source_revision=observation.world_revision,
    )


def perform_character_order_is_currently_authorable(observation: Observation) -> bool:
    """Whether any nearby person currently affords any order at all.

    Asked of the world rather than of a role: if Kenshi advertises nothing on
    anyone nearby, there is no order to offer, and that is the whole condition.
    """

    telemetry = observation.telemetry
    if telemetry is None or observation.telemetry_stale:
        return False
    return any(
        entity.advertised_tasks_probed and entity.advertised_tasks
        for entity in telemetry.nearby_entities
    )


def bind_survey_local_resources(
    action: Action,
    observation: Observation,
) -> BoundActor | BindingFailure:
    """Bind the survey to the exact character whose position it will read."""

    if not isinstance(action, SurveyLocalResourcesAction):
        return _unbound("Action is not a local resource survey.")
    telemetry = observation.telemetry
    if telemetry is None or observation.telemetry_stale:
        return _unbound("A survey requires fresh telemetry.")
    actor_id = telemetry.primary_character_id
    if not actor_id:
        return _unbound("A survey requires an exported primary character.")
    actor = next(
        (member for member in telemetry.roster if member.id == actor_id),
        None,
    )
    if actor is None:
        return _unbound(f"Primary character {actor_id!r} is absent from the roster.")
    return BoundActor(
        reason=(
            f"Bound a resource survey to {actor.name!r} ({actor_id}) at its "
            "current position."
        ),
        target_id=actor_id,
        source_revision=observation.world_revision,
    )


def survey_local_resources_is_currently_authorable(observation: Observation) -> bool:
    telemetry = observation.telemetry
    if telemetry is None or observation.telemetry_stale:
        return False
    primary = telemetry.primary_character_id
    return bool(
        telemetry.game.loaded is True
        and primary
        and primary in telemetry.selected_character_ids
    )


def bind_perform_context_action(
    action: Action,
    observation: Observation,
) -> BoundNamedTarget | BindingFailure:
    """Bind one exact object/action pair from current world-target telemetry."""

    if not isinstance(action, PerformContextAction):
        return _unbound("Action is not a perform_context_action action.")
    telemetry = observation.telemetry
    if telemetry is None:
        return _unbound("No telemetry is available to bind the context target.")
    if observation.telemetry_stale:
        return _unbound("Telemetry is stale, so the context target cannot be bound.")
    if (
        telemetry.ui.active_screen != "world"
        or telemetry.ui.dialogue_open is not False
        or telemetry.ui.modal_open is not False
    ):
        return _unbound(
            "The modal and dialogue state is not confirmed clear, so a new world "
            "context action cannot bind; finish or close the interface first."
        )
    matches = [target for target in telemetry.world_targets if target.id == action.target_id]
    if not matches:
        return _unbound(f"Target {action.target_id!r} is not a current actionable world target.")
    if len(matches) > 1:
        return _unbound(
            f"Target {action.target_id!r} matches {len(matches)} world targets; "
            "an ambiguous reference fails closed."
        )
    target = matches[0]
    if action.context_action not in target.context_actions:
        return _unbound(
            f"Target {target.name!r} does not currently advertise context action "
            f"{action.context_action.value!r}."
        )
    return BoundNamedTarget(
        reason=(
            f"Bound {action.context_action.value!r} to current {target.kind} "
            f"{target.name!r} ({target.id}) at distance {target.distance}."
        ),
        target_id=target.id,
        resolved_label=action.context_action.value,
        source_revision=observation.world_revision,
    )


def context_action_is_currently_authorable(observation: Observation) -> bool:
    """Whether at least one exact observed context-action pair can be authored."""

    telemetry = observation.telemetry
    return bool(
        telemetry is not None
        and not observation.telemetry_stale
        and telemetry.ui.active_screen == "world"
        and telemetry.ui.modal_open is False
        and telemetry.ui.dialogue_open is False
        and any(target.context_actions for target in telemetry.world_targets)
    )


def bind_select_squad_member_exact(
    action: Action,
    observation: Observation,
) -> BoundNamedTarget | BindingFailure:
    """Bind one native selection request to an exact stable squad identity."""

    if not isinstance(action, SelectSquadMemberExactAction):
        return _unbound("Action is not a select_squad_member_exact action.")
    telemetry = observation.telemetry
    if telemetry is None:
        return _unbound("No telemetry is available to bind the squad member.")
    if observation.telemetry_stale:
        return _unbound("Telemetry is stale, so the squad member cannot be bound.")
    if (
        telemetry.ui.active_screen != "world"
        or telemetry.ui.dialogue_open is not False
        or telemetry.ui.modal_open is not False
    ):
        return _unbound(
            "The modal and dialogue state is not confirmed clear, so a squad "
            "member selection cannot bind; finish or close the interface first."
        )
    selected_ids = telemetry.selected_character_ids
    if not selected_ids or telemetry.primary_character_id not in selected_ids:
        return _unbound(
            "Native squad selection requires one or more exact current squad "
            "selections as its causal basis."
        )
    matches = [character for character in telemetry.roster if character.id == action.target_id]
    if len(matches) != 1:
        return _unbound(
            f"Target {action.target_id!r} identifies {len(matches)} current squad "
            "members; exact native selection fails closed."
        )
    target = matches[0]
    return BoundNamedTarget(
        reason=(
            f"Bound exact native squad selection to {target.name!r} ({target.id}); "
            f"all {len(selected_ids)} current selected identities are carried "
            "as the causal basis."
        ),
        target_id=target.id,
        resolved_label=target.name,
        source_revision=observation.world_revision,
    )


def exact_squad_member_selection_is_currently_authorable(
    observation: Observation,
) -> bool:
    telemetry = observation.telemetry
    return bool(
        telemetry is not None
        and not observation.telemetry_stale
        and bool(telemetry.selected_character_ids)
        and telemetry.primary_character_id in telemetry.selected_character_ids
        and any(
            bind_select_squad_member_exact(
                SelectSquadMemberExactAction(target_id=character.id),
                observation,
            ).bound
            for character in telemetry.roster
        )
    )


def _bind_exact_natural_resource(
    target_id: str,
    observation: Observation,
) -> tuple[WorldTarget | None, BindingFailure | None]:
    telemetry = observation.telemetry
    if telemetry is None:
        return None, _unbound("No telemetry is available to bind the resource.")
    if observation.telemetry_stale:
        return None, _unbound("Telemetry is stale, so the resource cannot be bound.")
    if NATIVE_RESOURCE_OPERATOR_STATE_CAPABILITY not in telemetry.capabilities:
        return None, _unbound(
            "Exact resource capacity and accepted operators are not available."
        )
    matches = [target for target in telemetry.world_targets if target.id == target_id]
    if not matches:
        return None, _unbound(f"Target {target_id!r} is not a current natural-resource target.")
    if len(matches) > 1:
        return None, _unbound(
            f"Target {target_id!r} matches {len(matches)} world targets; an "
            "ambiguous reference fails closed."
        )
    target = matches[0]
    if (
        target.kind != "natural_resource"
        or ContextActionKind.OPERATE not in target.context_actions
        or target.default_task != "operate_machinery"
    ):
        return None, _unbound(
            f"Target {target.name!r} does not currently advertise the reviewed "
            "natural-resource operation."
        )
    if (
        target.operator_capacity is None
        or target.operator_capacity < 1
        or not target.current_operators_complete
    ):
        return None, _unbound(
            f"Target {target.name!r} does not expose complete engine operator "
            "capacity and identity state."
        )
    return target, None


def bind_produce_resource_output(
    action: Action,
    observation: Observation,
) -> BoundNamedTarget | BindingFailure:
    """Bind retained production to one exact reviewed natural resource."""

    if not isinstance(action, ProduceResourceOutputAction):
        return _unbound("Action is not a produce_resource_output action.")
    telemetry = observation.telemetry
    target, failure = _bind_exact_natural_resource(action.target_id, observation)
    if failure is not None:
        return failure
    assert telemetry is not None and target is not None
    if not target.output_inventory_complete:
        return _unbound(
            f"Target {target.name!r} does not expose a complete output inventory."
        )
    if (
        telemetry.ui.active_screen != "world"
        or telemetry.ui.modal_open is not False
        or telemetry.ui.dialogue_open is not False
    ):
        return _unbound(
            "The world interface is not confirmed clear, so resource production cannot bind."
        )
    return BoundNamedTarget(
        reason=(
            f"Bound retained production to {target.name!r} ({target.id}) with "
            f"engine capacity {target.operator_capacity} and accepted operators "
            f"{target.current_operator_ids!r}; selected recipients and queued work "
            "are not operator acceptance, and output inventory is terminal proof."
        ),
        target_id=target.id,
        resolved_label="produce_output",
        source_revision=observation.world_revision,
    )


def resource_production_is_currently_authorable(observation: Observation) -> bool:
    telemetry = observation.telemetry
    return bool(
        telemetry is not None
        and not observation.telemetry_stale
        and telemetry.ui.active_screen == "world"
        and telemetry.ui.modal_open is False
        and telemetry.ui.dialogue_open is False
        and NATIVE_RESOURCE_OPERATOR_STATE_CAPABILITY in telemetry.capabilities
        and any(
            target.kind == "natural_resource"
            and ContextActionKind.OPERATE in target.context_actions
            and target.default_task == "operate_machinery"
            and target.operator_capacity is not None
            and target.operator_capacity > 0
            and target.current_operators_complete
            and target.output_inventory_complete
            for target in telemetry.world_targets
        )
    )


def _observed_inventory_owner(
    target_id: str,
    observation: Observation,
) -> tuple[str, str] | None:
    """One observed thing that could own an inventory, as (label, kind).

    Deliberately unfenced by kind. Kenshi keys its open windows by handle and
    opens them with `showInventory(hand, ...)`; neither has ever cared whether
    the handle names a body, a crate, a shopkeeper or a squadmate. The narrow
    lookup this replaces asked `world_targets` for a `natural_resource`, which
    is why looting could not be reached through it at all.
    """

    telemetry = observation.telemetry
    if telemetry is None:
        return None
    for member in telemetry.roster:
        if member.id == target_id:
            return member.name, "squad_character"
    for entity in telemetry.nearby_entities:
        if entity.id == target_id:
            return entity.name, entity.kind
    for target in telemetry.world_targets:
        if target.id == target_id:
            return target.name, target.kind
    for discovered in telemetry.discovered_objects:
        if discovered.id == target_id:
            return discovered.name, discovered.category
    return None


def bind_open_trade_window(
    action: Action,
    observation: Observation,
) -> BoundNamedTarget | BindingFailure:
    """Bind two observed parties whose inventories should be paired.

    Both must be observed and the second owner must be locally interactable
    from the current primary. The native dispatcher rechecks this conservative
    position fence before opening anything; Kenshi's private exact trade-range
    predicate remains the terminal after the windows exist.
    """

    if not isinstance(action, OpenTradeWindowAction):
        return _unbound("Action is not an open_trade_window action.")
    telemetry = observation.telemetry
    if telemetry is None:
        return _unbound("No telemetry is available to bind the trade window.")
    if observation.telemetry_stale:
        return _unbound("Telemetry is stale, so the trade window cannot be bound.")
    if action.first_owner_id != telemetry.primary_character_id:
        return _unbound(
            "The first trade-window owner must be the exact current primary character."
        )
    if action.second_owner_id == action.first_owner_id:
        return _unbound("A trade window requires two distinct inventory owners.")
    first = _observed_inventory_owner(action.first_owner_id, observation)
    second = _observed_inventory_owner(action.second_owner_id, observation)
    if first is None:
        return _unbound(
            f"{action.first_owner_id!r} is not currently observed, so its "
            "inventory cannot be paired."
        )
    if second is None:
        return _unbound(
            f"{action.second_owner_id!r} is not currently observed, so its "
            "inventory cannot be paired."
        )
    if telemetry.ui.dialogue_open is not False:
        return _unbound("A dialogue is open; close it before pairing inventories.")
    distance = inventory_owner_distance_from_primary(
        telemetry,
        action.second_owner_id,
    )
    if distance is None:
        return _unbound(
            f"{second[0]!r} has no exact current distance, so mere observation "
            "cannot authorize an interaction window."
        )
    if distance > TRADE_WINDOW_AUTHORING_DISTANCE:
        return _unbound(
            f"{second[0]!r} is {distance:.1f} units away, outside the conservative "
            f"{TRADE_WINDOW_AUTHORING_DISTANCE:g}-unit trade-window authoring fence."
        )
    return BoundNamedTarget(
        reason=(
            f"Bound a {action.window_type} window pairing {first[0]!r} with "
            f"{second[0]!r} at {distance:.1f} units. Native dispatch rechecks "
            "that local fence before drawing anything, then Kenshi's exact "
            "trade-range predicate owns the terminal."
        ),
        target_id=action.first_owner_id,
        resolved_label=f"{first[0]} and {second[0]}",
        source_revision=observation.world_revision,
    )


def trade_window_is_currently_authorable(observation: Observation) -> bool:
    """Whether the primary has any currently local observed inventory owner."""

    telemetry = observation.telemetry
    if telemetry is None or observation.telemetry_stale:
        return False
    if telemetry.ui.dialogue_open is not False:
        return False
    primary = telemetry.primary_character_id
    if primary is None:
        return False
    owner_ids = (
        [member.id for member in telemetry.roster if member.id != primary]
        + [entity.id for entity in telemetry.nearby_entities]
        + [target.id for target in telemetry.world_targets]
        + [found.id for found in telemetry.discovered_objects]
    )
    return any(
        inventory_owner_is_within_trade_authoring_distance(telemetry, owner_id)
        for owner_id in owner_ids
    )


def bind_transfer_item(
    action: Action,
    observation: Observation,
) -> BoundNamedTarget | BindingFailure:
    """Bind one item in one open inventory slot to one open destination.

    Both inventories must currently be open and both must be reported, because
    the slot is only meaningful inside the inventory that reported it. What is
    deliberately *not* decided here is whether the transfer is allowed: Kenshi
    answers that, and answers it in detail - no room, cannot afford, that is
    mine, a thief was spotted, the container is not empty. Re-deriving a coarser
    version of that judgment in Python is how a fenced operation ends up
    refusing things the game would have permitted.
    """

    if not isinstance(action, TransferItemAction):
        return _unbound("Action is not a transfer_item action.")
    telemetry = observation.telemetry
    if telemetry is None:
        return _unbound("No telemetry is available to bind the transfer.")
    if observation.telemetry_stale:
        return _unbound("Telemetry is stale, so the transfer cannot be bound.")
    if not telemetry.ui.open_inventories_complete:
        return _unbound(
            "The open-inventory export is incomplete, so the source and "
            "destination cannot both be proved open."
        )
    held = {inventory.owner_id: inventory for inventory in telemetry.ui.open_inventories}
    source = held.get(action.source_owner_id)
    destination = held.get(action.destination_owner_id)
    if source is None:
        return _unbound(
            f"The inventory of {action.source_owner_id!r} is not currently open; "
            "open it before transferring out of it."
        )
    if destination is None:
        return _unbound(
            f"The inventory of {action.destination_owner_id!r} is not currently "
            "open; open it before transferring into it."
        )
    sections = {section.name: section for section in source.sections}
    section = sections.get(action.section_name)
    if section is None:
        return _unbound(
            f"{source.owner_name!r} has no section {action.section_name!r}. "
            f"Sections: {', '.join(sorted(sections)) or 'none reported'}."
        )
    slot = next(
        (
            item
            for item in section.items
            if item.x == action.slot_x and item.y == action.slot_y
        ),
        None,
    )
    if slot is None:
        return _unbound(
            f"No item sits at ({action.slot_x}, {action.slot_y}) in "
            f"{action.section_name!r} of {source.owner_name!r}."
        )
    if slot.item_name != action.item_name:
        # Position alone is not identity. An inventory that shifted between the
        # offer and the dispatch would otherwise transfer whatever moved into
        # that slot.
        return _unbound(
            f"({action.slot_x}, {action.slot_y}) in {action.section_name!r} now "
            f"holds {slot.item_name!r}, not {action.item_name!r}."
        )
    return BoundNamedTarget(
        reason=(
            f"Bound {slot.item_name!r} at ({action.slot_x}, {action.slot_y}) in "
            f"{action.section_name!r} of {source.owner_name!r} for transfer to "
            f"{destination.owner_name!r}. Whether Kenshi permits it is Kenshi's "
            "answer at dispatch."
        ),
        target_id=action.source_owner_id,
        resolved_label=f"{slot.item_name} to {destination.owner_name}",
        source_revision=observation.world_revision,
    )


def transfer_item_is_currently_authorable(observation: Observation) -> bool:
    """Whether two inventories are open with something in one of them."""

    telemetry = observation.telemetry
    if telemetry is None or observation.telemetry_stale:
        return False
    inventories = telemetry.ui.open_inventories
    if len(inventories) < 2:
        return False
    return any(section.items for inventory in inventories for section in inventory.sections)


def bind_move_in_direction(
    action: Action,
    observation: Observation,
) -> BoundNamedOperation | BindingFailure:
    """Bind a directional walk to the character actually doing the walking.

    There is no external reference to resolve - the intended destination is
    derived from where the character already is - so this binder proves only
    that the game is running and somebody is selected to receive the order.
    The monitored option then owns the walk through the exact keyed native
    acknowledgement rather than inventing an external target.
    """

    if not isinstance(action, MoveInDirectionAction):
        return _unbound("Action is not a move_in_direction action.")
    telemetry = observation.telemetry
    if telemetry is None:
        return _unbound("No telemetry is available to bind the walk.")
    if observation.telemetry_stale:
        return _unbound("Telemetry is stale, so the walk cannot be bound.")
    if telemetry.game.loaded is not True:
        return _unbound("The game is not loaded, so no order can be given.")
    if failure := _world_interface_error(observation):
        return _unbound(failure)
    selected = telemetry.selected_characters()
    if len(selected) != 1:
        return _unbound(
            f"{len(selected)} characters are selected; exactly one must be, so the "
            "order has an unambiguous walker."
        )
    walker = selected[0]
    return BoundNamedOperation(
        reason=(
            f"Bound to selected character {walker.name!r} walking "
            f"{action.distance_units:.0f} units on bearing "
            f"{action.bearing_degrees:.0f}."
        ),
        resolved_label=walker.name,
        source_revision=observation.world_revision,
    )


def bind_travel_to_map_destination(
    action: Action,
    observation: Observation,
) -> BoundNamedTarget | BindingFailure:
    """Bind long travel to one exact currently known settlement marker."""

    if not isinstance(action, TravelToMapDestinationAction):
        return _unbound("Action is not a travel_to_map_destination action.")
    telemetry = observation.telemetry
    if telemetry is None:
        return _unbound("No telemetry is available to bind map travel.")
    if observation.telemetry_stale:
        return _unbound("Telemetry is stale, so map travel cannot be bound.")
    if telemetry.game.loaded is not True:
        return _unbound("The game is not loaded, so map travel cannot begin.")
    if failure := _world_interface_error(observation):
        return _unbound(failure)
    selected = telemetry.selected_characters()
    if not selected:
        return _unbound("No squad members are selected to receive the travel order.")
    matches = [
        destination
        for destination in telemetry.known_map_destinations
        if destination.id == action.destination_id
    ]
    if not matches:
        return _unbound(
            f"Destination {action.destination_id!r} is not a currently known map destination."
        )
    if len(matches) > 1:
        return _unbound(
            f"Destination {action.destination_id!r} matches {len(matches)} known "
            "markers; an ambiguous reference fails closed."
        )
    destination = matches[0]
    location_authoritative = "game.location.identity" in telemetry.capabilities
    if map_destination_already_reached(
        destination,
        current_location_id=telemetry.game.location_id,
        inside_town_walls=telemetry.game.inside_town_walls,
        location_authoritative=location_authoritative,
        whole_group_present=len(selected) == 1,
    ):
        boundary = (
            "already inside" if telemetry.game.inside_town_walls is True else "already within"
        )
        return _unbound(
            f"Destination {destination.name!r} ({destination.id}) is {boundary} "
            "the exact current town; another map-scale order would repeat a "
            "reached destination rather than make progress."
        )
    if not map_destination_travel_available(
        destination,
        current_location_id=telemetry.game.location_id,
        inside_town_walls=telemetry.game.inside_town_walls,
        location_authoritative=location_authoritative,
        whole_group_present=len(selected) == 1,
    ):
        return _unbound(
            f"Destination {destination.name!r} ({destination.id}) is already local "
            f"at map distance {destination.distance:.0f}; another map-scale order "
            "would repeat a reached destination rather than make progress."
        )
    return BoundNamedTarget(
        reason=(
            f"Bound {len(selected)} selected squad member(s) to long travel to "
            f"known map destination {destination.name!r} ({destination.id}) at "
            f"map distance {destination.distance:.0f}."
        ),
        target_id=destination.id,
        resolved_label=destination.name,
        source_revision=observation.world_revision,
    )


def map_travel_is_currently_authorable(observation: Observation) -> bool:
    telemetry = observation.telemetry
    if telemetry is None:
        return False
    selected = telemetry.selected_characters()
    location_authoritative = "game.location.identity" in telemetry.capabilities
    return bool(
        not observation.telemetry_stale
        and telemetry.game.loaded is True
        and bool(selected)
        and any(
            map_destination_travel_available(
                destination,
                current_location_id=telemetry.game.location_id,
                inside_town_walls=telemetry.game.inside_town_walls,
                location_authoritative=location_authoritative,
                whole_group_present=len(selected) == 1,
            )
            for destination in telemetry.known_map_destinations
        )
    )


def bind_regroup_with_squad_member(
    action: Action,
    observation: Observation,
) -> BoundNamedTarget | BindingFailure:
    """Bind one selected actor to one distinct, current squadmate."""

    if not isinstance(action, RegroupWithSquadMemberAction):
        return _unbound("Action is not a regroup_with_squad_member action.")
    telemetry = observation.telemetry
    if telemetry is None:
        return _unbound("No telemetry is available to bind squad regrouping.")
    if observation.telemetry_stale:
        return _unbound("Telemetry is stale, so squad regrouping cannot bind.")
    if telemetry.game.loaded is not True:
        return _unbound("The game is not loaded, so squad regrouping cannot begin.")
    if failure := _world_interface_error(observation):
        return _unbound(failure)
    if telemetry.game.paused is not True:
        return _unbound(
            "Squad regrouping begins from a confirmed pause so its monitored "
            "option owns the complete playback boundary."
        )
    actor_matches = [
        member
        for member in telemetry.roster
        if member.id == action.actor_id
        and member.id in telemetry.selected_character_ids
    ]
    if (
        len(actor_matches) != 1
        or telemetry.primary_character_id != action.actor_id
        or telemetry.selected_character_ids != [action.actor_id]
    ):
        return _unbound("actor_id must be the one exact currently selected squad member.")
    actor = actor_matches[0]
    if actor.alive is not True or actor.conscious is not True or actor.down is True:
        return _unbound(f"Selected actor {actor.name!r} is not confirmed able to travel.")
    if action.target_id == action.actor_id:
        return _unbound("A squad member cannot regroup with itself.")
    target_matches = [member for member in telemetry.roster if member.id == action.target_id]
    if len(target_matches) != 1:
        return _unbound(
            f"target_id must identify one exact current squad member; found "
            f"{len(target_matches)} matches."
        )
    target = target_matches[0]
    if target.alive is not True:
        return _unbound(f"Target squad member {target.name!r} is not confirmed alive.")
    if actor.position is None or target.position is None:
        return _unbound("Both squad members need current world positions for regrouping.")
    dx = actor.position.x - target.position.x
    dz = actor.position.z - target.position.z
    if dx * dx + dz * dz <= SQUAD_REGROUP_ARRIVAL_DISTANCE**2:
        return _unbound(
            f"{actor.name!r} is already within the native arrival boundary of {target.name!r}."
        )
    return BoundNamedTarget(
        reason=(
            f"Bound selected actor {actor.name!r} ({actor.id}) to regroup with "
            f"current squadmate {target.name!r} ({target.id}); native code owns "
            "global lookup, pathing, playback, and arrival."
        ),
        target_id=target.id,
        resolved_label=target.name,
        source_revision=observation.world_revision,
    )


def squad_regroup_is_currently_authorable(observation: Observation) -> bool:
    telemetry = observation.telemetry
    if telemetry is None:
        return False
    selected = telemetry.selected_characters()
    if len(selected) != 1:
        return False
    actor = selected[0]
    return any(
        bind_regroup_with_squad_member(
            RegroupWithSquadMemberAction(
                actor_id=actor.id,
                target_id=target.id,
            ),
            observation,
        ).bound
        for target in telemetry.roster
        if target.id != actor.id
    )


def bind_exit_current_building(
    action: Action,
    observation: Observation,
) -> BoundNamedOperation | BindingFailure:
    """Bind a parameter-free exit request to the current indoor selection."""

    if not isinstance(action, ExitCurrentBuildingAction):
        return _unbound("Action is not an exit_current_building action.")
    telemetry = observation.telemetry
    if telemetry is None:
        return _unbound("No telemetry is available to bind the building exit.")
    if observation.telemetry_stale:
        return _unbound("Telemetry is stale, so the building exit cannot be bound.")
    if telemetry.game.loaded is not True:
        return _unbound("The game is not loaded, so no exit order can be given.")
    if failure := _world_interface_error(observation):
        return _unbound(failure)
    selected = telemetry.selected_characters()
    if not selected:
        return _unbound(
            "0 characters are selected; at least one indoor character must be selected."
        )
    for character in selected:
        if character.indoors is not True:
            return _unbound(
                f"Selected character {character.name!r} is not confirmed inside a building."
            )
    primary = telemetry.primary_character() or selected[0]
    return BoundNamedOperation(
        reason=(
            f"Bound a controller-owned exit from the selected character "
            f"{primary.name!r}'s current building."
        ),
        resolved_label=primary.name,
        source_revision=observation.world_revision,
    )


def bind_respond_to_immediate_threat(
    action: Action,
    observation: Observation,
) -> BoundActor | BindingFailure:
    if not isinstance(action, RespondToImmediateThreatAction):
        return _unbound("Action is not a respond_to_immediate_threat action.")
    if reason := threat_response_authority_error(action, observation):
        return _unbound(reason)
    return BoundActor(
        reason=(
            f"Bound selected actor {action.actor_id!r} and strategy "
            f"{action.strategy.value!r} to one runtime-owned immediate-threat response."
        ),
        target_id=action.actor_id,
        source_revision=observation.world_revision,
    )


def threat_response_is_currently_authorable(observation: Observation) -> bool:
    telemetry = observation.telemetry
    if telemetry is None:
        return False
    selected = telemetry.selected_characters()
    if len(selected) != 1:
        return False
    probe = RespondToImmediateThreatAction(
        actor_id=selected[0].id,
        strategy=ThreatResponseStrategy.ENGAGE,
    )
    return threat_response_authority_error(probe, observation) is None



_RUNTIME_COGNITIVE_ACTION_TYPES = (
    NoopAction,
    StopAction,
    ConsultAdvisorAction,
    RecallMemoryAction,
    ReadFieldbookAction,
)

_RUNTIME_CONTROL_ACTION_TYPES = (
    PauseAction,
    SetSpeedAction,
    WaitAction,
)


def bind_runtime_cognitive(
    action: Action,
    observation: Observation,
) -> EmptyBinding | BindingFailure:
    """Bind zero-input runtime work to the exact observation revision."""

    if not isinstance(action, _RUNTIME_COGNITIVE_ACTION_TYPES):
        return _unbound("Action is not a runtime or cognitive operation.")
    return EmptyBinding(
        reason=f"Bound {action.kind!r} to the current runtime revision.",
        source_revision=observation.world_revision,
    )


def bind_runtime_control(
    action: Action,
    observation: Observation,
) -> EmptyBinding | BindingFailure:
    """Bind runtime playback or waiting to the current observation revision."""

    if not isinstance(action, _RUNTIME_CONTROL_ACTION_TYPES):
        return _unbound("Action is not a runtime-control operation.")
    return EmptyBinding(
        reason=f"Bound {action.kind!r} to the current runtime revision.",
        source_revision=observation.world_revision,
    )


