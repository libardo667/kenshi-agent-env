"""Per-source affordance offer generators, offer models, and completeness boundaries.

Each source enumerator translates one domain of observed telemetry or runtime state
into candidate ``AffordanceOffer`` records before ``affordances`` filters and binds
them against ``operation_definitions``.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from .core.affordance import (
    AffordanceParameter,
    AffordanceSetTarget,
    AffordanceSource,
    AffordanceSourceCompletenessStatus,
    AffordanceTarget,
    AffordanceWithheldCategory,
)
from .core.authority import AuthorizationCode
from .core.observation import NOOP_STRIKE_FEEDBACK_PREFIX, Observation
from .core.operation import (
    ControlMode,
    GameBinding,
    ThreatResponseStrategy,
)
from .core.telemetry import (
    TRADE_WINDOW_AUTHORING_DISTANCE,
    CharacterState,
    ContextActionKind,
    DiscoveredObject,
    InventorySectionView,
    InventorySlotItem,
    MachineState,
    NearbyEntity,
    TaskEntry,
    TelemetrySnapshot,
    WorldTarget,
    inventory_owner_distance_from_primary,
    inventory_owner_is_within_trade_authoring_distance,
    map_destination_travel_available,
)
from .law import owner_told, person_told, selling_told, stolen_told, taking_told
from .operation_binders import (
    go_to_place_is_currently_authorable,
    is_non_character_discovered_object,
    places_to_go,
)
from .operation_definitions import (
    NATIVE_CHARACTER_ORDER_CAPABILITY,
    NATIVE_CLEAR_CHARACTER_JOBS_CAPABILITY,
    NATIVE_CLOSE_INTERFACE_CAPABILITY,
    NATIVE_CONFIRM_CHARACTER_EDITOR_CAPABILITY,
    NATIVE_DIALOGUE_OPTION_CAPABILITY,
    NATIVE_OBJECT_ORDER_CAPABILITY,
    NATIVE_PRODUCE_RESOURCE_CAPABILITY,
    NATIVE_RESOURCE_OPERATOR_STATE_CAPABILITY,
    NATIVE_SHIFT_BODY_CAPABILITY,
    NATIVE_TRADE_WINDOW_CAPABILITY,
    NATIVE_TRANSFER_CAPABILITY,
    NEARBY_ORDERABLE_TASKS_CAPABILITY,
    SQUAD_REGROUP_ARRIVAL_DISTANCE,
    _body_is_shiftable,
    _immobile_selected_members,
    _incapacitated_selected_members,
    character_has_clearable_jobs,
)
from .wounds import open_wounds_told


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class OperationBindingError(ValueError):
    """One typed failure from the sole fresh-binding authority."""

    def __init__(self, message: str, *, code: AuthorizationCode) -> None:
        super().__init__(message)
        self.code = code


def _operation_binding_error(reason: str) -> OperationBindingError:
    code = (
        AuthorizationCode.BINDING_AMBIGUOUS
        if "ambiguous" in reason.lower()
        else AuthorizationCode.BINDING_ABSENT
    )
    return OperationBindingError(reason, code=code)


class AffordanceParameterKind(StrEnum):
    INTEGER = "integer"
    NUMBER = "number"
    TEXT = "text"
    CHOICE = "choice"


SEMANTICALLY_ADAPTED_GAME_BINDINGS: frozenset[GameBinding] = frozenset(
    {
        GameBinding.TOGGLE_INVENTORY,
        GameBinding.TOGGLE_STATS,
        GameBinding.TOGGLE_MAP,
        GameBinding.TOGGLE_RESEARCH,
        GameBinding.TOGGLE_CRAFTING,
        GameBinding.CAMERA_ROTATE_LEFT,
        GameBinding.CAMERA_ROTATE_RIGHT,
        GameBinding.SELECT_ALL,
    }
)

# These controls address a changing portrait slot rather than a witnessed
# character identity. Keep them as actuator coverage, but do not offer them to
# the playing model when the native exact-identity route is available. The
# semantic route may itself be temporarily blocked by a modal; that is a reason
# to close the modal, not to resurrect an opaque policy bypass.
OPAQUE_CHARACTER_SELECTION_GAME_BINDINGS: frozenset[GameBinding] = frozenset(
    {
        GameBinding.CHARACTER_NEXT,
        GameBinding.CHARACTER_PREV,
        *(GameBinding[f"SELECT_GROUP_{index}"] for index in range(10)),
    }
)

# When an interface owns input, the playing model should see only choices that
# operate on that interface or on the run itself. World movement, camera, raw
# bindings, selection, and opening another screen are contradictory until the
# current modal reaches an explicit close terminal.
INTERFACE_SCOPED_OPERATION_KINDS: frozenset[str] = frozenset(
    {
        "consult_advisor",
        "noop",
        # A transfer exists only while two inventories are open, so gating it
        # behind a clear interface withheld the one operation that requires the
        # opposite. It was the last mirror of the retired clicking surface: this
        # list still named six operations that no longer exist and none of the
        # ones that replaced them.
        "transfer_item",
        # Pairing a second inventory while one is already open is how a trade
        # or a looting window is reached at all.
        "open_trade_window",
        "close_active_interface",
        "confirm_character_editor",
        "activate_ui_control",
        "select_dialogue_option",
        # Playback is declared global_ui: it suspends the whole world and is
        # orthogonal to what is on screen, exactly as it is for a player, who
        # can pause with the inventory open. Gating it behind a clear interface
        # would let a modal strand an agent in a world whose clock it cannot
        # start. `wait` is deliberately not here - it is only meaningful while
        # the world both runs and is being watched.
        "pause",
        "set_speed",
        "read_fieldbook",
        "recall_memory",
        "open_topic",
        "stop",
    }
)


class AffordanceParameterSpec(_StrictModel):
    name: str = Field(min_length=1, max_length=80)
    kind: AffordanceParameterKind
    description: str = Field(min_length=1, max_length=300)
    required: bool = True
    minimum: float | None = None
    maximum: float | None = None
    choices: tuple[str, ...] = ()


class AffordanceSelection(_StrictModel):
    """The entire game-action language exposed to the playing model.

    A choice is named by what it means, not by an opaque handle. The handle
    remains for runtime provenance and is accepted when a caller has one, but a
    playing model is never required to reproduce it.

    That requirement was a real failure mode rather than a theoretical one: a
    live run stopped at step zero three times over because the model emitted
    `aff-9f556b8eaba80dbfd68c`, a plausible twenty-hex-character id that had
    never existed in any observation. Every other field it emits is meaningful
    and it gets those right; a hash is the one thing it cannot check itself
    against, and an invented one is indistinguishable from a remembered one.
    """

    semantic: str = Field(min_length=1, max_length=100)
    target_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=500,
        description=(
            "Exact current target disambiguator. Emit null when the offered "
            "target_id_required flag is false; otherwise copy the offered value."
        ),
    )
    parameters: list[AffordanceParameter] = Field(default_factory=list, max_length=8)

    def parameter_map(self) -> dict[str, JsonValue]:
        return {parameter.name: parameter.value for parameter in self.parameters}

    def describe(self) -> str:
        """How this choice reads back in a refusal."""

        return (
            f"{self.semantic!r} on {self.target_id!r}"
            if self.target_id
            else repr(self.semantic)
        )


class AffordanceOffer(_StrictModel):
    affordance_id: str = Field(pattern=r"^aff-[0-9a-f]{20}$")
    source: AffordanceSource
    semantic: str = Field(min_length=1, max_length=100)
    # Long enough for everything a machine can report beside what the order does.
    # Too short a limit would end the run, because an offer that fails to
    # validate takes the whole menu with it.
    description: str = Field(min_length=1, max_length=1000)
    target: AffordanceTarget | None = None
    parameters: tuple[AffordanceParameterSpec, ...] = ()
    operation_kind: str = Field(min_length=1, max_length=80)
    operation_arguments: dict[str, JsonValue] = Field(default_factory=dict)
    offered_at_telemetry_sequence: int = Field(ge=0)
    applicable_targets: tuple[AffordanceSetTarget, ...] = ()

    def planner_digest(self) -> dict[str, JsonValue]:
        """Project only semantic choice, exact target, and gameplay parameters."""

        return {
            "affordance_id": self.affordance_id,
            "semantic": self.semantic,
            "source": self.source.value,
            "description": self.description,
            "target": self.target.model_dump(mode="json") if self.target else None,
            "parameters": [
                parameter.model_dump(mode="json", exclude_none=True)
                for parameter in self.parameters
            ],
        }


def _offer_id(
    *,
    sequence: int,
    source: AffordanceSource,
    semantic: str,
    target_id: str | None,
    operation_kind: str,
    operation_arguments: dict[str, JsonValue],
) -> str:
    """Identity of a choice: what it is, not when it was seen.

    `sequence` was part of this hash, so "operate on that iron deposit" had a
    different identity on every telemetry publication. A planner authored the
    choice, the input lease waited, telemetry advanced, and the boundary looked
    for an identity that no longer existed anywhere - reporting "Affordance is
    absent from the current observation" while the deposit sat there and the
    same choice was being offered under a new name.

    Any operation whose lease wait spanned a publication was unauthorizable,
    which is why mining kept failing while paused-world UI actions succeeded.

    When the offer was made is provenance, and `offered_at_telemetry_sequence`
    already records it; freshness is settled by the world revision, telemetry
    age, binding, and recipient basis - none of which need identity to rot.
    """

    del sequence
    identity = json.dumps(
        {
            "source": source.value,
            "semantic": semantic,
            "target_id": target_id,
            "operation_kind": operation_kind,
            "operation_arguments": operation_arguments,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return f"aff-{sha256(identity.encode('utf-8')).hexdigest()[:20]}"


def _offer(
    observation: Observation,
    *,
    source: AffordanceSource,
    semantic: str,
    description: str,
    operation_kind: str,
    target: AffordanceTarget | None = None,
    parameters: tuple[AffordanceParameterSpec, ...] = (),
    arguments: dict[str, JsonValue] | None = None,
    applicable_targets: tuple[AffordanceSetTarget, ...] = (),
) -> AffordanceOffer:
    telemetry = observation.telemetry
    if telemetry is None:
        raise ValueError("cannot offer a game affordance without telemetry")
    operation_arguments = arguments or {}
    semantic_targets = applicable_targets
    if not semantic_targets and target is not None:
        semantic_targets = (
            AffordanceSetTarget(
                role="target",
                target_id=target.target_id,
                kind=target.kind,
            ),
        )
    return AffordanceOffer(
        affordance_id=_offer_id(
            sequence=telemetry.sequence,
            source=source,
            semantic=semantic,
            target_id=target.target_id if target else None,
            operation_kind=operation_kind,
            operation_arguments=operation_arguments,
        ),
        source=source,
        semantic=semantic,
        description=description,
        target=target,
        parameters=parameters,
        operation_kind=operation_kind,
        operation_arguments=operation_arguments,
        offered_at_telemetry_sequence=telemetry.sequence,
        applicable_targets=semantic_targets,
    )


def _runtime_offers(observation: Observation) -> Iterable[AffordanceOffer]:
    telemetry = observation.telemetry
    suppress_observe = bool(
        telemetry is not None
        and telemetry.game.loaded is True
        and observation.planner_feedback
        and observation.planner_feedback.startswith(NOOP_STRIKE_FEEDBACK_PREFIX)
    )
    if not suppress_observe:
        yield _offer(
            observation,
            source=AffordanceSource.RUNTIME,
            semantic="observe",
            description="Take no game input and re-evaluate current evidence.",
            operation_kind="noop",
            arguments={"reason": "Re-evaluate current evidence."},
        )
    yield _offer(
        observation,
        source=AffordanceSource.RUNTIME,
        semantic="stop_run",
        description="End the whole run at an explicit terminal boundary.",
        operation_kind="stop",
        arguments={"reason": "The selected objective is terminal."},
    )
    if telemetry is not None and telemetry.game.loaded:
        # Playback control. Kenshi loads paused, and every operation whose
        # milestone is a world outcome needs game time to advance before it can
        # reach one. Without these offered, an agent handed a paused save has no
        # move that can ever succeed: a live run spent all three of its plans on
        # world commands, reported "no causal transition" each time, and aborted
        # with elapsed_minutes frozen at its starting value. Sixty-four
        # affordances were on the menu and not one of them could start the clock.
        if telemetry.game.paused:
            yield _offer(
                observation,
                source=AffordanceSource.RUNTIME,
                semantic="resume_game",
                description=(
                    "Resume play. The world is paused, so nothing that depends "
                    "on the world changing can complete until it runs."
                ),
                operation_kind="pause",
                arguments={"paused": False},
            )
        else:
            yield _offer(
                observation,
                source=AffordanceSource.RUNTIME,
                semantic="pause_game",
                description="Pause play to decide without the world moving on.",
                operation_kind="pause",
                arguments={"paused": True},
            )
            # Gears only mean anything while the world is running, and waiting
            # through a paused world burns real seconds for no game time.
            yield _offer(
                observation,
                source=AffordanceSource.RUNTIME,
                semantic="set_playback_speed",
                description=(
                    "Set running playback speed gear: 1 (1x normal), 2 (3x fast), "
                    "or 3 (5x fastest)."
                ),
                operation_kind="set_speed",
                parameters=(
                    AffordanceParameterSpec(
                        name="speed",
                        kind=AffordanceParameterKind.INTEGER,
                        description="Playback speed gear: 1 (1x), 2 (3x), or 3 (5x).",
                        minimum=1,
                        maximum=3,
                    ),
                ),
            )
            yield _offer(
                observation,
                source=AffordanceSource.RUNTIME,
                semantic="wait",
                description=(
                    "Let the running world advance for a bounded interval "
                    "without sending input. It ends early when somebody runs out of "
                    "orders, comes to or stops fighting, and when there is trouble."
                    + open_wounds_told(telemetry.roster)
                ),
                operation_kind="wait",
                parameters=(
                    AffordanceParameterSpec(
                        name="seconds",
                        kind=AffordanceParameterKind.NUMBER,
                        description=(
                            "Seconds of real time to let the running world advance (0 to 60)."
                        ),
                        minimum=0,
                        maximum=60,
                    ),
                ),
            )
    if observation.advisor is not None and observation.advisor.may_request:
        yield _offer(
            observation,
            source=AffordanceSource.RUNTIME,
            semantic="consult_advisor",
            description="Request a read-only strategic second opinion.",
            operation_kind="consult_advisor",
            parameters=(
                AffordanceParameterSpec(
                    name="question",
                    kind=AffordanceParameterKind.TEXT,
                    description="Strategic question whose answer could change the goal.",
                ),
                AffordanceParameterSpec(
                    name="focus",
                    kind=AffordanceParameterKind.CHOICE,
                    description="Gameplay topic for the advice.",
                    choices=(
                        "next_goal",
                        "survival",
                        "food",
                        "economy",
                        "recruitment",
                        "travel",
                        "recovery",
                    ),
                ),
            ),
        )
    if observation.memories or observation.recent_action_outcomes:
        yield _offer(
            observation,
            source=AffordanceSource.RUNTIME,
            semantic="recall_memory",
            description="Search older durable gameplay continuity.",
            operation_kind="recall_memory",
            parameters=(
                AffordanceParameterSpec(
                    name="query",
                    kind=AffordanceParameterKind.TEXT,
                    description="Specific older gameplay fact that could change the decision.",
                ),
            ),
            arguments={"source": "durable_memory", "max_records": 4},
        )
    if observation.fieldbook_projects:
        yield _offer(
            observation,
            source=AffordanceSource.RUNTIME,
            semantic="read_fieldbook",
            description="Read bounded private project context.",
            operation_kind="read_fieldbook",
            parameters=(
                AffordanceParameterSpec(
                    name="query",
                    kind=AffordanceParameterKind.TEXT,
                    description="Specific private-project context to retrieve.",
                ),
            ),
            arguments={"max_entries": 4},
        )
    # A topic that opened by itself can be asked for too. It then stays, and a
    # request is not lost because the game opened the topic a moment earlier.
    guide = observation.topics
    if topics := [
        *(topic.name for topic in guide.closed),
        *(topic.name for topic in guide.open if not topic.asked_for),
    ]:
        yield _offer(
            observation,
            source=AffordanceSource.RUNTIME,
            semantic="open_topic",
            description=(
                "Open one topic of the guide to the game for the rest of the run. "
                "Nothing happens in the game."
            ),
            operation_kind="open_topic",
            parameters=(
                AffordanceParameterSpec(
                    name="topic",
                    kind=AffordanceParameterKind.CHOICE,
                    description=(
                        "Which topic; `topics.closed` says what each is about. One in "
                        "`topics.open` closes again by itself unless you ask for it."
                    ),
                    choices=tuple(sorted(topics)),
                ),
            ),
        )


_COLLECTING_OUTPUT = (
    "Collect it with loot_target, then transfer_item."
)


def _machine_facts(machine: MachineState | None) -> str:
    """What a machine says about itself, ready to sit in front of more prose."""

    facts = machine.summary() if machine is not None else ""
    return f"{facts} " if facts else ""


def _context_order_description(
    order: ContextActionKind,
    target: WorldTarget,
) -> str:
    """Say what the order actually does, not merely that it exists."""

    if order == ContextActionKind.OPERATE and target.kind == "natural_resource":
        # The machine's own reading already says how many people are working it.
        staffing = (
            ""
            if target.machine is not None and target.machine.operator_capacity > 0
            else f"({len(target.current_operator_ids)}/{target.operator_capacity} "
            "operator slots occupied) "
        )
        # That order is withheld while nothing more fits, so do not name it then.
        one_cycle = (
            ""
            if target.machine is not None and target.machine.output_is_full
            else " produce_resource_output instead runs one +1 cycle and "
            "releases the job."
        )
        return (
            f"{_machine_facts(target.machine)}"
            f"Give the selection a standing job operating {target.name[:80]!r} "
            f"{staffing}(clearable via clear_character_jobs). Completes when "
            "somebody is accepted as operator, not when anything is made. "
            f"Output stays inside. {_COLLECTING_OUTPUT}{one_cycle}"
            f"{owner_told(target.owner)}"
        )
    if order.value == "first_aid":
        return (
            f"Have everybody selected give first aid to {target.name!r}. Kenshi "
            "offers this on somebody selected too, for their own wounds."
        )
    return f"Issue {order.value!r} to {target.name!r}.{owner_told(target.owner)}"


_OBJECT_ORDER_EQUIVALENTS: dict[str, frozenset[str]] = {
    "use_bed_order": frozenset({"use_bed_order", "use_bed"}),
    "unlock_door_player_order": frozenset(
        {"unlock_door_player_order", "unlock_door", "unlock_door_here"}
    ),
    "bash_door_player_order": frozenset(
        {"bash_door_player_order", "bash_door", "bash_door_here"}
    ),
    "bash_gate_player_order": frozenset({"bash_gate_player_order", "bash_gate"}),
}


def _selection_already_holds_object_order(
    telemetry: TelemetrySnapshot,
    target_id: str,
    order: str,
) -> bool:
    """Return True when every selected squadmate already holds this order on target_id."""

    selected_ids = telemetry.selected_character_ids
    selected = telemetry.selected_characters()
    if not selected_ids or len(selected) != len(selected_ids):
        return False
    matching_tasks = _OBJECT_ORDER_EQUIVALENTS.get(order, frozenset({order}))
    for member in selected:
        work = member.work
        if work is None:
            return False
        entries: list[TaskEntry] = list(work.ordinary_orders.items)
        if work.jobs_enabled:
            entries.extend(work.jobs.items)
        entries.extend(work.permanent_jobs.items)
        if work.current_activity is not None:
            entries.append(work.current_activity)
        if not any(
            entry.subject_id == target_id
            and entry.task_name is not None
            and entry.task_name.lower() in matching_tasks
            for entry in entries
        ):
            return False
    return True


def _object_order_description(order: str, found: DiscoveredObject) -> str:
    label = (found.name or found.id)[:80]
    return (
        f"Order the current selection to {order.replace('_', ' ')} on "
        f"{found.category.lower()} {label!r} ({found.distance:g} away). "
        f"Kenshi currently advertises this order on it as {order.upper()}."
        + owner_told(found.owner)
        + _locked_door_told(order, found)
        + _object_order_consequence(order, found.machine)
    )


def _locked_door_told(order: str, found: DiscoveredObject) -> str:
    """What an order means for a lock, which its name does not say.

    On 31 December 2026 somebody was told to open the door of a shop that had shut
    for the night. They picked its lock, the guards knocked down the whole squad,
    and all three woke up in jail.
    """

    picks = order == "pick_lock" or (order == "open_door" and found.locked is True)
    crime = found.owner is not None and found.owner.protected_by_law is True
    told = ""
    if found.locked is True:
        told = " It is locked"
        if picks:
            told += ", so this means picking the lock"
        elif order.startswith("bash_"):
            told += ", and this breaks it open"
        told += "."
    if picks and crime:
        told += (
            " Picking it is a crime, with a bounty of 1,000 cats, and guards who notice"
            " it attack."
        )
        if found.locked is True:
            told += " A shop that is shut for the night opens again by day."
    elif found.locked is True and order.startswith("bash_") and crime:
        told += (
            " It is not known whether the law counts that as a crime, but the door"
            " belongs to somebody it protects."
        )
    return told


def _object_order_consequence(order: str, machine: MachineState | None) -> str:
    """What this order means for a machine, where the order's name does not say."""

    if machine is None:
        return ""
    facts = machine.summary()
    if order in {"loot_target", "loot_container"}:
        if machine.production is None:
            # A chest or a bed makes nothing, so there is no output to collect.
            return ""
        meaning = (
            "This is how a machine's output is collected: it opens the machine "
            "beside that person's own inventory, then transfer_item takes items out. "
            "If several are sent, it shows whoever arrived last."
        )
        return f" {meaning} {facts}".rstrip()
    if not order.startswith("operate"):
        # Its reading is in the telemetry; it does not bear on, say, a repair.
        return ""
    return f" {facts}".rstrip()


