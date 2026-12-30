"""One runtime-generated contract for every playing-model possibility.

The playing model selects an offer from the current observation.  It does not
name an executor class, restate a UI binding, or author mechanical policy.  A
source adapter owns discovery and later materializes the selected offer into a
private executor operation after re-enumerating the same source.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from pydantic import JsonValue, TypeAdapter

from .affordance_sources import (
    INTERFACE_SCOPED_OPERATION_KINDS,
    AffordanceParameterKind,
    _body_shift_offers,
    _character_editor_offers,
    _character_offers,
    _character_order_offers,
    _character_order_source,
    _character_source,
    _complete_source,
    _context_order_offers,
    _context_order_source,
    _dialogue_option_offers,
    _dialogue_options_source,
    _dialogue_target_offers,
    _interface_exit_offers,
    _inventory_source,
    _item_transfer_offers,
    _map_offers,
    _map_source,
    _native_and_composite_offers,
    _native_composite_source,
    _nearby_source,
    _operation_binding_error,
    _place_offers,
    _place_source,
    _runtime_offers,
    _SourceCompleteness,
    _trade_window_offers,
    _trade_window_source,
)
from .affordance_sources import (
    MAX_ORDERS_OFFERED_PER_PERSON as MAX_ORDERS_OFFERED_PER_PERSON,
)
from .affordance_sources import (
    MAX_TRADE_WINDOWS_OFFERED as MAX_TRADE_WINDOWS_OFFERED,
)
from .affordance_sources import (
    OPAQUE_CHARACTER_SELECTION_GAME_BINDINGS as OPAQUE_CHARACTER_SELECTION_GAME_BINDINGS,
)
from .affordance_sources import (
    SEMANTICALLY_ADAPTED_GAME_BINDINGS as SEMANTICALLY_ADAPTED_GAME_BINDINGS,
)
from .affordance_sources import (
    AffordanceOffer as AffordanceOffer,
)
from .affordance_sources import (
    AffordanceParameterSpec as AffordanceParameterSpec,
)
from .affordance_sources import (
    AffordanceSelection as AffordanceSelection,
)
from .affordance_sources import (
    OperationBindingError as OperationBindingError,
)
from .affordance_sources import (
    _offer as _offer,
)
from .affordance_sources import (
    _offer_id as _offer_id,
)
from .affordance_sources import (
    _opaque_semantic_target_id as _opaque_semantic_target_id,
)
from .core.affordance import (
    AffordanceExecution,
    AffordanceLifecycleEvent,
    AffordanceLifecycleStatus,
    AffordanceParameter,
    AffordanceReceipt,
    AffordanceSetEvent,
    AffordanceSetOffer,
    AffordanceSetParameter,
    AffordanceSource,
    AffordanceSourceCompleteness,
    AffordanceSourceCompletenessStatus,
    AffordanceWithheldCategory,
    BoundAffordance,
)
from .core.authority import AuthorizationCode
from .core.observation import Observation
from .core.operation import Action
from .core.world import WorldStateRevision
from .operation_definitions import (
    OPERATION_DEFINITIONS,
    BindingFailure,
    BoundOperation,
    OperationDefinition,
    OperationExecution,
    TerminalOwner,
    definition_for,
    operation_identity,
)


@dataclass(frozen=True, slots=True)
class AffordanceAdapter:
    """One source denominator and the operations that can realize its offers."""

    name: str
    sources: frozenset[AffordanceSource]
    operation_kinds: frozenset[str]
    denominator: str
    completeness_boundary: str
    completeness: Callable[[Observation], _SourceCompleteness]
    enumerate: Callable[[Observation], Iterable[AffordanceOffer]]

    def offers(self, observation: Observation) -> Iterable[AffordanceOffer]:
        """Every offer this adapter makes that the registry would also accept.

        Enumeration used to answer "what could be offered" while
        `OperationDefinition.is_currently_authorable` answered "what could be
        run", and nothing reconciled them. A live two-character start offered
        a resource operation on an iron deposit that could not bind,
        because the adapter never asked. Filtering here makes the two agree by
        construction rather than by coincidence, so a future adapter cannot
        quietly reintroduce the disagreement.

        Enumerate through this, not through `enumerate`, everywhere an offer is
        shown to or rebound for the planner.
        """

        for offer in self.enumerate(observation):
            definition = OPERATION_DEFINITIONS.get(offer.operation_kind)
            if definition is not None and not definition.is_currently_authorable(observation):
                continue
            yield offer

    def bind(
        self,
        selection: AffordanceSelection,
        observation: Observation,
        *,
        offer: AffordanceOffer | None = None,
    ) -> BoundOperation:
        """Re-enumerate this adapter and bind one exact current offer."""

        return _bind_adapter_selection(self, selection, observation, offer=offer)


AFFORDANCE_ADAPTERS: tuple[AffordanceAdapter, ...] = (
    AffordanceAdapter(
        name="character_editor",
        sources=frozenset({AffordanceSource.NATIVE_OPERATION}),
        operation_kinds=frozenset({"confirm_character_editor"}),
        denominator="The exact mandatory character editor, when currently open.",
        completeness_boundary=(
            "The editor is exported from Kenshi's own character-editor mode and "
            "the operation invokes only its exact CONFIRM control."
        ),
        completeness=_complete_source,
        enumerate=_character_editor_offers,
    ),
    AffordanceAdapter(
        name="dialogue_options",
        sources=frozenset({AffordanceSource.DIALOGUE}),
        operation_kinds=frozenset({"select_dialogue_option"}),
        denominator="Every exact current reply in the open dialogue's ordered option list.",
        completeness_boundary=(
            "The producer exports the complete rendered reply list. Empty captions "
            "and captions beyond the 500-character exact-address contract are withheld."
        ),
        completeness=_dialogue_options_source,
        enumerate=_dialogue_option_offers,
    ),
    AffordanceAdapter(
        name="interface_exit",
        sources=frozenset({AffordanceSource.NATIVE_OPERATION}),
        operation_kinds=frozenset({"close_active_interface"}),
        denominator="The current observed blocking interface, when one exists.",
        completeness_boundary=(
            "Native cleanup covers Prospecting, dialogue, message boxes, trade and "
            "inventory windows, and ordinary registered GUI windows."
        ),
        completeness=_complete_source,
        enumerate=_interface_exit_offers,
    ),
    AffordanceAdapter(
        name="runtime",
        sources=frozenset({AffordanceSource.RUNTIME}),
        operation_kinds=frozenset(
            {
                "noop",
                "stop",
                "consult_advisor",
                "recall_memory",
                "read_fieldbook",
                "open_topic",
                # Playback. Offered here rather than through a game binding
                # because pausing is a run-state decision, not a keystroke: the
                # agent needs to be able to start the clock it is being asked
                # to act inside.
                "pause",
                "set_speed",
                "wait",
            }
        ),
        denominator=(
            "Runtime control, playback, advisor, memory, fieldbook and guide state."
        ),
        completeness_boundary="Only choices applicable to the current run state.",
        completeness=_complete_source,
        enumerate=_runtime_offers,
    ),
    AffordanceAdapter(
        name="context_orders",
        sources=frozenset({AffordanceSource.CONTEXT_ORDER}),
        operation_kinds=frozenset({"perform_context_action", "perform_object_order"}),
        denominator=(
            "Every exact reviewed world-target/order pair and every probed "
            "non-character world-object order authorable now."
        ),
        completeness_boundary=(
            "Emits standing natural-resource operate jobs (when complete engine "
            "operator state is exported), squad-character first_aid (when not "
            "superseded by probed character orders), and every probed "
            "context-menu order Kenshi advertises on non-character discovered "
            "world objects. Unprobed or unverified context actions are withheld "
            "rather than routed through the retired pointer path."
        ),
        completeness=_context_order_source,
        enumerate=_context_order_offers,
    ),
    AffordanceAdapter(
        name="body_shift",
        sources=frozenset({AffordanceSource.NEARBY_CHARACTER}),
        operation_kinds=frozenset({"shift_into_body"}),
        denominator=(
            "Every exact current conscious, non-animal, non-hostile nearby character."
        ),
        completeness_boundary=(
            "Native-assisted stable identity and nearby-character evidence; a body "
            "outside the reported radius cannot be offered and a hostile one is "
            "deliberately withheld."
        ),
        completeness=_nearby_source,
        enumerate=_body_shift_offers,
    ),
    AffordanceAdapter(
        name="character_orders",
        sources=frozenset(
            {
                AffordanceSource.NEARBY_CHARACTER,
                AffordanceSource.SQUAD,
            }
        ),
        operation_kinds=frozenset({"perform_character_order"}),
        denominator=(
            "Every order Kenshi currently advertises on every probed nearby person or squadmate."
        ),
        completeness_boundary=(
            "Bounded by the native probe budget: the nearest few people and player squadmates "
            "are asked what they afford, and the rest report that they were not asked."
        ),
        completeness=_character_order_source,
        enumerate=_character_order_offers,
    ),
    AffordanceAdapter(
        name="item_transfers",
        sources=frozenset({AffordanceSource.INVENTORY}),
        operation_kinds=frozenset({"transfer_item"}),
        denominator=(
            "Every kind of goods in every section of every open inventory, offered "
            "into every other open inventory with how many to move."
        ),
        completeness_boundary=(
            "Uncapped across the currently exported open inventories. Native model "
            "capacity, simplified shop pricing and Kenshi's own checks for theft, "
            "stolen goods and banned goods are applied at dispatch. What a seller "
            "wears is left out, because Kenshi does not sell it."
        ),
        completeness=_inventory_source,
        enumerate=_item_transfer_offers,
    ),
    AffordanceAdapter(
        name="trade_windows",
        sources=frozenset({AffordanceSource.INVENTORY}),
        operation_kinds=frozenset({"open_trade_window"}),
        denominator=(
            "Every observed squadmate, reviewed natural resource, probed "
            "inventory/loot-container world object, or nearby entity whose exact "
            "current distance from the primary is inside the local trade-window "
            "authoring fence."
        ),
        completeness_boundary=(
            "Unknown or greater-than-30-unit distance is withheld before rendering. "
            "Uncapped and distance-sorted within each category; after a local open, "
            "Kenshi's exact trade-range predicate remains the terminal authority."
        ),
        completeness=_trade_window_source,
        enumerate=_trade_window_offers,
    ),
    AffordanceAdapter(
        name="dialogue_targets",
        sources=frozenset({AffordanceSource.DIALOGUE}),
        operation_kinds=frozenset({"approach_dialogue_target"}),
        denominator="Every exact current non-hostile character confirmed talkable.",
        completeness_boundary="Native-assisted stable identity and dialogue-role evidence.",
        completeness=_nearby_source,
        enumerate=_dialogue_target_offers,
    ),
    AffordanceAdapter(
        name="characters",
        sources=frozenset(
            {
                AffordanceSource.SQUAD,
                AffordanceSource.NEARBY_CHARACTER,
                AffordanceSource.COMPOSITE_OPERATION,
            }
        ),
        operation_kinds=frozenset(
            {
                "select_squad_member_exact",
                "add_squad_member_to_selection",
                "remove_squad_member_from_selection",
                "select_platoon",
                "assign_character_to_platoon",
                "split_character_to_new_platoon",
                "clear_character_jobs",
                "regroup_with_squad_member",
                "move_to_character",
                "respond_to_immediate_threat",
            }
        ),
        denominator="Every exact current squad member and eligible nearby character.",
        completeness_boundary=(
            "Offers require the source-specific selection, identity, geometry, and safety facts."
        ),
        completeness=_character_source,
        enumerate=_character_offers,
    ),
    AffordanceAdapter(
        name="map",
        sources=frozenset({AffordanceSource.MAP}),
        operation_kinds=frozenset({"travel_to_map_destination"}),
        denominator="Every currently known exact map destination.",
        completeness_boundary="Only destinations with authoritative current travel applicability.",
        completeness=_map_source,
        enumerate=_map_offers,
    ),
    AffordanceAdapter(
        name="places",
        sources=frozenset({AffordanceSource.PLACE}),
        operation_kinds=frozenset({"go_to_place"}),
        denominator="Every building nearby that has an inside.",
        completeness_boundary=(
            "Buildings that everybody selected is already in are left out."
        ),
        completeness=_place_source,
        enumerate=_place_offers,
    ),
    AffordanceAdapter(
        name="native_and_composite",
        sources=frozenset(
            {
                AffordanceSource.NATIVE_OPERATION,
                AffordanceSource.COMPOSITE_OPERATION,
                AffordanceSource.VISIBLE_CONTROL,
            }
        ),
        operation_kinds=frozenset(
            {
                "survey_local_resources",
                "produce_resource_output",
                "move_in_direction",
                "exit_current_building",
                "activate_ui_control",
            }
        ),
        denominator="Current state for native movement and bounded resource production.",
        completeness_boundary=(
            "Only operations with a current binder and declared runtime completion "
            "boundary. Resource production stops at observed output; transferring "
            "that output remains a separate inventory operation."
        ),
        completeness=_native_composite_source,
        enumerate=_native_and_composite_offers,
    ),
)


def affordance_operation_kinds() -> frozenset[str]:
    return frozenset(kind for adapter in AFFORDANCE_ADAPTERS for kind in adapter.operation_kinds)


def _sample_parameters(offer: AffordanceOffer) -> dict[str, JsonValue]:
    values: dict[str, JsonValue] = {}
    for spec in offer.parameters:
        if spec.choices:
            values[spec.name] = spec.choices[0]
        elif spec.minimum is not None:
            value: float | int = spec.minimum
            if spec.kind is AffordanceParameterKind.INTEGER:
                value = int(value)
            values[spec.name] = value
        elif spec.kind is AffordanceParameterKind.TEXT:
            values[spec.name] = "selected strategy"
        else:
            values[spec.name] = 1
    return values


def _operation_for(
    offer: AffordanceOffer,
    parameters: dict[str, JsonValue],
) -> Action:
    arguments: dict[str, Any] = {**offer.operation_arguments, **parameters}
    if offer.operation_kind == "move_in_direction":
        arguments.setdefault("expected_effect", "Move along the selected bearing.")
    operation: Action = TypeAdapter(Action).validate_python(
        {"kind": offer.operation_kind, **arguments}
    )
    return operation


def _offer_binds_now(offer: AffordanceOffer, observation: Observation) -> bool:
    operation = _operation_for(offer, _sample_parameters(offer))
    definition = definition_for(operation)
    if definition is None:
        raise RuntimeError(f"adapter emitted {operation.kind!r} without an operation definition")
    telemetry = observation.telemetry
    capabilities = set(telemetry.capabilities if telemetry is not None else [])
    if (
        not definition.allows_control_mode(observation.control_mode)
        or definition.missing_capabilities(capabilities)
        or not definition.is_currently_authorable(observation)
    ):
        return False
    binding = definition.bind(operation, observation)
    if isinstance(binding, BindingFailure):
        return False
    completion = definition.resolve_terminal(
        operation,
        observation,
        selected_affordance=True,
    )
    if completion.owner is TerminalOwner.STEP_CONDITIONS:
        raise RuntimeError("an offered affordance delegated completion to its caller")
    return not (completion.owner is TerminalOwner.RUNTIME_CONDITIONS and not completion.conditions)


@dataclass(frozen=True, slots=True)
class AffordanceEnumeration:
    """One immutable enumeration shared by planner projection and evidence."""

    offers: tuple[AffordanceOffer, ...]
    evidence_offers: tuple[AffordanceSetOffer, ...]
    source_completeness: tuple[AffordanceSourceCompleteness, ...]
    withheld_categories: tuple[AffordanceWithheldCategory, ...]
    authored_revision: WorldStateRevision
    identity_session_id: str | None

    def as_evidence(self, *, context_id: str) -> AffordanceSetEvent:
        return AffordanceSetEvent(
            context_id=context_id,
            authored_revision=self.authored_revision,
            identity_session_id=self.identity_session_id,
            offers=self.evidence_offers,
            source_completeness=self.source_completeness,
            withheld_categories=self.withheld_categories,
        )


def _unavailable_affordance_enumeration(
    observation: Observation,
    *,
    status: AffordanceSourceCompletenessStatus,
    category: AffordanceWithheldCategory,
) -> AffordanceEnumeration:
    sources = tuple(
        AffordanceSourceCompleteness(
            source_adapter=adapter.name,
            status=status,
            withheld_categories=(category,),
        )
        for adapter in sorted(AFFORDANCE_ADAPTERS, key=lambda item: item.name)
    )
    telemetry = observation.telemetry
    return AffordanceEnumeration(
        offers=(),
        evidence_offers=(),
        source_completeness=sources,
        withheld_categories=(category,),
        authored_revision=observation.world_revision,
        identity_session_id=(
            telemetry.identity_session_id if telemetry is not None else None
        ),
    )


def enumerate_affordance_set(
    observation: Observation,
    *,
    delivered: bool = True,
) -> AffordanceEnumeration:
    """Enumerate the one planner set and retain safe replay provenance."""

    telemetry = observation.telemetry
    if not delivered:
        return _unavailable_affordance_enumeration(
            observation,
            status=AffordanceSourceCompletenessStatus.NOT_DELIVERED,
            category=AffordanceWithheldCategory.NOT_DELIVERED,
        )
    if telemetry is None:
        return _unavailable_affordance_enumeration(
            observation,
            status=AffordanceSourceCompletenessStatus.UNKNOWN,
            category=AffordanceWithheldCategory.MISSING_TELEMETRY,
        )
    if observation.telemetry_stale:
        return _unavailable_affordance_enumeration(
            observation,
            status=AffordanceSourceCompletenessStatus.UNKNOWN,
            category=AffordanceWithheldCategory.STALE_TELEMETRY,
        )

    interface_clear = bool(
        telemetry.ui.active_screen == "world"
        and telemetry.ui.modal_open is False
        and telemetry.ui.dialogue_open is False
    )
    offers_by_id: dict[str, tuple[str, AffordanceOffer]] = {}
    categories_by_adapter: dict[str, set[AffordanceWithheldCategory]] = {}
    completeness_by_adapter: dict[str, _SourceCompleteness] = {}
    for adapter in AFFORDANCE_ADAPTERS:
        completeness_by_adapter[adapter.name] = adapter.completeness(observation)
        categories = categories_by_adapter.setdefault(
            adapter.name,
            set(completeness_by_adapter[adapter.name].categories),
        )
        for offer in adapter.enumerate(observation):
            if offer.source not in adapter.sources:
                raise RuntimeError(
                    f"adapter {adapter.name!r} emitted undeclared source "
                    f"{offer.source.value!r}"
                )
            if offer.operation_kind not in adapter.operation_kinds:
                raise RuntimeError(
                    f"adapter {adapter.name!r} emitted undeclared operation "
                    f"{offer.operation_kind!r}"
                )
            definition = OPERATION_DEFINITIONS.get(offer.operation_kind)
            if definition is not None and not definition.is_currently_authorable(observation):
                categories.add(AffordanceWithheldCategory.NOT_AUTHORABLE)
                continue
            if (
                not interface_clear
                and offer.operation_kind not in INTERFACE_SCOPED_OPERATION_KINDS
            ):
                categories.add(AffordanceWithheldCategory.INTERFACE_SCOPED)
                continue
            if not _offer_binds_now(offer, observation):
                categories.add(AffordanceWithheldCategory.NOT_BINDABLE)
                continue
            existing = offers_by_id.get(offer.affordance_id)
            if existing is None:
                offers_by_id[offer.affordance_id] = (adapter.name, offer)
                continue
            if existing != (adapter.name, offer):
                raise RuntimeError("source adapters generated a colliding affordance ID")

    ordered = tuple(offers_by_id[key] for key in sorted(offers_by_id))
    offers = tuple(offer for _, offer in ordered)
    if any(
        len(spec.choices) != len(set(spec.choices))
        for offer in offers
        for spec in offer.parameters
    ):
        raise RuntimeError("source adapter generated duplicate parameter choices")
    semantic_counts = Counter(offer.semantic for offer in offers)
    evidence_offers = tuple(
        AffordanceSetOffer(
            affordance_id=offer.affordance_id,
            operation_kind=offer.operation_kind,
            source_adapter=adapter_name,
            semantic=offer.semantic,
            selection_target_id=(
                offer.target.target_id
                if offer.target is not None and semantic_counts[offer.semantic] > 1
                else None
            ),
            semantic_parameters=tuple(
                AffordanceSetParameter(
                    name=parameter.name,
                    kind=parameter.kind.value,
                    required=parameter.required,
                    minimum=parameter.minimum,
                    maximum=parameter.maximum,
                    choices=parameter.choices,
                )
                for parameter in offer.parameters
            ),
            applicable_targets=offer.applicable_targets,
            target_id_required=semantic_counts[offer.semantic] > 1,
        )
        for adapter_name, offer in ordered
    )
    source_completeness = tuple(
        AffordanceSourceCompleteness(
            source_adapter=adapter.name,
            status=completeness_by_adapter[adapter.name].status,
            withheld_categories=tuple(sorted(categories_by_adapter[adapter.name])),
        )
        for adapter in sorted(AFFORDANCE_ADAPTERS, key=lambda item: item.name)
    )
    withheld = tuple(
        sorted(
            {
                category
                for source in source_completeness
                for category in source.withheld_categories
            }
        )
    )
    return AffordanceEnumeration(
        offers=offers,
        evidence_offers=evidence_offers,
        source_completeness=source_completeness,
        withheld_categories=withheld,
        authored_revision=observation.world_revision,
        identity_session_id=telemetry.identity_session_id,
    )


def partly_known_sources(observation: Observation) -> dict[str, str]:
    """The kinds of choice this observation does not list in full, and how.

    Without this, a list that is empty because the mod never reports it reads
    exactly like one that is empty because there is nothing there.
    """

    unknown = observation.telemetry is None or observation.telemetry_stale
    statuses = {
        adapter.name: (
            AffordanceSourceCompletenessStatus.UNKNOWN
            if unknown
            else adapter.completeness(observation).status
        )
        for adapter in sorted(AFFORDANCE_ADAPTERS, key=lambda item: item.name)
    }
    return {
        name: status.value
        for name, status in statuses.items()
        if status is not AffordanceSourceCompletenessStatus.COMPLETE
    }


def offered_affordances(observation: Observation) -> tuple[AffordanceOffer, ...]:
    """Return the exact immutable offer set from the canonical enumeration."""

    return enumerate_affordance_set(observation).offers


class AffordanceChoiceError(ValueError):
    """A named choice does not pick out exactly one current offer.

    A type rather than a message, because the planner path has to recognise this
    exact failure to retry usefully, and recognising it by substring is one
    reworded error away from silently not recognising it at all.
    """


def _strip_redundant_prebound_parameters(
    selection: AffordanceSelection,
    offer: AffordanceOffer,
    resolved_target_id: str | None,
) -> AffordanceSelection:
    if not selection.parameters:
        return selection
    names = [parameter.name for parameter in selection.parameters]
    if len(set(names)) != len(names):
        return selection
    spec_names = {spec.name for spec in offer.parameters}
    kept = []
    changed = False
    for parameter in selection.parameters:
        name = parameter.name
        value = parameter.value
        if name in spec_names:
            kept.append(parameter)
            continue
        if name == "target_id":
            if resolved_target_id is not None and value == resolved_target_id:
                changed = True
                continue
            raise AffordanceChoiceError(
                f"parameter 'target_id' ({value!r}) does not match offered "
                f"target {resolved_target_id!r}"
            )
        if (
            name in offer.operation_arguments
            and value == offer.operation_arguments[name]
        ):
            changed = True
            continue
        if (
            offer.operation_kind == "produce_resource_output"
            and name == "minimum_output_quantity"
            and value == 1
        ):
            changed = True
            continue
        kept.append(parameter)
    if not changed:
        return selection
    return selection.model_copy(
        update={"parameters": type(selection.parameters)(kept)}
    )


def _validated_parameters(
    selection: AffordanceSelection,
    offer: AffordanceOffer,
) -> dict[str, JsonValue]:
    supplied = selection.parameter_map()
    if len(supplied) != len(selection.parameters):
        raise AffordanceChoiceError("affordance parameter names must be unique")
    specs = {spec.name: spec for spec in offer.parameters}
    unknown = supplied.keys() - specs.keys()
    missing = {name for name, spec in specs.items() if spec.required} - supplied.keys()
    if unknown:
        offered_names = ", ".join(sorted(specs)) or "none"
        raise AffordanceChoiceError(
            "unknown affordance parameters: "
            + ", ".join(sorted(unknown))
            + f" (offered parameters: {offered_names})"
        )
    if missing:
        raise AffordanceChoiceError(
            "missing affordance parameters: " + ", ".join(sorted(missing))
        )
    for name, value in supplied.items():
        spec = specs[name]
        if spec.kind is AffordanceParameterKind.INTEGER:
            if isinstance(value, bool) or not isinstance(value, int):
                raise AffordanceChoiceError(f"parameter {name!r} must be an integer")
        elif spec.kind is AffordanceParameterKind.NUMBER:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise AffordanceChoiceError(f"parameter {name!r} must be numeric")
        elif spec.kind is AffordanceParameterKind.TEXT:
            if not isinstance(value, str) or not value.strip():
                raise AffordanceChoiceError(
                    f"parameter {name!r} must be non-empty text"
                )
        elif not isinstance(value, str) or value not in spec.choices:
            raise AffordanceChoiceError(
                f"parameter {name!r} must be one of {', '.join(spec.choices)}"
            )
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if spec.minimum is not None and value < spec.minimum:
                raise AffordanceChoiceError(
                    f"parameter {name!r} is below its offered minimum"
                )
            if spec.maximum is not None and value > spec.maximum:
                raise AffordanceChoiceError(
                    f"parameter {name!r} exceeds its offered maximum"
                )
    return supplied


def _execution_for(definition: OperationDefinition) -> AffordanceExecution:
    if definition.execution is OperationExecution.COMPOSITE_OPTION:
        return AffordanceExecution.COMPOSITE
    if (
        definition.execution is OperationExecution.MONITORED_OPTION
        or definition.derive_completion_conditions is not None
    ):
        return AffordanceExecution.MONITORED
    return AffordanceExecution.IMMEDIATE


def _bound_affordance(
    offer: AffordanceOffer,
    selection: AffordanceSelection,
    definition: OperationDefinition,
) -> BoundAffordance:
    return BoundAffordance(
        affordance_id=offer.affordance_id,
        source=offer.source,
        semantic=offer.semantic,
        target=offer.target,
        parameters=selection.parameters,
        execution=_execution_for(definition),
        operation_kind=offer.operation_kind,
        offered_at_telemetry_sequence=offer.offered_at_telemetry_sequence,
    )


def _bind_adapter_selection(
    adapter: AffordanceAdapter,
    selection: AffordanceSelection,
    observation: Observation,
    *,
    offer: AffordanceOffer | None = None,
) -> BoundOperation:
    telemetry = observation.telemetry
    interface_clear = bool(
        telemetry is not None
        and telemetry.ui.active_screen == "world"
        and telemetry.ui.modal_open is False
        and telemetry.ui.dialogue_open is False
    )
    wanted = offer.affordance_id if offer is not None else None
    matches = [
        offer
        for offer in adapter.offers(observation)
        if (
            offer.affordance_id == wanted
            if wanted is not None
            else (
                offer.semantic == selection.semantic
                and (offer.target.target_id if offer.target else None)
                == selection.target_id
            )
        )
        and (interface_clear or offer.operation_kind in INTERFACE_SCOPED_OPERATION_KINDS)
        and _offer_binds_now(offer, observation)
    ]
    distinct = {offer.affordance_id: offer for offer in matches}
    if len(distinct) != 1:
        raise ValueError(
            f"{len(distinct)} distinct offers match inside {adapter.name!r}; "
            "exactly one must"
        )
    offer = next(iter(distinct.values()))
    if offer.source not in adapter.sources or offer.operation_kind not in adapter.operation_kinds:
        raise RuntimeError(f"adapter {adapter.name!r} emitted an undeclared offer")
    expected_target_id = offer.target.target_id if offer.target else None
    if selection.target_id != expected_target_id:
        raise ValueError("selection target does not match the exact offered target")
    normalized_selection = _strip_redundant_prebound_parameters(
        selection,
        offer,
        expected_target_id,
    )
    parameters = _validated_parameters(normalized_selection, offer)
    operation = _operation_for(offer, parameters)
    definition = definition_for(operation)
    if definition is None:
        raise RuntimeError(f"operation {operation.kind!r} has no definition")
    binding = definition.bind(operation, observation)
    if isinstance(binding, BindingFailure):
        raise ValueError(f"affordance no longer binds: {binding.reason}")
    affordance = _bound_affordance(offer, normalized_selection, definition)
    return BoundOperation(
        definition=definition,
        operation=operation,
        binding=binding,
        affordance=affordance,
        based_on_revision=observation.world_revision,
        identity=operation_identity(definition, operation, binding, affordance, observation),
    )


def resolve_selection(
    selection: AffordanceSelection,
    observation: Observation,
) -> AffordanceOffer:
    """Find the one current offer a named choice refers to.

    Names, not handles. A refusal here says what was asked for, what is
    available under that name, and which field would disambiguate - because the
    caller that gets this wrong is usually a model that cannot see why, and
    "absent" on its own taught it nothing.
    """

    offers = offered_affordances(observation)
    candidates = [offer for offer in offers if offer.semantic == selection.semantic]
    if not candidates:
        available = sorted({offer.semantic for offer in offers})
        raise AffordanceChoiceError(
            f"no current choice is named {selection.semantic!r}; "
            f"{len(offers)} are offered"
            + (f", named: {', '.join(available[:12])}" if available else "")
        )

    if selection.target_id is not None:
        narrowed = [
            offer
            for offer in candidates
            if offer.target is not None and offer.target.target_id == selection.target_id
        ]
        if not narrowed:
            targets = sorted(
                (
                    f"{offer.target.target_id} ({offer.target.label})"
                    if offer.target.label and offer.target.label != offer.target.target_id
                    else offer.target.target_id
                )
                for offer in candidates
                if offer.target is not None
            )
            raise AffordanceChoiceError(
                f"{selection.semantic!r} is offered, but not on {selection.target_id!r}"
                + (f"; current targets: {', '.join(targets[:6])}" if targets else "")
            )
        candidates = narrowed

    if len(candidates) == 1:
        return candidates[0]
    if not candidates:
        raise AffordanceChoiceError(
            f"no current choice matches {selection.describe()}"
        )
    kinds = sorted({offer.operation_kind for offer in candidates})
    # Two offers sharing a name and a target is an affordance-naming problem,
    # not something a caller can disambiguate: there is no third field to reach
    # for now that the handle is gone. Say so plainly rather than inventing one.
    raise AffordanceChoiceError(
        f"{selection.describe()} matches {len(candidates)} current choices "
        f"({', '.join(kinds)}); these need distinguishable names"
    )


def bind_affordance(
    selection: AffordanceSelection,
    observation: Observation,
) -> BoundOperation:
    """Route a selection back to its issuing adapter for exact current binding."""

    resolved = resolve_selection(selection, observation)
    resolved_target_id = resolved.target.target_id if resolved.target else None
    # `target_id` is only a planner-side disambiguator. Once semantic resolution
    # has proved there is exactly one current offer, carry the runtime-owned
    # exact identity into the issuing adapter instead of asking that adapter to
    # compare the intentionally omitted planner field with its source target.
    canonical_selection = selection.model_copy(
        update={"target_id": resolved_target_id}
    )
    # Deduplicate before counting. An id is derived from what a choice *is*, so
    # a repeated identical offer is the same choice seen twice, not ambiguity: a
    # trade window holding ten identically-labelled cells emits ten identical
    # identical offers. `offered_affordances` already collapses them, so the
    # planner sees one and picks it correctly; this raw walk must agree.
    matches = {
        adapter.name: adapter
        for adapter in AFFORDANCE_ADAPTERS
        for offer in adapter.offers(observation)
        if offer.affordance_id == resolved.affordance_id
    }
    if len(matches) != 1:
        # `resolve_selection` already refused anything it could not place, and it
        # resolves against the same adapters, so reaching here means two adapters
        # claim one offer id. That is a registry inconsistency rather than a bad
        # choice, and saying so keeps it from being read as the caller's fault.
        raise RuntimeError(
            f"{len(matches)} adapters claim affordance {resolved.affordance_id!r} "
            f"({', '.join(sorted(matches))}); exactly one must issue it"
        )
    return next(iter(matches.values())).bind(
        canonical_selection,
        observation,
        offer=resolved,
    )


def bound_affordance(bound: BoundOperation) -> BoundAffordance:
    """Return the planner record retained by an already-bound operation."""

    if bound.affordance is None:
        raise ValueError("Runtime-internal operation has no planner affordance.")
    return bound.affordance


def _rebind_affordance_operation(
    operation: Action,
    affordance: BoundAffordance,
    observation: Observation,
) -> BoundOperation:
    """Re-enumerate the issuing adapter and bind the exact planned operation.

    The retained affordance is provenance, not durable authority. Rebuilding
    its original selection forces execution back through the source adapter's
    current denominator and rejects any operation drift before a handler runs.
    """

    adapters = [
        adapter
        for adapter in AFFORDANCE_ADAPTERS
        if affordance.source in adapter.sources
        and affordance.operation_kind in adapter.operation_kinds
    ]
    if len(adapters) != 1:
        raise RuntimeError("affordance provenance does not identify one source adapter")
    adapter = adapters[0]
    target_id = affordance.target.target_id if affordance.target else None
    # Keyed, not appended. This is the third walk over raw adapter output to
    # count what it finds, and the third to mistake a repeated identical offer
    # for two different ones - a shop window with ten identically labelled cells
    # emits one choice ten times, and counting them called it ambiguous.
    rebounds: dict[str, BoundOperation] = {}
    for offer in adapter.offers(observation):
        current_target_id = offer.target.target_id if offer.target else None
        if (
            offer.source is not affordance.source
            or offer.semantic != affordance.semantic
            or offer.operation_kind != affordance.operation_kind
            or current_target_id != target_id
            or not _offer_binds_now(offer, observation)
        ):
            continue
        selection = AffordanceSelection(
            semantic=offer.semantic,
            target_id=current_target_id,
            parameters=affordance.parameters,
        )
        try:
            candidate = adapter.bind(selection, observation)
        except ValueError:
            continue
        if candidate.operation == operation:
            rebounds[offer.affordance_id] = candidate
    if not rebounds:
        raise OperationBindingError(
            "Affordance is absent from the current observation.",
            code=AuthorizationCode.BINDING_ABSENT,
        )
    if len(rebounds) > 1:
        raise OperationBindingError(
            f"Affordance is ambiguous in the current observation: "
            f"{len(rebounds)} distinct offers match "
            f"({', '.join(sorted(rebounds))}).",
            code=AuthorizationCode.BINDING_AMBIGUOUS,
        )
    rebound = next(iter(rebounds.values()))
    return BoundOperation(
        definition=rebound.definition,
        operation=rebound.operation,
        binding=rebound.binding,
        affordance=affordance,
        based_on_revision=rebound.based_on_revision,
        identity=operation_identity(
            rebound.definition,
            rebound.operation,
            rebound.binding,
            affordance,
            observation,
        ),
    )


@dataclass(frozen=True, slots=True)
class OperationBindingAuthority:
    """The sole fresh-binding implementation for executable operations."""

    def bind(
        self,
        operation: Action,
        observation: Observation,
        *,
        affordance: BoundAffordance | None,
    ) -> BoundOperation:
        """Bind planner provenance or explicit runtime authority to current state."""

        if affordance is not None:
            return _rebind_affordance_operation(operation, affordance, observation)
        definition = definition_for(operation)
        if definition is None:
            raise OperationBindingError(
                f"Operation {operation.kind!r} has no definition.",
                code=AuthorizationCode.BINDING_ABSENT,
            )
        binding = definition.bind(operation, observation)
        if isinstance(binding, BindingFailure):
            raise _operation_binding_error(
                f"Runtime operation no longer binds: {binding.reason}"
            )
        return BoundOperation(
            definition=definition,
            operation=operation,
            binding=binding,
            affordance=None,
            based_on_revision=observation.world_revision,
            identity=operation_identity(definition, operation, binding, None, observation),
        )

    def rebind(
        self,
        bound: BoundOperation,
        observation: Observation,
    ) -> BoundOperation:
        """Resolve one already-selected operation against a fresh observation."""

        return self.bind(
            bound.operation,
            observation,
            affordance=bound.affordance,
        )


OPERATION_BINDING_AUTHORITY = OperationBindingAuthority()


def bind_runtime_operation(
    operation: Action,
    observation: Observation,
    *,
    affordance: BoundAffordance | None,
) -> BoundOperation:
    """Bind through the process-wide operation binding authority."""

    return OPERATION_BINDING_AUTHORITY.bind(
        operation,
        observation,
        affordance=affordance,
    )


def terminal_affordance_receipt(
    affordance: BoundAffordance,
    *,
    status: AffordanceLifecycleStatus,
    message: str,
    telemetry_sequence: int | None,
    execution_started: bool,
    monitoring_started: bool,
) -> AffordanceReceipt:
    """Close one bound affordance without inventing lifecycle phases."""

    if monitoring_started and not execution_started:
        raise ValueError("affordance monitoring cannot start before execution")
    if monitoring_started and affordance.execution is AffordanceExecution.IMMEDIATE:
        raise ValueError("an immediate affordance cannot enter monitoring")

    lifecycle = [
        AffordanceLifecycleEvent(
            status=AffordanceLifecycleStatus.OFFERED,
            telemetry_sequence=affordance.offered_at_telemetry_sequence,
            detail="The source adapter offered this exact semantic choice.",
        ),
        AffordanceLifecycleEvent(
            status=AffordanceLifecycleStatus.BOUND,
            telemetry_sequence=affordance.offered_at_telemetry_sequence,
            detail="Runtime rebound the selection to its current exact source target.",
        ),
    ]
    if execution_started:
        lifecycle.append(
            AffordanceLifecycleEvent(
                status=AffordanceLifecycleStatus.EXECUTING,
                telemetry_sequence=telemetry_sequence,
                detail="Runtime began executing the selected affordance.",
            )
        )
    if monitoring_started:
        lifecycle.append(
            AffordanceLifecycleEvent(
                status=AffordanceLifecycleStatus.MONITORING,
                telemetry_sequence=telemetry_sequence,
                detail="Runtime monitored source-specific completion and cleanup.",
            )
        )
    lifecycle.append(
        AffordanceLifecycleEvent(
            status=status,
            telemetry_sequence=telemetry_sequence,
            detail=message,
        )
    )
    return AffordanceReceipt(
        affordance=affordance,
        status=status,
        lifecycle=lifecycle,
        message=message,
    )


def selection_for(
    offer: AffordanceOffer,
    **parameters: JsonValue,
) -> AffordanceSelection:
    """Construct an exact selection for deterministic planners and tests."""

    return AffordanceSelection(
        semantic=offer.semantic,
        target_id=offer.target.target_id if offer.target else None,
        parameters=[
            AffordanceParameter(name=name, value=value) for name, value in parameters.items()
        ],
    )