def _context_order_offers(observation: Observation) -> Iterable[AffordanceOffer]:
    telemetry = observation.telemetry
    if telemetry is None:
        return
    capabilities = set(telemetry.capabilities)
    native = "control.perform_context_action" in capabilities
    character_order_supersedes_first_aid = (
        observation.control_mode is ControlMode.NATIVE_ASSISTED
        and telemetry.ui.active_screen == "world"
        and {
            NATIVE_CHARACTER_ORDER_CAPABILITY,
            NEARBY_ORDERABLE_TASKS_CAPABILITY,
            "nearby.characters",
        }
        <= capabilities
    )
    for target in telemetry.world_targets:
        for order in target.context_actions:
            if not (
                native
                and (
                    (
                        order == ContextActionKind.OPERATE
                        and target.kind == "natural_resource"
                        and NATIVE_RESOURCE_OPERATOR_STATE_CAPABILITY in capabilities
                        and target.default_task == "operate_machinery"
                        and target.operator_capacity is not None
                        and target.operator_capacity > 0
                        and target.current_operators_complete
                    )
                    or (
                        order == ContextActionKind("first_aid")
                        and target.kind == "squad_character"
                    )
                )
            ):
                continue
            if (
                character_order_supersedes_first_aid
                and target.id != telemetry.primary_character_id
                and target.advertised_tasks_probed
                and bool(
                    {"first_aid", "first_aid_order"}
                    & set(target.orderable_task_names())
                )
            ):
                continue
            operation_kind = "perform_context_action"
            yield _offer(
                observation,
                source=AffordanceSource.CONTEXT_ORDER,
                semantic=order.value,
                description=_context_order_description(order, target)
                + _wounds_it_would_treat(telemetry, order.value, target.id),
                operation_kind=operation_kind,
                target=AffordanceTarget(
                    target_id=target.id,
                    label=target.name,
                    kind=target.kind,
                ),
                arguments={"target_id": target.id, "context_action": order.value},
            )
    natural_resource_operate_ids = {
        target.id
        for target in telemetry.world_targets
        if target.kind == "natural_resource"
        and ContextActionKind.OPERATE in target.context_actions
        and target.default_task == "operate_machinery"
    }
    if (
        observation.control_mode is ControlMode.NATIVE_ASSISTED
        and telemetry.ui.active_screen == "world"
        and telemetry.ui.modal_open is False
        and telemetry.ui.dialogue_open is False
        and not _incapacitated_selected_members(telemetry)
        and {NATIVE_OBJECT_ORDER_CAPABILITY, "identity.stable_handles"} <= capabilities
    ):
        seen_object_orders: set[tuple[str, str]] = set()
        for found in telemetry.orderable_objects():
            if not found.advertised_tasks_probed:
                continue
            if not is_non_character_discovered_object(telemetry, found):
                continue
            label = found.name or found.id
            kind = found.category.lower()
            for object_order in found.orderable_task_names():
                if (found.id, object_order) in seen_object_orders:
                    continue
                seen_object_orders.add((found.id, object_order))
                if (
                    object_order == "operate_machinery"
                    and found.id in natural_resource_operate_ids
                ):
                    continue
                if _selection_already_holds_object_order(
                    telemetry, found.id, object_order
                ):
                    continue
                yield _offer(
                    observation,
                    source=AffordanceSource.CONTEXT_ORDER,
                    semantic=object_order,
                    description=_object_order_description(object_order, found),
                    operation_kind="perform_object_order",
                    target=AffordanceTarget(
                        target_id=found.id,
                        label=label,
                        kind=kind,
                    ),
                    arguments={"target_id": found.id, "order": object_order},
                )


def _body_shift_offers(observation: Observation) -> Iterable[AffordanceOffer]:
    """Offer every body the agent could currently become.

    Enumerated rather than left to the planner to name, for the same reason
    every other target is: an operation proposed against an entity the
    observation does not currently offer is a plan that cannot bind, and the
    planner learns nothing useful from the refusal.
    """

    telemetry = observation.telemetry
    if telemetry is None or observation.control_mode is not ControlMode.NATIVE_ASSISTED:
        return
    capabilities = set(telemetry.capabilities)
    required = {
        NATIVE_SHIFT_BODY_CAPABILITY,
        "identity.stable_handles",
        "nearby.characters",
    }
    if not required <= capabilities:
        return
    if telemetry.ui.active_screen != "world":
        return
    for entity in telemetry.nearby_entities:
        if not _body_is_shiftable(entity):
            continue
        faction = entity.faction or "no faction"
        yield _offer(
            observation,
            source=AffordanceSource.NEARBY_CHARACTER,
            semantic="shift_into_body",
            description=(
                f"Become {entity.name!r} of {faction}, leaving the current body behind."
            ),
            operation_kind="shift_into_body",
            target=AffordanceTarget(
                target_id=entity.id,
                label=entity.name,
                kind="character",
            ),
            arguments={"target_id": entity.id},
        )


# One person affording a dozen distinct orders is already an unusual scene;
# Uncapped. Twelve orders per person, chosen silently, with nothing saying a
# thirteenth was dropped, would overrule the menu authority we asked Kenshi to
# provide.
MAX_ORDERS_OFFERED_PER_PERSON = None


def _who_will_talk(telemetry: TelemetrySnapshot) -> str:
    """Who does the talking when several people are sent to one person.

    Kenshi gives the order to everybody selected, and they take turns, each
    closing the trade window of the one before. A mod that says so calls the
    others off once one of them is talking. Older ones do not.
    """

    count = len(telemetry.selected_character_ids)
    if count < 2:
        return ""
    if "control.one_person_talks" not in telemetry.capabilities:
        return (
            f" All {count} people selected will start this conversation, one after "
            "another, and each closes the trade window of the one before. To trade, "
            "select one person first."
        )
    return (
        f" One of the {count} people selected will start this conversation, "
        "whoever gets there first, and the others come along. A shop then trades "
        "with that person's pack. To choose who it is, select one person first."
    )


def _character_order_description(
    order: str,
    entity: NearbyEntity | WorldTarget,
) -> str:
    """Say what the order is, on whom, and in what state they are.

    The order keeps Kenshi's own name rather than a prettier synonym. A run
    bundle a year from now should let someone match the choice to the engine
    task it issued, and a translation layer would break that for the sake of
    reading slightly better.
    """

    if isinstance(entity, NearbyEntity):
        if entity.conscious is False:
            standing = "unconscious"
        elif entity.is_helpless:
            standing = "conscious, but carried, limp or playing dead"
        else:
            standing = "conscious"
        faction = entity.faction or "no faction"
        law = person_told(entity)
    else:
        standing = "squadmate"
        faction = "player squad"
        law = ""
    distance = f"{entity.distance:g} away" if entity.distance is not None else "distance unknown"
    return (
        f"Order the current selection to {order.replace('_', ' ')} "
        f"{entity.name!r} ({faction}, {standing}, {distance}). "
        f"Kenshi currently advertises this order on them as {order.upper()}.{law}"
    )


def _wounds_it_would_treat(
    telemetry: TelemetrySnapshot,
    order: str,
    target_id: str,
) -> str:
    """What first aid is for on this person, where the choice is made."""

    if order not in {"first_aid", "first_aid_order"}:
        return ""
    return open_wounds_told(
        [member for member in telemetry.roster if member.id == target_id]
    )


_FOLLOW_EQUIVALENT_CHARACTER_ORDERS: frozenset[str] = frozenset(
    {
        "stay_close_to_target",
        "follow_player_order",
        "bodyguard",
    }
)


def _same_character_handle_id(left: str | None, right: str | None) -> bool:
    """Match character handle IDs across transient platoon-container fields."""

    if not left or not right:
        return False
    if left == right:
        return True
    left_parts = left.split("-")
    right_parts = right.split("-")
    return (
        len(left_parts) == 8
        and len(right_parts) == 8
        and left_parts[0] == "entity"
        and right_parts[0] == "entity"
        and left_parts[3] == "00000001"
        and right_parts[3] == "00000001"
        and (left_parts[1], left_parts[2], left_parts[6], left_parts[7])
        == (right_parts[1], right_parts[2], right_parts[6], right_parts[7])
    )


def _selection_already_holds_character_order(
    telemetry: TelemetrySnapshot,
    target_id: str,
    order: str,
) -> bool:
    """Return True when every selected squadmate already holds this order on target_id."""

    selected_ids = telemetry.selected_character_ids
    selected = telemetry.selected_characters()
    if not selected_ids or len(selected) != len(selected_ids):
        return False
    matching_tasks = (
        _FOLLOW_EQUIVALENT_CHARACTER_ORDERS
        if order in _FOLLOW_EQUIVALENT_CHARACTER_ORDERS
        else frozenset({order})
    )
    for member in selected:
        work = member.work
        if work is None:
            return False
        entries: list[TaskEntry] = list(work.ordinary_orders.items)
        if work.jobs_enabled:
            entries.extend(work.jobs.items)
        entries.extend(work.permanent_jobs.items)
        if work.current_activity is not None:
            entries.append(work.current_activity)
        if not any(
            _same_character_handle_id(entry.subject_id, target_id)
            and entry.task_name is not None
            and entry.task_name.lower() in matching_tasks
            for entry in entries
        ):
            return False
    return True


def _character_order_offers(observation: Observation) -> Iterable[AffordanceOffer]:
    """Offer every order Kenshi currently advertises on every nearby person.

    Deliberately uncurated. The engine already answered, per target, which of
    its own tasks apply, so this enumerates that answer instead of re-deriving
    it. Attacking, looting, and aiding are not special cases here; they are
    whatever Kenshi said yes to on someone standing nearby.

    Unprobed people are skipped rather than offered empty: probing is budgeted,
    so silence about what someone affords is not a claim that they afford
    nothing.
    """

    telemetry = observation.telemetry
    if telemetry is None or observation.control_mode is not ControlMode.NATIVE_ASSISTED:
        return
    capabilities = set(telemetry.capabilities)
    required = {
        NATIVE_CHARACTER_ORDER_CAPABILITY,
        NEARBY_ORDERABLE_TASKS_CAPABILITY,
        "nearby.characters",
    }
    if not required <= capabilities:
        return
    if telemetry.ui.active_screen != "world":
        return
    if telemetry.ui.modal_open is not False or telemetry.ui.dialogue_open is not False:
        return
    if _incapacitated_selected_members(telemetry):
        return
    selected_ids = set(telemetry.selected_character_ids)
    if telemetry.primary_character_id:
        selected_ids.add(telemetry.primary_character_id)
    for entity in telemetry.nearby_entities:
        if not entity.advertised_tasks_probed:
            continue
        advertised_orders = entity.orderable_task_names()
        advertised_set = frozenset(advertised_orders)
        for order in advertised_orders:
            if order == "bodyguard" and "stay_close_to_target" in advertised_set:
                # Native goal-adoption proof currently checks `getCurrentGoal()`,
                # and Kenshi executes `BODYGUARD` via a `STAY_CLOSE_TO_TARGET`
                # sub-goal outside active combat, causing `bodyguard` to time out
                # while `stay_close_to_target` succeeds immediately.
                continue
            if _selection_already_holds_character_order(telemetry, entity.id, order):
                continue
            yield _offer(
                observation,
                source=AffordanceSource.NEARBY_CHARACTER,
                semantic=order,
                description=_character_order_description(order, entity)
                + (_who_will_talk(telemetry) if order == "player_talk_to" else "")
                + _wounds_it_would_treat(telemetry, order, entity.id),
                operation_kind="perform_character_order",
                target=AffordanceTarget(
                    target_id=entity.id,
                    label=entity.name,
                    kind="character",
                ),
                arguments={"target_id": entity.id, "order": order},
            )
    for target in telemetry.world_targets:
        if target.kind != "squad_character" or not target.advertised_tasks_probed:
            continue
        if target.id in selected_ids:
            continue
        advertised_orders = target.orderable_task_names()
        advertised_set = frozenset(advertised_orders)
        for order in advertised_orders:
            if order == "bodyguard" and "stay_close_to_target" in advertised_set:
                continue
            if _selection_already_holds_character_order(telemetry, target.id, order):
                continue
            yield _offer(
                observation,
                source=AffordanceSource.SQUAD,
                semantic=order,
                description=_character_order_description(order, target)
                + _wounds_it_would_treat(telemetry, order, target.id),
                operation_kind="perform_character_order",
                target=AffordanceTarget(
                    target_id=target.id,
                    label=target.name,
                    kind="squad_character",
                ),
                arguments={"target_id": target.id, "order": order},
            )


def _opaque_semantic_target_id(prefix: str, value: dict[str, JsonValue]) -> str:
    """Name one semantic choice without publishing its mechanical address."""

    identity = json.dumps(value, sort_keys=True, separators=(",", ":"))
    return f"{prefix}-{sha256(identity.encode('utf-8')).hexdigest()[:24]}"


MAX_TRADE_WINDOWS_OFFERED: int | None = None


def _trade_window_offers(observation: Observation) -> Iterable[AffordanceOffer]:
    """Offer pairing the selected character's inventory with someone else's.

    This is the state a transfer acts in, and the single-inventory opener
    cannot produce it: `showInventory` shows a character's personal gear, which
    is the view for stealing. Kenshi's own window types come along unchanged -
    looting and money trading are one mechanism with a flag, not two problems.
    """

    telemetry = observation.telemetry
    if telemetry is None or observation.control_mode is not ControlMode.NATIVE_ASSISTED:
        return
    if NATIVE_TRADE_WINDOW_CAPABILITY not in set(telemetry.capabilities):
        return
    if telemetry.ui.dialogue_open is not False:
        return
    actor = telemetry.primary_character_id
    if actor is None:
        return
    held = {inventory.owner_id for inventory in telemetry.ui.open_inventories}

    def _owner_sort_key(owner_id: str) -> tuple[float, str]:
        distance = inventory_owner_distance_from_primary(telemetry, owner_id)
        return (distance if distance is not None else float("inf"), owner_id)

    squad_candidates = sorted(
        [
            (member.id, member.name, "squad_character")
            for member in telemetry.roster
            if member.id != actor
        ],
        key=lambda item: _owner_sort_key(item[0]),
    )
    resource_candidates = sorted(
        [
            (target.id, target.name, target.kind)
            for target in telemetry.world_targets
            if target.kind == "natural_resource"
            and ContextActionKind.OPERATE in target.context_actions
            and target.default_task == "operate_machinery"
        ],
        key=lambda item: _owner_sort_key(item[0]),
    )
    container_candidates = sorted(
        [
            (found.id, found.name or found.id, found.category)
            for found in telemetry.discovered_objects
            if found.advertised_tasks_probed
            and bool(
                {"loot_container", "inventory"} & set(found.orderable_task_names())
            )
        ],
        key=lambda item: _owner_sort_key(item[0]),
    )
    nearby_candidates = sorted(
        [
            (entity.id, entity.name, entity.kind)
            for entity in telemetry.nearby_entities
        ],
        key=lambda item: _owner_sort_key(item[0]),
    )
    others: list[tuple[str, str, str]] = (
        squad_candidates
        + resource_candidates
        + container_candidates
        + nearby_candidates
    )
    seen_owners: set[str] = {actor} | held
    offered = 0
    for owner_id, label, kind in others:
        if (
            owner_id in seen_owners
            or not inventory_owner_is_within_trade_authoring_distance(
                telemetry,
                owner_id,
            )
            or (
                MAX_TRADE_WINDOWS_OFFERED is not None
                and offered >= MAX_TRADE_WINDOWS_OFFERED
            )
        ):
            continue
        seen_owners.add(owner_id)
        offered += 1
        yield _offer(
            observation,
            source=AffordanceSource.INVENTORY,
            semantic="open_trade_window",
            description=(
                f"Open your inventory alongside {kind} {label!r} so items can "
                "move between them. This owner is inside the conservative local "
                f"interaction fence ({TRADE_WINDOW_AUTHORING_DISTANCE:g} units); "
                "Kenshi's exact trade-range predicate is still required before "
                "the window can complete."
            ),
            operation_kind="open_trade_window",
            target=AffordanceTarget(target_id=owner_id, label=label, kind=kind),
            arguments={
                "first_owner_id": actor,
                "second_owner_id": owner_id,
                "window_type": "auto",
            },
        )


def _interface_exit_offers(observation: Observation) -> Iterable[AffordanceOffer]:
    """Offer one native escape whenever an observed interface blocks the world."""

    telemetry = observation.telemetry
    if telemetry is None or observation.control_mode is not ControlMode.NATIVE_ASSISTED:
        return
    if NATIVE_CLOSE_INTERFACE_CAPABILITY not in set(telemetry.capabilities):
        return
    ui = telemetry.ui
    # This mandatory recruitment surface has a meaningful accept operation.
    # Never present generic closure beside it: closing can discard the recruit.
    if ui.character_editor_open is True:
        return
    blocked = bool(
        ui.dialogue_open is True
        or ui.modal_open is True
        or (ui.open_inventory_windows or 0) > 0
        or ui.stats_window_open is True
        or ui.prospecting_window_open is True
        or ui.management_screen_open is True
        or (ui.active_screen is not None and ui.active_screen != "world")
    )
    if not blocked:
        return
    yield _offer(
        observation,
        source=AffordanceSource.NATIVE_OPERATION,
        semantic="return_to_world",
        description=(
            "Close the currently blocking interface through Kenshi's native UI "
            "lifecycle and return to the world."
        ),
        operation_kind="close_active_interface",
        arguments={},
    )


def _character_editor_offers(observation: Observation) -> Iterable[AffordanceOffer]:
    """Offer the exact native accept operation for mandatory recruitment UI."""

    telemetry = observation.telemetry
    if telemetry is None or observation.control_mode is not ControlMode.NATIVE_ASSISTED:
        return
    if NATIVE_CONFIRM_CHARACTER_EDITOR_CAPABILITY not in set(telemetry.capabilities):
        return
    if (
        telemetry.ui.character_editor_open is not True
        or telemetry.ui.active_screen != "character_editor"
    ):
        return
    yield _offer(
        observation,
        source=AffordanceSource.NATIVE_OPERATION,
        semantic="accept_recruited_character",
        description=(
            "Accept the current recruited character's name and appearance through "
            "Kenshi's exact native CONFIRM control, then return to the world."
        ),
        operation_kind="confirm_character_editor",
        arguments={},
    )


def _dialogue_option_offers(observation: Observation) -> Iterable[AffordanceOffer]:
    """Offer every exact reply in the current ordered conversation surface."""

    telemetry = observation.telemetry
    if telemetry is None or observation.control_mode is not ControlMode.NATIVE_ASSISTED:
        return
    if NATIVE_DIALOGUE_OPTION_CAPABILITY not in set(telemetry.capabilities):
        return
    ui = telemetry.ui
    if (
        ui.dialogue_open is not True
        or not ui.dialogue_target_id
        or ui.dialogue_options is None
    ):
        return
    for option_index, option_text in enumerate(ui.dialogue_options):
        # Exact caption is part of the action and request. Withhold a caption
        # the strict address cannot carry rather than truncating it into a
        # different reply.
        if not option_text or len(option_text) > 500:
            continue
        yield _offer(
            observation,
            source=AffordanceSource.DIALOGUE,
            semantic=f"reply_{option_index + 1}",
            description="Choose this exact current dialogue reply.",
            operation_kind="select_dialogue_option",
            target=AffordanceTarget(
                target_id=ui.dialogue_target_id,
                label=option_text,
                kind="dialogue_option",
            ),
            arguments={
                "dialogue_target_id": ui.dialogue_target_id,
                "option_index": option_index,
                "option_text": option_text,
            },
        )


# No cap. A shop's contents are bounded and knowable, and a silent limit on
# them is not a smaller world -- it is a world the agent cannot tell apart from
# a smaller one. Truncation manufactures exactly the confusion the tri-state
# exists to prevent: it produces "not asked" wearing the face of "there is
# nothing there". Commerce is the case that makes it obvious, because an agent
# shown an arbitrary slice of a shop cannot compare prices, cannot decide what
# to sell, and cannot see that the thing it wants is even present.
#
# Measured live: the Barman's ~30 items filled a 24-offer cap in the *first*
# direction, so every offer was buying and not one sale was ever offered. The
# agent was told, in effect, that selling did not exist.
#
# What repeats is said once: goods that fill several slots are one offer with a
# number to choose. Fourteen pieces of ore were fourteen offers that read the
# same, and the agent sold one of them and lost track of the rest.


def _different_goods(section: InventorySectionView) -> list[InventorySlotItem]:
    """One slot for each kind of goods in a section, in the order they lie."""

    found: list[InventorySlotItem] = []
    for item in section.items:
        if not any(item.same_goods_as(earlier) for earlier in found):
            found.append(item)
    return found


def _item_transfer_offers(observation: Observation) -> Iterable[AffordanceOffer]:
    """Offer moving the goods in each open inventory to each other open one.

    Uncurated on purpose, in the same way orders are. Looting, buying, selling
    and giving are not four kinds of offer here; they are this offer with
    different owners. Native code owns model capacity and simplified shop
    pricing, and asks Kenshi whether anybody notices a theft. What that risks is
    said here, and is never a reason to leave the choice out.

    What a seller is wearing is left out: Kenshi refuses to sell it.

    Reach is the one exception, and it is not an exception to that principle:
    `can_reach` is Kenshi's `isWithinRangeToTrade`, not a distance rule invented
    here. An out-of-reach window refuses every move in it, so offering
    its contents is offering choices that cannot be dispatched - measured live,
    a trade window opened against a shopkeeper across town advertised three
    carried items and refused all three. Unknown reach still offers: None means
    the engine was not asked, which is silence rather than a denial.
    """

    telemetry = observation.telemetry
    if telemetry is None or observation.control_mode is not ControlMode.NATIVE_ASSISTED:
        return
    if NATIVE_TRANSFER_CAPABILITY not in set(telemetry.capabilities):
        return
    inventories = telemetry.ui.open_inventories
    if len(inventories) < 2:
        return

    for source in inventories:
        for destination in inventories:
            if destination.owner_id == source.owner_id:
                continue
            if not source.can_reach(destination):
                continue
            for section in source.sections:
                # Worn gear is offered. It is most of what a body has, and the
                # refusal that hid it was inherited from a crash that turned out
                # to be a calling convention, not equipment.
                if (
                    section.equipped
                    and source.asks_payment
                    and destination.player_owned
                    and source.theft_into(destination) is None
                ):
                    continue
                for item in _different_goods(section):
                    held = section.count_of(item)
                    if held < 1:
                        continue
                    price = source.price_of(item, going_to=destination)
                    payment = (
                        ""
                        if price is None
                        else f" {destination.owner_name!r} pays {price} cats for each "
                        f"and has {destination.money}."
                    )
                    operation_arguments: dict[str, JsonValue] = {
                        "source_owner_id": source.owner_id,
                        "destination_owner_id": destination.owner_id,
                        "section_name": section.name,
                        "slot_x": item.x,
                        "slot_y": item.y,
                        "item_name": item.item_name,
                        "unit_price": price or 0,
                    }
                    # The runtime needs section and slot coordinates to bind an
                    # exact item.  The planner does not.  Give it one opaque
                    # semantic target and retain the two engine-owned inventory
                    # identities separately in affordance-set evidence.
                    target_id = _opaque_semantic_target_id(
                        "inventory-transfer",
                        operation_arguments,
                    )
                    parameters: tuple[AffordanceParameterSpec, ...] = ()
                    if held == 1:
                        operation_arguments["quantity"] = 1
                    else:
                        parameters = (
                            AffordanceParameterSpec(
                                name="quantity",
                                kind=AffordanceParameterKind.INTEGER,
                                description=f"How many to move, up to all {held}.",
                                minimum=1,
                                maximum=held,
                            ),
                        )
                    count = f" x{held}" if held > 1 else ""
                    yield _offer(
                        observation,
                        source=AffordanceSource.INVENTORY,
                        semantic="transfer_item",
                        description=(
                            f"Move {item.item_name!r}{count} from "
                            f"{source.owner_name!r} "
                            f"({'worn, ' if section.equipped else ''}in "
                            f"{section.name!r}) to {destination.owner_name!r}."
                            + payment
                            + taking_told(item, source=source, destination=destination)
                            + stolen_told(item)
                            + selling_told(item, destination=destination)
                        ),
                        operation_kind="transfer_item",
                        target=AffordanceTarget(
                            target_id=target_id,
                            label=(
                                f"{item.item_name}{count} to {destination.owner_name}"
                            ),
                            kind="inventory_transfer",
                        ),
                        parameters=parameters,
                        arguments=operation_arguments,
                        applicable_targets=(
                            AffordanceSetTarget(
                                role="source_inventory",
                                target_id=source.owner_id,
                                kind="inventory_owner",
                            ),
                            AffordanceSetTarget(
                                role="destination_inventory",
                                target_id=destination.owner_id,
                                kind="inventory_owner",
                            ),
                        ),
                    )


def _dialogue_target_offers(observation: Observation) -> Iterable[AffordanceOffer]:
    telemetry = observation.telemetry
    if telemetry is None or observation.control_mode is not ControlMode.NATIVE_ASSISTED:
        return
    capabilities = set(telemetry.capabilities)
    required = {
        "identity.stable_handles",
        "nearby.characters",
        "nearby.roles",
    }
    if not required <= capabilities or not (
        {"control.approach_dialogue_target", "control.approach_vendor"} & capabilities
    ):
        return
    for target in observation.dialogue_target_digest():
        yield _offer(
            observation,
            source=AffordanceSource.DIALOGUE,
            semantic="approach_for_dialogue",
            description=(
                f"Approach {target['name']!r} to begin dialogue."
                + _who_will_talk(telemetry)
            ),
            operation_kind="approach_dialogue_target",
            target=AffordanceTarget(
                target_id=str(target["id"]),
                label=str(target["name"]),
                kind="character",
            ),
            arguments={"target_id": str(target["id"])},
        )


def _character_offers(observation: Observation) -> Iterable[AffordanceOffer]:
    telemetry = observation.telemetry
    if telemetry is None:
        return
    capabilities = set(telemetry.capabilities)
    selected = telemetry.primary_character()
    # Selection is native or it does not happen. There used to be a pointer
    # fallback offered whenever this was false, which meant two operations for
    # one act: one that asks Kenshi to select a character and one that clicks
    # the portrait. Coexistence like that is what the desktop subsystem exists
    # to serve, so the fallback is gone rather than kept for a mode nothing
    # live uses.
    selection_basis_ready = bool(
        observation.control_mode is ControlMode.NATIVE_ASSISTED
        and "identity.stable_handles" in capabilities
        and telemetry.primary_character_id is not None
        and telemetry.primary_character_id in telemetry.selected_character_ids
    )
    exact_selection = bool(
        selection_basis_ready and "control.select_squad_member" in capabilities
    )
    multi_selection_capable = bool(
        selection_basis_ready
        and "selection.complete" in capabilities
        and telemetry.selected_character_ids_complete
    )
    platoons_capable = bool(
        selection_basis_ready
        and "platoons.membership" in capabilities
        and "platoons.active" in capabilities
        and telemetry.platoons_complete
        and telemetry.roster_complete
    )
    clear_jobs_capable = bool(
        selection_basis_ready
        and NATIVE_CLEAR_CHARACTER_JOBS_CAPABILITY in capabilities
        and "roster.basic" in capabilities
        and "roster.work_channels" in capabilities
    )
    platoon_by_id = {platoon.id: platoon for platoon in telemetry.platoons}
    roster_iter = (
        telemetry.roster
        if (
            exact_selection
            or multi_selection_capable
            or platoons_capable
            or clear_jobs_capable
        )
        else []
    )
    for member in roster_iter:
        target = AffordanceTarget(
            target_id=member.id,
            label=member.name,
            kind="squad_member",
        )
        if clear_jobs_capable and character_has_clearable_jobs(member):
            yield _offer(
                observation,
                source=AffordanceSource.SQUAD,
                semantic="clear_jobs",
                description=(
                    f"Clear standing jobs and non-slave permanent jobs on "
                    f"{member.name!r} so retained assignments stop overriding "
                    "new movement or work orders."
                ),
                operation_kind="clear_character_jobs",
                target=target,
                arguments={"target_id": member.id},
            )
        if exact_selection and telemetry.selected_character_ids != [member.id]:
            yield _offer(
                observation,
                source=AffordanceSource.SQUAD,
                semantic="select_only",
                description=(
                    f"Replace the current selection with only {member.name!r}, "
                    "deselecting every other party member."
                ),
                operation_kind="select_squad_member_exact",
                target=target,
                arguments={"target_id": member.id},
            )
        if multi_selection_capable:
            if (
                "control.add_squad_member_to_selection" in capabilities
                and member.alive is not False
                and member.id not in telemetry.selected_character_ids
            ):
                yield _offer(
                    observation,
                    source=AffordanceSource.SQUAD,
                    semantic="add_to_selection",
                    description=(
                        f"Add {member.name!r} to the current selection without "
                        "deselecting anyone else."
                    ),
                    operation_kind="add_squad_member_to_selection",
                    target=target,
                    arguments={"target_id": member.id},
                )
            elif (
                "control.remove_squad_member_from_selection" in capabilities
                and len(telemetry.selected_character_ids) >= 2
                and member.id in telemetry.selected_character_ids
            ):
                yield _offer(
                    observation,
                    source=AffordanceSource.SQUAD,
                    semantic="remove_from_selection",
                    description=(
                        f"Remove {member.name!r} from the current "
                        "multi-character selection."
                    ),
                    operation_kind="remove_squad_member_from_selection",
                    target=target,
                    arguments={"target_id": member.id},
                )
        if (
            platoons_capable
            and member.alive is not False
            and member.platoon_id is not None
        ):
            other_platoons = [
                platoon
                for platoon in telemetry.platoons
                if platoon.id != member.platoon_id
            ]
            if (
                "control.assign_character_to_platoon" in capabilities
                and len(other_platoons) == 1
            ):
                destination = other_platoons[0]
                yield _offer(
                    observation,
                    source=AffordanceSource.SQUAD,
                    semantic="assign_to_platoon",
                    description=(
                        f"Reassign {member.name!r} into squad "
                        f"{destination.name!r} ({destination.id})."
                    ),
                    operation_kind="assign_character_to_platoon",
                    target=target,
                    arguments={
                        "target_id": member.id,
                        "destination_platoon_id": destination.id,
                    },
                )
            elif (
                "control.assign_character_to_platoon" in capabilities
                and len(other_platoons) >= 2
            ):
                choices_summary = ", ".join(
                    f"{platoon.name!r} ({platoon.id})"
                    for platoon in other_platoons
                )
                yield _offer(
                    observation,
                    source=AffordanceSource.SQUAD,
                    semantic="assign_to_platoon",
                    description=(
                        f"Reassign {member.name!r} into another existing "
                        "player squad."
                    ),
                    operation_kind="assign_character_to_platoon",
                    target=target,
                    parameters=(
                        AffordanceParameterSpec(
                            name="destination_platoon_id",
                            kind=AffordanceParameterKind.CHOICE,
                            description=f"Destination squad ID ({choices_summary}).",
                            choices=tuple(
                                platoon.id for platoon in other_platoons
                            ),
                        ),
                    ),
                    arguments={"target_id": member.id},
                )
            current_platoon = platoon_by_id.get(member.platoon_id)
            if (
                "control.split_character_to_new_platoon" in capabilities
                and current_platoon is not None
                and len(current_platoon.member_ids) >= 2
            ):
                yield _offer(
                    observation,
                    source=AffordanceSource.SQUAD,
                    semantic="split_to_new_platoon",
                    description=(
                        f"Split {member.name!r} out of squad "
                        f"{current_platoon.name!r} into a newly created squad."
                    ),
                    operation_kind="split_character_to_new_platoon",
                    target=target,
                    arguments={"target_id": member.id},
                )
    if (
        platoons_capable
        and multi_selection_capable
        and "control.select_platoon" in capabilities
    ):
        roster_by_id = {member.id: member for member in telemetry.roster}
        selected_set = set(telemetry.selected_character_ids)
        for platoon in telemetry.platoons:
            living_members = [
                roster_by_id[member_id]
                for member_id in platoon.member_ids
                if member_id in roster_by_id
                and roster_by_id[member_id].alive is not False
            ]
            if not living_members:
                continue
            living_ids = {member.id for member in living_members}
            if (
                telemetry.active_platoon_id == platoon.id
                and selected_set == living_ids
            ):
                continue
            preview = ", ".join(repr(member.name) for member in living_members[:4])
            if len(living_members) > 4:
                preview += f", +{len(living_members) - 4} more"
            yield _offer(
                observation,
                source=AffordanceSource.SQUAD,
                semantic="select_platoon",
                description=(
                    f"Switch to squad {platoon.name!r} ({platoon.id}) and "
                    f"select all {len(living_members)} living member(s) "
                    f"({preview})."
                ),
                operation_kind="select_platoon",
                target=AffordanceTarget(
                    target_id=platoon.id,
                    label=platoon.name or platoon.id,
                    kind="platoon",
                ),
                arguments={"target_id": platoon.id},
            )
    selected_members = telemetry.selected_characters()
    selected_id_set = set(telemetry.selected_character_ids)
    if (
        selected is not None
        and selected.id in selected_id_set
        and selected.position is not None
        and selected_members
        and not _immobile_selected_members(telemetry)
        and all(member.position is not None for member in selected_members)
        and "control.regroup_with_squad_member" in capabilities
    ):
        candidates = [
            member
            for member in telemetry.roster
            if member.id not in selected_id_set
            and member.alive is True
            and member.position is not None
            and any(
                sel.position is not None
                and (
                    (member.position.x - sel.position.x) ** 2
                    + (member.position.z - sel.position.z) ** 2
                    > SQUAD_REGROUP_ARRIVAL_DISTANCE**2
                )
                for sel in selected_members
            )
        ]
        if candidates:

            def reunion_distance_key(member: CharacterState) -> tuple[float, str]:
                assert selected.position is not None
                assert member.position is not None
                return (
                    (member.position.x - selected.position.x) ** 2
                    + (member.position.z - selected.position.z) ** 2,
                    member.id,
                )

            for target_member in sorted(candidates, key=reunion_distance_key):
                description = (
                    f"Reunite {selected.name!r} with separated squadmate "
                    f"{target_member.name!r}."
                    if len(selected_members) == 1
                    else f"Reunite {len(selected_members)} selected squad members "
                    f"(primary {selected.name!r}) with separated squadmate "
                    f"{target_member.name!r}."
                )
                yield _offer(
                    observation,
                    source=AffordanceSource.COMPOSITE_OPERATION,
                    semantic="reunite_squad",
                    description=description,
                    operation_kind="regroup_with_squad_member",
                    target=AffordanceTarget(
                        target_id=target_member.id,
                        label=target_member.name,
                        kind="squad_member",
                    ),
                    arguments={
                        "actor_id": selected.id,
                        "target_id": target_member.id,
                    },
                )
    selected_count = len(telemetry.selected_character_ids)
    if selected_count == 0:
        return
    if not _immobile_selected_members(telemetry):
        for character in telemetry.nearby_entities:
            if _selection_already_holds_character_order(
                telemetry, character.id, "follow_player_order"
            ):
                continue
            yield _offer(
                observation,
                source=AffordanceSource.NEARBY_CHARACTER,
                semantic="move_to" if selected_count == 1 else "move_squad_to",
                description=(
                    f"Move to nearby character {character.name!r}."
                    if selected_count == 1
                    else f"Move {selected_count} selected squad members together "
                    f"to nearby character {character.name!r}."
                ),
                operation_kind="move_to_character",
                target=AffordanceTarget(
                    target_id=character.id,
                    label=character.name,
                    kind="character",
                ),
                arguments={"target_id": character.id},
            )
    if selected is not None and selected.in_combat and telemetry.game.paused:
        yield _offer(
            observation,
            source=AffordanceSource.COMPOSITE_OPERATION,
            semantic="respond_to_immediate_threat",
            description=f"Choose a combat response for {selected.name!r}.",
            operation_kind="respond_to_immediate_threat",
            target=AffordanceTarget(
                target_id=selected.id,
                label=selected.name,
                kind="squad_member",
            ),
            parameters=(
                AffordanceParameterSpec(
                    name="strategy",
                    kind=AffordanceParameterKind.CHOICE,
                    description="Gameplay strategy for the immediate threat.",
                    choices=tuple(strategy.value for strategy in ThreatResponseStrategy),
                ),
            ),
            arguments={"actor_id": selected.id},
        )


MAP_CAPABILITIES = frozenset(
    {"control.travel_to_map_destination", "world.known_map_destinations"}
)
PLACE_CAPABILITIES = frozenset({"control.go_to_place", "world.places"})


def _map_offers(observation: Observation) -> Iterable[AffordanceOffer]:
    telemetry = observation.telemetry
    if telemetry is None:
        return
    capabilities = set(telemetry.capabilities)
    if not MAP_CAPABILITIES <= capabilities:
        return
    selected = telemetry.selected_characters()
    if not selected or _immobile_selected_members(telemetry):
        return
    selected_count = len(selected)
    for destination in telemetry.known_map_destinations:
        if not map_destination_travel_available(
            destination,
            current_location_id=telemetry.game.location_id,
            inside_town_walls=telemetry.game.inside_town_walls,
            location_authoritative="game.location.identity" in capabilities,
            whole_group_present=selected_count == 1,
        ):
            continue
        yield _offer(
            observation,
            source=AffordanceSource.MAP,
            semantic="travel" if selected_count == 1 else "travel_squad",
            description=(
                f"Travel to known map destination {destination.name!r}."
                if selected_count == 1
                else f"Travel {selected_count} selected squad members together "
                f"to known map destination {destination.name!r}."
            ),
            operation_kind="travel_to_map_destination",
            target=AffordanceTarget(
                target_id=destination.id,
                label=destination.name,
                kind="map_destination",
            ),
            arguments={"destination_id": destination.id},
        )


def _place_offers(observation: Observation) -> Iterable[AffordanceOffer]:
    if not go_to_place_is_currently_authorable(observation):
        return
    telemetry = observation.telemetry
    assert telemetry is not None
    if not PLACE_CAPABILITIES <= set(telemetry.capabilities):
        return
    selected_count = len(telemetry.selected_characters())
    who = "" if selected_count == 1 else f" with all {selected_count} selected"
    for place in places_to_go(telemetry):
        yield _offer(
            observation,
            source=AffordanceSource.PLACE,
            semantic="go_to_locked_door" if place.locked else "go_inside",
            description=(
                f"Walk up to the {place.label()}{who}; it is locked. "
                f"{place.distance:.0f} units away."
                if place.locked
                else f"Go into the {place.label()}{who}. "
                f"{place.distance:.0f} units away."
            ),
            operation_kind="go_to_place",
            target=AffordanceTarget(
                target_id=place.id,
                label=place.label(),
                kind="place",
            ),
            arguments={"place_id": place.id},
        )


def _native_and_composite_offers(
    observation: Observation,
) -> Iterable[AffordanceOffer]:
    telemetry = observation.telemetry
    if telemetry is None:
        return
    # Kenshi's exported primary, not the first selected member the exporter
    # happened to walk - the harvest binding requires the primary, so offering
    # it against anyone else manufactures a choice that cannot bind.
    selected = next(
        (
            member
            for member in telemetry.roster
            if member.id == telemetry.primary_character_id
        ),
        None,
    )

    primary_id = telemetry.primary_character_id
    if primary_id and primary_id in telemetry.selected_character_ids:
        primary = next(
            (member for member in telemetry.roster if member.id == primary_id),
            None,
        )
        if primary is not None:
            yield _offer(
                observation,
                source=AffordanceSource.NATIVE_OPERATION,
                semantic="survey_local_resources",
                description=(
                    f"Survey mineral and water resources around {primary.name!r}'s "
                    "current position. Returns a grid with each resource's peak "
                    "location, so a resource present as a discrete deposit is "
                    "located rather than averaged away to zero."
                ),
                operation_kind="survey_local_resources",
                arguments={},
            )

    if {
        NATIVE_PRODUCE_RESOURCE_CAPABILITY,
        NATIVE_RESOURCE_OPERATOR_STATE_CAPABILITY,
    }.issubset(telemetry.capabilities):
        for target in telemetry.world_targets:
            if not (
                target.kind == "natural_resource"
                and ContextActionKind.OPERATE in target.context_actions
                and target.default_task == "operate_machinery"
                and target.operator_capacity is not None
                and target.operator_capacity > 0
                and target.current_operators_complete
                and target.output_inventory_complete
            ):
                continue
            output_quantity = sum(item.quantity for item in target.output_inventory)
            # The native production command owns an absolute output threshold.
            # Offering its default threshold after stock already exists creates
            # an action that succeeds without travelling or working. Advance
            # the exact observed threshold by one so every offered selection is
            # capable of producing new output. How much fits is Kenshi's to say:
            # it differs between machines, and a full one can make nothing until
            # something is collected.
            if target.machine is not None and target.machine.output_is_full:
                continue
            minimum_output_quantity = output_quantity + 1
            occupied_slots = len(target.current_operator_ids)
            yield _offer(
                observation,
                source=AffordanceSource.NATIVE_OPERATION,
                semantic="produce_resource_output",
                description=(
                    f"Travel/path to {target.name!r} and work until "
                    f"its exact output total reaches {minimum_output_quantity}, one more "
                    f"than the observed {output_quantity}, then release "
                    f"controller-owned work ({occupied_slots}/{target.operator_capacity} "
                    f"operator slots occupied). {_machine_facts(target.machine)}"
                    "Selection and queued work do not prove "
                    f"acceptance. Output stays inside. {_COLLECTING_OUTPUT}"
                    f"{owner_told(target.owner)}"
                ),
                operation_kind="produce_resource_output",
                target=AffordanceTarget(
                    target_id=target.id,
                    label=target.name,
                    kind=target.kind,
                ),
                arguments={
                    "target_id": target.id,
                    "minimum_output_quantity": minimum_output_quantity,
                },
            )

    yield _offer(
        observation,
        source=AffordanceSource.NATIVE_OPERATION,
        semantic="move_in_direction",
        description="Move a gameplay-selected bearing and distance.",
        operation_kind="move_in_direction",
        parameters=(
            AffordanceParameterSpec(
                name="bearing_degrees",
                kind=AffordanceParameterKind.NUMBER,
                description="Clockwise gameplay bearing from north.",
                minimum=0,
                maximum=359.999,
            ),
            AffordanceParameterSpec(
                name="distance_units",
                kind=AffordanceParameterKind.NUMBER,
                description="Gameplay travel distance.",
                minimum=1,
                maximum=2000,
            ),
        ),
    )

    selected_members = telemetry.selected_characters()
    if (
        selected is not None
        and selected.id in telemetry.selected_character_ids
        and selected_members
        and all(member.indoors is True for member in selected_members)
    ):
        yield _offer(
            observation,
            source=AffordanceSource.NATIVE_OPERATION,
            semantic="exit_current_building",
            description=(
                f"Move {selected.name!r} out of the current building."
                if len(selected_members) == 1
                else f"Move {len(selected_members)} selected squad members out of "
                "the current building."
            ),
            operation_kind="exit_current_building",
            target=AffordanceTarget(
                target_id=selected.id,
                label=selected.name,
                kind="squad_member",
            ),
        )

    if (
        observation.control_mode is ControlMode.NATIVE_ASSISTED
        and "ui.visible_controls" in telemetry.capabilities
        and telemetry.ui.character_editor_open is not True
    ):
        for control in telemetry.ui.visible_controls or ():
            if (
                control.role != "button"
                or not control.enabled
                or not control.window
                or not control.widget_name
            ):
                continue
            layout_name = control.layout_widget_name
            display_label = (
                layout_name
                if control.label == control.widget_name and layout_name
                else control.label
            )
            target_label = (
                f"{control.window}: {control.section} - {display_label}"
                if control.section
                else f"{control.window}: {display_label}"
            )
            state_suffix = (
                " (currently selected)"
                if control.selected is True
                else (
                    " (currently unselected)"
                    if control.selected is False
                    else ""
                )
            )
            section_detail = f" for {control.section!r}" if control.section else ""
            yield _offer(
                observation,
                source=AffordanceSource.VISIBLE_CONTROL,
                semantic="activate_ui_control",
                description=(
                    f"Activate {display_label!r}{section_detail} in open window "
                    f"{control.window!r}{state_suffix}."
                ),
                operation_kind="activate_ui_control",
                target=AffordanceTarget(
                    target_id=control.widget_name,
                    label=target_label,
                    kind="ui_control",
                ),
                arguments={
                    "widget_name": control.widget_name,
                    "control_label": display_label,
                    "window_name": control.window,
                },
            )

@dataclass(frozen=True, slots=True)
class _SourceCompleteness:
    status: AffordanceSourceCompletenessStatus
    categories: frozenset[AffordanceWithheldCategory] = frozenset()


def _complete_source(observation: Observation) -> _SourceCompleteness:
    del observation
    return _SourceCompleteness(AffordanceSourceCompletenessStatus.COMPLETE)


def _listed_source(*complete: bool | None, unprobed: bool = False) -> _SourceCompleteness:
    """What the mod says of the lists a kind of choice is made from.

    Null means nobody looked, or the mod is too old to say. That is weaker than
    knowing a list was cut short, so it decides when both are true of one kind.
    """

    if None in complete:
        categories = {AffordanceWithheldCategory.SOURCE_UNKNOWN}
        status = AffordanceSourceCompletenessStatus.UNKNOWN
    elif unprobed or not all(complete):
        categories = {AffordanceWithheldCategory.SOURCE_TRUNCATED}
        status = AffordanceSourceCompletenessStatus.TRUNCATED
    else:
        return _SourceCompleteness(AffordanceSourceCompletenessStatus.COMPLETE)
    if unprobed:
        categories.add(AffordanceWithheldCategory.UNPROBED_TARGETS)
    return _SourceCompleteness(status, frozenset(categories))


def _reported_source(
    observation: Observation, capabilities: frozenset[str], complete: bool | None
) -> _SourceCompleteness:
    """A mod that never reports something has not said there is none of it."""

    assert observation.telemetry is not None
    reported = capabilities <= set(observation.telemetry.capabilities)
    return _listed_source(complete if reported else None)


def _map_source(observation: Observation) -> _SourceCompleteness:
    assert observation.telemetry is not None
    return _reported_source(
        observation,
        MAP_CAPABILITIES,
        observation.telemetry.known_map_destinations_complete,
    )


def _place_source(observation: Observation) -> _SourceCompleteness:
    assert observation.telemetry is not None
    return _reported_source(
        observation, PLACE_CAPABILITIES, observation.telemetry.places_complete
    )


def _dialogue_options_source(observation: Observation) -> _SourceCompleteness:
    assert observation.telemetry is not None
    ui = observation.telemetry.ui
    if ui.dialogue_open is True and ui.dialogue_options is None:
        return _SourceCompleteness(
            AffordanceSourceCompletenessStatus.UNKNOWN,
            frozenset({AffordanceWithheldCategory.SOURCE_UNKNOWN}),
        )
    invalid = bool(
        ui.dialogue_options is not None
        and any(not value or len(value) > 500 for value in ui.dialogue_options)
    )
    return _SourceCompleteness(
        AffordanceSourceCompletenessStatus.COMPLETE,
        frozenset(
            {AffordanceWithheldCategory.INVALID_SEMANTIC_VALUE}
            if invalid
            else set()
        ),
    )


def _nearby_source(observation: Observation) -> _SourceCompleteness:
    assert observation.telemetry is not None
    return _listed_source(observation.telemetry.nearby_entities_complete)


def _character_order_source(observation: Observation) -> _SourceCompleteness:
    assert observation.telemetry is not None
    telemetry = observation.telemetry
    return _listed_source(
        telemetry.nearby_entities_complete,
        telemetry.world_targets_complete,
        unprobed=any(
            entity.kind == "character" and not entity.advertised_tasks_probed
            for entity in telemetry.nearby_entities
        ),
    )


def _inventory_source(observation: Observation) -> _SourceCompleteness:
    assert observation.telemetry is not None
    return _listed_source(observation.telemetry.ui.open_inventories_complete)


def _trade_window_source(observation: Observation) -> _SourceCompleteness:
    assert observation.telemetry is not None
    telemetry = observation.telemetry
    possible_owners = (
        len(telemetry.roster)
        + len(telemetry.world_targets)
        + len(telemetry.discovered_objects)
        + len(telemetry.nearby_entities)
    )
    return _listed_source(
        telemetry.roster_complete,
        telemetry.nearby_entities_complete,
        telemetry.discovered_objects_complete,
        telemetry.world_targets_complete,
        MAX_TRADE_WINDOWS_OFFERED is None
        or possible_owners <= MAX_TRADE_WINDOWS_OFFERED,
    )


def _context_order_source(observation: Observation) -> _SourceCompleteness:
    assert observation.telemetry is not None
    telemetry = observation.telemetry
    return _listed_source(
        telemetry.nearby_entities_complete,
        telemetry.discovered_objects_complete,
        telemetry.world_targets_complete,
        unprobed=any(
            is_non_character_discovered_object(telemetry, found)
            and not found.advertised_tasks_probed
            for found in telemetry.orderable_objects()
        ),
    )


def _character_source(observation: Observation) -> _SourceCompleteness:
    assert observation.telemetry is not None
    telemetry = observation.telemetry
    return _listed_source(
        telemetry.roster_complete,
        telemetry.selected_character_ids_complete,
        telemetry.nearby_entities_complete,
        "platoons.membership" not in telemetry.capabilities
        or telemetry.platoons_complete,
    )


def _native_composite_source(observation: Observation) -> _SourceCompleteness:
    assert observation.telemetry is not None
    telemetry = observation.telemetry
    return _listed_source(
        telemetry.roster_complete,
        telemetry.selected_character_ids_complete,
        telemetry.world_targets_complete,
        "ui.visible_controls" not in telemetry.capabilities
        or telemetry.ui.visible_controls_complete,
    )
