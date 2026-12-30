"""Whole-denominator invariants for the unified affordance contract."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

import kenshi_agent.affordances as affordance_module
from kenshi_agent.affordances import (
    AFFORDANCE_ADAPTERS,
    OPERATION_BINDING_AUTHORITY,
    AffordanceSelection,
    AffordanceSource,
    bind_affordance,
    bound_affordance,
    offered_affordances,
    selection_for,
    terminal_affordance_receipt,
)
from kenshi_agent.core.affordance import AffordanceLifecycleStatus
from kenshi_agent.core.observation import Observation
from kenshi_agent.core.operation import (
    ControlMode,
    OpenTradeWindowAction,
    PerformObjectOrderAction,
)
from kenshi_agent.core.telemetry import (
    AdvertisedTask,
    CharacterState,
    ContextActionKind,
    DiscoveredObject,
    Disposition,
    GameState,
    KnownMapDestination,
    MachineInput,
    MachineProduction,
    MachineState,
    NearbyEntity,
    NormalizedPointerBounds,
    PlatoonState,
    ResourceOutputItem,
    TelemetrySnapshot,
    UIState,
    Vec3,
    WorldTarget,
)
from kenshi_agent.core.world import WorldStateRevision
from kenshi_agent.operation_binders import (
    BoundNamedTarget,
    bind_perform_object_order,
    perform_object_order_is_currently_authorable,
)
from kenshi_agent.operation_definitions import (
    APPROACH_DIALOGUE_TARGET_DEFINITION,
    OPEN_TRADE_WINDOW_DEFINITION,
    BindingFailure,
    BoundActor,
    BoundOperation,
    TerminalOwner,
)
from kenshi_agent.planner_context import (
    planner_affordance_digest,
    render_planner_payload,
)


def _bounds(row: int) -> NormalizedPointerBounds:
    y = row / 20
    return NormalizedPointerBounds(min_x=0.1, max_x=0.3, min_y=y, max_y=y + 0.03)


def _observation(
    *,
    capabilities: list[str],
    ui: UIState | None = None,
    roster: list[CharacterState] | None = None,
    primary_character_id: str | None = None,
    selected_character_ids: list[str] | None = None,
    nearby: list[NearbyEntity] | None = None,
    targets: list[WorldTarget] | None = None,
    stale: bool = False,
    active_shop_trader_count: int = 0,
    money: int | None = None,
    platoons: list[PlatoonState] | None = None,
    platoons_complete: bool = False,
    active_platoon_id: str | None = None,
) -> Observation:
    effective_ui = ui or UIState()
    effective_ui = effective_ui.model_copy(
        update={
            "active_screen": effective_ui.active_screen or "world",
            "modal_open": (
                effective_ui.modal_open
                if effective_ui.modal_open is not None
                else False
            ),
            "dialogue_open": (
                effective_ui.dialogue_open
                if effective_ui.dialogue_open is not None
                else False
            ),
        }
    )
    return Observation(
        run_id="affordance-test",
        step_index=1,
        mode="live",
        control_mode=ControlMode.NATIVE_ASSISTED,
        world_revision=WorldStateRevision(telemetry_sequence=41, capability_epoch=2),
        telemetry=TelemetrySnapshot(
            sequence=41,
            identity_session_id="session-affordance-test",
            capabilities=capabilities,
            game=GameState(
                loaded=True,
                paused=True,
                speed_multiplier=1.0,
                money=money,
            ),
            ui=effective_ui,
            roster=roster or [],
            platoons=platoons or [],
            roster_complete=True,
            selected_character_ids_complete=True,
            platoons_complete=platoons_complete,
            active_platoon_id=active_platoon_id,
            primary_character_id=primary_character_id,
            selected_character_ids=selected_character_ids or [],
            nearby_entities=nearby or [],
            world_targets=targets or [],
            active_shop_trader_count=active_shop_trader_count,
        ),
        telemetry_stale=stale,
        telemetry_age_seconds=0.1,
    )


def test_character_adapter_exposes_every_separated_squad_reunion() -> None:
    bark = CharacterState(
        id="entity-bark",
        name="Bark",
        alive=True,
        conscious=True,
        down=False,
        position=Vec3(x=0, y=0, z=0),
    )
    plant = CharacterState(
        id="entity-plant",
        name="Plant",
        alive=True,
        position=Vec3(x=80, y=0, z=0),
    )
    ruka = CharacterState(
        id="entity-ruka",
        name="Ruka",
        alive=True,
        position=Vec3(x=300, y=0, z=0),
    )
    observation = _observation(
        capabilities=[
            "control.regroup_with_squad_member",
            "game.pause",
            "game.speed",
            "identity.stable_handles",
            "roster.basic",
            "roster.health",
        ],
        roster=[bark, ruka, plant],
        primary_character_id=bark.id,
        selected_character_ids=[bark.id],
        ui=UIState(
            active_screen="world",
        ),
    )

    offers = [
        offer
        for offer in offered_affordances(observation)
        if offer.operation_kind == "regroup_with_squad_member"
    ]

    assert len(offers) == 2
    assert {offer.semantic for offer in offers} == {"reunite_squad"}
    by_target = {
        offer.target.target_id: offer
        for offer in offers
        if offer.target is not None
    }
    assert set(by_target) == {plant.id, ruka.id}
    assert by_target[plant.id].operation_arguments == {
        "actor_id": bark.id,
        "target_id": plant.id,
    }
    assert by_target[ruka.id].operation_arguments == {
        "actor_id": bark.id,
        "target_id": ruka.id,
    }


def test_blocking_dialogue_and_modal_offer_one_native_return_to_world() -> None:
    observation = _observation(
        capabilities=["control.close_active_interface", "ui.dialogue"],
        ui=UIState(
            active_screen="dialogue",
            modal_open=True,
            dialogue_open=True,
            dialogue_target_id="entity-hobbs",
            dialogue_options=["Who are you?", "Goodbye."],
        ),
    )

    offers = [
        offer
        for offer in offered_affordances(observation)
        if offer.operation_kind == "close_active_interface"
    ]

    assert len(offers) == 1
    assert offers[0].semantic == "return_to_world"
    bound = bind_affordance(selection_for(offers[0]), observation)
    assert bound.definition.kind == "close_active_interface"


def test_character_editor_offers_exact_accept_and_withholds_generic_close() -> None:
    observation = _observation(
        capabilities=[
            "control.confirm_character_editor",
            "control.close_active_interface",
        ],
        ui=UIState(
            active_screen="character_editor",
            modal_open=True,
            character_editor_open=True,
            dialogue_open=False,
        ),
    )

    offers = list(offered_affordances(observation))
    editor_offers = [
        offer for offer in offers if offer.operation_kind == "confirm_character_editor"
    ]

    assert len(editor_offers) == 1
    assert editor_offers[0].semantic == "accept_recruited_character"
    assert not [offer for offer in offers if offer.operation_kind == "close_active_interface"]
    bound = bind_affordance(selection_for(editor_offers[0]), observation)
    assert isinstance(bound, BoundOperation)
    assert bound.operation.kind == "confirm_character_editor"
    assert bound.binding.resolved_label == "CONFIRM"


def test_open_dialogue_offers_every_exact_reply_and_native_exit() -> None:
    target_id = "entity-mercenary-captain"
    option_texts = [
        "1. I'm looking to hire some bodyguards",
        "2. I need some mercenaries to guard my outpost",
        "3. Nevermind",
    ]
    observation = _observation(
        capabilities=[
            "control.close_active_interface",
            "control.select_dialogue_option",
            "ui.dialogue",
            "ui.dialogue.options",
            "ui.dialogue.target",
        ],
        ui=UIState(
            active_screen="dialogue",
            modal_open=True,
            dialogue_open=True,
            dialogue_target_id=target_id,
            dialogue_options=option_texts,
        ),
    )

    offers = offered_affordances(observation)
    replies = [offer for offer in offers if offer.operation_kind == "select_dialogue_option"]

    assert [offer.semantic for offer in sorted(replies, key=lambda offer: offer.semantic)] == [
        "reply_1",
        "reply_2",
        "reply_3",
    ]
    assert {offer.target.label for offer in replies if offer.target is not None} == set(
        option_texts
    )
    assert sum(offer.operation_kind == "close_active_interface" for offer in offers) == 1
    first = next(offer for offer in replies if offer.semantic == "reply_1")
    bound = bind_affordance(selection_for(first), observation)
    assert bound.operation.kind == "select_dialogue_option"
    assert bound.operation.dialogue_target_id == target_id
    assert bound.operation.option_index == 0
    assert bound.operation.option_text == option_texts[0]

    changed = observation.model_copy(
        update={
            "telemetry": observation.telemetry.model_copy(
                update={
                    "ui": observation.telemetry.ui.model_copy(
                        update={"dialogue_options": list(reversed(option_texts))}
                    )
                }
            )
        }
    )
    rebound = bound.definition.bind(bound.operation, changed)
    assert isinstance(rebound, BindingFailure)
    assert "exact offered caption" in rebound.reason


def test_rendered_prospecting_window_offers_native_return_to_world() -> None:
    observation = _observation(
        capabilities=["control.close_active_interface", "ui.prospecting"],
        ui=UIState(
            active_screen="world",
            modal_open=False,
            dialogue_open=False,
            prospecting_window_open=True,
        ),
    )

    offers = [
        offer
        for offer in offered_affordances(observation)
        if offer.operation_kind == "close_active_interface"
    ]

    assert len(offers) == 1
    bound = bind_affordance(selection_for(offers[0]), observation)
    assert bound.definition.kind == "close_active_interface"


def test_character_adapter_prefers_exact_native_selection_over_portrait_geometry() -> None:
    bark = CharacterState(id="entity-bark", name="Bark")
    plant = CharacterState(id="entity-plant", name="Plant")
    observation = _observation(
        capabilities=[
            "control.select_squad_member",
            "identity.stable_handles",
            "roster.basic",
        ],
        roster=[bark, plant],
        primary_character_id=bark.id,
        selected_character_ids=[bark.id],
        ui=UIState(
            active_screen="world",
            dialogue_open=False,
            modal_open=False,
            visible_controls=[],
        ),
    )

    offer = next(
        offer
        for offer in offered_affordances(observation)
        if offer.semantic == "select_only"
    )

    assert offer.operation_kind == "select_squad_member_exact"
    assert offer.target is not None
    assert offer.target.target_id == plant.id


def test_character_adapter_retains_exact_native_selection_from_a_group() -> None:
    bark = CharacterState(id="entity-bark", name="Bark")
    plant = CharacterState(id="entity-plant", name="Plant")
    observation = _observation(
        capabilities=[
            "control.select_squad_member",
            "identity.stable_handles",
            "roster.basic",
        ],
        roster=[bark, plant],
        primary_character_id=bark.id,
        selected_character_ids=[bark.id, plant.id],
        ui=UIState(
            active_screen="world",
            dialogue_open=False,
            modal_open=False,
            visible_controls=[],
        ),
    )

    offers = [
        offer
        for offer in offered_affordances(observation)
        if offer.semantic == "select_only"
    ]

    assert len(offers) == 2
    assert {
        offer.operation_kind for offer in offers
    } == {"select_squad_member_exact"}
    assert {
        offer.target.target_id
        for offer in offers
        if offer.target is not None
    } == {bark.id, plant.id}


def test_group_selection_can_issue_broadcast_orders_and_still_narrow() -> None:
    bark = CharacterState(id="entity-bark", name="Bark")
    plant = CharacterState(id="entity-plant", name="Plant")
    resource = WorldTarget(
        id="resource-copper",
        name="Copper Resource",
        kind="natural_resource",
        position=Vec3(x=10, y=0, z=20),
        distance=25,
        context_actions=[ContextActionKind.OPERATE],
        default_task="operate_machinery",
        operator_capacity=1,
        current_operator_ids=[bark.id],
        current_operators_complete=True,
        output_inventory_complete=True,
    )
    observation = _observation(
        capabilities=[
            "control.perform_context_action",
            "control.produce_resource_output",
            "control.select_squad_member",
            "game.pause",
            "game.speed",
            "identity.stable_handles",
            "roster.basic",
            "world.context_targets",
            "world.resource_operators",
        ],
        roster=[bark, plant],
        targets=[resource],
        primary_character_id=bark.id,
        selected_character_ids=[bark.id, plant.id],
        ui=UIState(
            active_screen="world",
            dialogue_open=False,
            modal_open=False,
        ),
    )

    offers = offered_affordances(observation)
    operation_kinds = {offer.operation_kind for offer in offers}

    # Narrowing the selection stays available; it is no longer the only thing a
    # group can do. Both standing background mining (`perform_context_action`)
    # and single-cycle monitored mining (`produce_resource_output`) are offered.
    assert "select_squad_member_exact" in operation_kinds
    assert "perform_context_action" in operation_kinds
    assert "produce_resource_output" in operation_kinds
    resource_descriptions = "\n".join(
        offer.description
        for offer in offers
        if offer.operation_kind
        == "produce_resource_output"
    )
    assert "1/1 operator slots occupied" in resource_descriptions
    assert bark.id not in resource_descriptions
    assert plant.id not in resource_descriptions
    assert "do not prove acceptance" in resource_descriptions


def test_resource_offer_descriptions_bound_complete_long_operator_sets() -> None:
    first_id = f"entity-{'a' * 180}"
    second_id = f"entity-{'b' * 180}"
    first = CharacterState(id=first_id, name="First")
    second = CharacterState(id=second_id, name="Second")
    resource = WorldTarget(
        id="resource-copper",
        name="Copper Resource",
        kind="natural_resource",
        position=Vec3(x=10, y=0, z=20),
        distance=25,
        context_actions=[ContextActionKind.OPERATE],
        default_task="operate_machinery",
        operator_capacity=2,
        current_operator_ids=[first.id, second.id],
        current_operators_complete=True,
        output_inventory_complete=True,
    )
    observation = _observation(
        capabilities=[
            "control.perform_context_action",
            "control.produce_resource_output",
            "game.pause",
            "game.speed",
            "identity.stable_handles",
            "world.context_targets",
            "world.resource_operators",
        ],
        roster=[first, second],
        targets=[resource],
        primary_character_id=first.id,
        selected_character_ids=[first.id, second.id],
    )

    resource_offers = [
        offer
        for offer in offered_affordances(observation)
        if offer.operation_kind
        in {"perform_context_action", "produce_resource_output"}
    ]

    assert {offer.operation_kind for offer in resource_offers} == {
        "perform_context_action",
        "produce_resource_output",
    }
    assert all(len(offer.description) <= 500 for offer in resource_offers)
    assert all("2/2 operator slots occupied" in offer.description for offer in resource_offers)
    assert all(first.id not in offer.description for offer in resource_offers)
    assert all(second.id not in offer.description for offer in resource_offers)


def test_resource_offer_produces_one_more_than_exact_observed_output() -> None:
    actor = CharacterState(id="entity-bark", name="Bark")
    resource = WorldTarget(
        id="resource-copper",
        name="Copper Resource",
        kind="natural_resource",
        position=Vec3(x=10, y=0, z=20),
        distance=1850,
        context_actions=[ContextActionKind.OPERATE],
        default_task="operate_machinery",
        operator_capacity=2,
        current_operator_ids=[],
        current_operators_complete=True,
        output_inventory=[
            ResourceOutputItem(name="Copper", quantity=1, item_type=4)
        ],
        output_inventory_complete=True,
    )
    observation = _observation(
        capabilities=[
            "control.produce_resource_output",
            "game.pause",
            "game.speed",
            "identity.stable_handles",
            "world.context_targets",
            "world.resource_operators",
        ],
        roster=[actor],
        targets=[resource],
        primary_character_id=actor.id,
        selected_character_ids=[actor.id],
        ui=UIState(
            active_screen="world",
            dialogue_open=False,
            modal_open=False,
        ),
    )

    offers = [
        offer
        for offer in offered_affordances(observation)
        if offer.operation_kind == "produce_resource_output"
    ]

    assert len(offers) == 1
    assert offers[0].operation_arguments == {
        "target_id": resource.id,
        "minimum_output_quantity": 2,
    }
    assert "Travel/path to 'Copper Resource' and work until" in offers[0].description
    assert "reaches 2, one more than the observed 1" in offers[0].description
    bound = bind_affordance(selection_for(offers[0]), observation)
    assert bound.operation.minimum_output_quantity == 2
    planner_offer = next(
        offer
        for offer in planner_affordance_digest(observation)
        if offer["semantic"] == "produce_resource_output"
    )
    assert planner_offer["target_id_required"] is False
    assert planner_offer["target"] == {
        "target_id": None,
        "label": resource.name,
        "kind": resource.kind,
    }
    semantic_only = bind_affordance(
        AffordanceSelection(semantic="produce_resource_output"),
        observation,
    )
    assert semantic_only.operation.target_id == resource.id
    assert semantic_only.operation.minimum_output_quantity == 2


def test_planner_requires_exact_target_only_when_a_semantic_is_ambiguous() -> None:
    actor = CharacterState(id="entity-bark", name="Bark")
    copper = WorldTarget(
        id="resource-copper",
        name="Copper Resource",
        kind="natural_resource",
        position=Vec3(x=10, y=0, z=20),
        distance=25,
        context_actions=[ContextActionKind.OPERATE],
        default_task="operate_machinery",
        operator_capacity=2,
        current_operator_ids=[],
        current_operators_complete=True,
        output_inventory_complete=True,
    )
    iron = copper.model_copy(
        update={
            "id": "resource-iron",
            "name": "Iron Resource",
            "distance": 40,
        }
    )
    observation = _observation(
        capabilities=[
            "control.produce_resource_output",
            "game.pause",
            "game.speed",
            "identity.stable_handles",
            "world.context_targets",
            "world.resource_operators",
        ],
        roster=[actor],
        targets=[copper, iron],
        primary_character_id=actor.id,
        selected_character_ids=[actor.id],
        ui=UIState(
            active_screen="world",
            dialogue_open=False,
            modal_open=False,
        ),
    )

    planner_offers = [
        offer
        for offer in planner_affordance_digest(observation)
        if offer["semantic"] == "produce_resource_output"
    ]

    assert len(planner_offers) == 2
    assert all(offer["target_id_required"] is True for offer in planner_offers)
    assert {
        offer["target"]["target_id"]
        for offer in planner_offers
        if isinstance(offer["target"], dict)
    } == {copper.id, iron.id}
    with pytest.raises(ValueError, match="matches 2 current choices"):
        bind_affordance(
            AffordanceSelection(semantic="produce_resource_output"),
            observation,
        )


def _machine(
    *,
    quantity: int,
    capacity: int | None,
    full: bool,
    state: str = "normal",
    inputs: list[MachineInput] | None = None,
    power_wanted: float = 0.0,
) -> MachineState:
    return MachineState(
        function="natural_mine",
        needs_operating=True,
        needs_work_now=True,
        operator_capacity=3,
        current_operators_complete=True,
        power_wanted=power_wanted,
        power_on=False,
        has_power=False,
        production=MachineProduction(
            state=state,  # type: ignore[arg-type]
            output_item="Raw Iron",
            output_quantity=quantity,
            output_capacity=capacity,
            output_full=full,
            output_empty=quantity == 0,
            inputs_empty=any(item.amount == 0 for item in inputs or []),
            inputs=inputs or [],
        ),
    )


def _iron_deposit_observation(
    machine: MachineState,
    name: str = "Iron Resource",
) -> Observation:
    actor = CharacterState(id="entity-bark", name="Bark")
    assert machine.production is not None
    quantity = machine.production.output_quantity
    deposit = WorldTarget(
        id="resource-iron",
        name=name,
        kind="natural_resource",
        position=Vec3(x=10, y=0, z=20),
        distance=45,
        context_actions=[ContextActionKind.OPERATE],
        default_task="operate_machinery",
        operator_capacity=3,
        current_operators_complete=True,
        output_inventory=[
            ResourceOutputItem(name="Raw Iron", quantity=quantity, item_type=4)
        ],
        output_inventory_complete=True,
        machine=machine,
    )
    observation = _observation(
        capabilities=[
            "control.perform_context_action",
            "control.perform_object_order",
            "control.produce_resource_output",
            "game.pause",
            "game.speed",
            "identity.stable_handles",
            "world.context_targets",
            "world.resource_operators",
        ],
        roster=[actor],
        targets=[deposit],
        primary_character_id=actor.id,
        selected_character_ids=[actor.id],
        ui=UIState(active_screen="world", dialogue_open=False, modal_open=False),
    )
    assert observation.telemetry is not None
    observation.telemetry.discovered_objects.append(
        DiscoveredObject(
            id=deposit.id,
            name=deposit.name,
            category="BUILDING",
            distance=45,
            advertised_tasks=[
                AdvertisedTask(value=1, name="LOOT_TARGET", source="menu")
            ],
            machine=machine,
        )
    )
    return observation


def _offer_text(observation: Observation, semantic: str) -> str:
    [offer] = [
        offer
        for offer in offered_affordances(observation)
        if offer.semantic == semantic
    ]
    return offer.description


def test_a_full_deposit_says_so_and_how_to_empty_it() -> None:
    # The live failure of 2026-12-29: five raw iron already in the deposit, and
    # the agent sent people to work it three times without being told.
    observation = _iron_deposit_observation(
        _machine(quantity=5, capacity=5, full=True)
    )

    operate = _offer_text(observation, "operate")
    assert "FULL (5/5 Raw Iron)" in operate
    assert "loot_target" in operate and "transfer_item" in operate
    collect = _offer_text(observation, "loot_target")
    assert "how a machine's output is collected" in collect
    assert "FULL (5/5 Raw Iron)" in collect


def test_a_deposit_with_room_does_not_claim_to_be_full() -> None:
    observation = _iron_deposit_observation(
        _machine(quantity=2, capacity=5, full=False)
    )

    operate = _offer_text(observation, "operate")
    assert "FULL" not in operate
    assert "Output holds 2/5 Raw Iron" in operate


def test_production_continues_past_five_when_kenshi_allows_more() -> None:
    observation = _iron_deposit_observation(
        _machine(quantity=7, capacity=20, full=False)
    )

    [offer] = [
        offer
        for offer in offered_affordances(observation)
        if offer.operation_kind == "produce_resource_output"
    ]
    assert offer.operation_arguments["minimum_output_quantity"] == 8


def test_machine_wording_fits_an_offer_whatever_kenshi_reports() -> None:
    inputs = [
        MachineInput(item=f"{index} " + "x" * 190, amount=123.456, capacity=9999)
        for index in range(63)
    ]
    # The empty input is what has stopped it, so it must survive the shortening.
    inputs.append(MachineInput(item="Water", amount=0, capacity=4))
    machine = _machine(
        quantity=99999,
        capacity=99999,
        full=True,
        state="impossible",
        inputs=inputs,
        power_wanted=5.0,
    )
    observation = _iron_deposit_observation(machine, name="N" * 200)

    for semantic in ("operate", "loot_target"):
        text = _offer_text(observation, semantic)
        assert "Water 0/4" in text and "61 more" in text
        assert "no power" in text


def test_a_machine_without_inputs_is_never_called_short_of_them() -> None:
    # `starved` is the first value of Kenshi's enumeration, so an untouched
    # deposit may report it.
    empty = _machine(quantity=0, capacity=5, full=False, state="starved")
    assert "lack of inputs" not in empty.summary()

    hungry = _machine(
        quantity=0,
        capacity=5,
        full=False,
        state="starved",
        inputs=[MachineInput(item="Raw Iron", amount=0, capacity=10)],
    )
    assert "lack of inputs" in hungry.summary()


def test_a_furnace_just_supplied_is_not_called_short_of_inputs() -> None:
    # Kenshi keeps its recorded `starved` until the machine next updates, which
    # never happens in a paused game.
    supplied = _machine(
        quantity=0,
        capacity=5,
        full=False,
        state="starved",
        inputs=[MachineInput(item="Raw Iron", amount=10, capacity=10)],
    )
    assert "lack" not in supplied.summary()
    run_dry = _machine(
        quantity=0,
        capacity=5,
        full=False,
        state="normal",
        inputs=[MachineInput(item="Raw Iron", amount=0, capacity=10)],
    )
    assert "lack of inputs" in run_dry.summary()


def _far_deposit_observation(machine: MachineState) -> Observation:
    """A deposit beyond the object scan, which only `world_targets` lists."""

    observation = _iron_deposit_observation(machine)
    assert observation.telemetry is not None
    [listed] = observation.telemetry.discovered_objects
    observation.telemetry.discovered_objects.clear()
    [deposit] = observation.telemetry.world_targets
    deposit.distance = 1822
    deposit.advertised_tasks = [
        *listed.advertised_tasks,
        AdvertisedTask(value=2, name="OPERATE_MACHINERY", source="menu"),
    ]
    deposit.advertised_tasks_probed = True
    return observation


def test_a_far_full_deposit_can_be_emptied_not_only_worked() -> None:
    observation = _far_deposit_observation(
        _machine(quantity=5, capacity=5, full=True)
    )

    collect = _offer_text(observation, "loot_target")
    assert "FULL (5/5 Raw Iron)" in collect
    assert "1822 away" in collect
    # Working it is offered once, not again under Kenshi's own name for it.
    orders = [
        offer.semantic
        for offer in offered_affordances(observation)
        if offer.target is not None and offer.target.target_id == "resource-iron"
    ]
    assert sorted(orders) == ["loot_target", "operate"]


def test_an_order_offered_on_a_far_deposit_can_be_issued() -> None:
    observation = _far_deposit_observation(
        _machine(quantity=5, capacity=5, full=True)
    )
    assert perform_object_order_is_currently_authorable(observation)
    order = PerformObjectOrderAction(target_id="resource-iron", order="loot_target")
    bound = bind_perform_object_order(order, observation)
    assert isinstance(bound, BoundNamedTarget)
    assert bound.target_id == "resource-iron"

    assert observation.telemetry is not None
    observation.telemetry.world_targets[0].advertised_tasks_probed = False
    refused = bind_perform_object_order(order, observation)
    assert isinstance(refused, BindingFailure)
    assert "not probed" in refused.reason


def test_a_full_deposit_is_not_told_about_an_order_it_withholds() -> None:
    full = _iron_deposit_observation(_machine(quantity=5, capacity=5, full=True))
    assert "produce_resource_output" not in _offer_text(full, "operate")
    room = _iron_deposit_observation(_machine(quantity=2, capacity=5, full=False))
    assert "produce_resource_output" in _offer_text(room, "operate")


def test_looting_a_chest_is_not_called_collecting_a_machines_output() -> None:
    chest = _machine(quantity=0, capacity=None, full=False).model_copy(
        update={"function": "general_storage", "production": None}
    )
    observation = _iron_deposit_observation(
        _machine(quantity=5, capacity=5, full=True)
    )
    assert observation.telemetry is not None
    observation.telemetry.discovered_objects[-1].machine = chest

    assert "output" not in _offer_text(observation, "loot_target")


def test_the_planner_reads_each_machine_once() -> None:
    observation = _iron_deposit_observation(
        _machine(quantity=5, capacity=5, full=True)
    )
    assert observation.telemetry is not None
    observation.telemetry.discovered_objects.append(
        DiscoveredObject(id="sword", name="Sword", category="ITEM", distance=3)
    )

    telemetry = json.loads(render_planner_payload(observation))["telemetry"]

    [deposit] = telemetry["world_targets"]
    assert deposit["machine"]["production"]["output_full"] is True
    assert [found["id"] for found in telemetry["discovered_objects"]] == [
        "resource-iron",
        "sword",
    ]
    assert all("machine" not in found for found in telemetry["discovered_objects"])


def test_a_machine_nobody_lists_elsewhere_keeps_its_reading() -> None:
    observation = _iron_deposit_observation(
        _machine(quantity=5, capacity=5, full=True)
    )
    assert observation.telemetry is not None
    observation.telemetry.world_targets.clear()

    telemetry = json.loads(render_planner_payload(observation))["telemetry"]

    [deposit] = telemetry["discovered_objects"]
    assert deposit["machine"]["production"]["output_full"] is True


def test_resource_production_is_withheld_while_exact_output_is_full() -> None:
    actor = CharacterState(id="entity-bark", name="Bark")
    full_resource = WorldTarget(
        id="resource-copper",
        name="Copper Resource",
        kind="natural_resource",
        position=Vec3(x=10, y=0, z=20),
        distance=25,
        context_actions=[ContextActionKind.OPERATE],
        default_task="operate_machinery",
        operator_capacity=2,
        current_operator_ids=[],
        current_operators_complete=True,
        output_inventory=[
            ResourceOutputItem(name="Copper", quantity=5, item_type=4)
        ],
        output_inventory_complete=True,
        machine=_machine(quantity=5, capacity=5, full=True),
    )
    observation = _observation(
        capabilities=[
            "control.produce_resource_output",
            "game.pause",
            "game.speed",
            "identity.stable_handles",
            "world.context_targets",
            "world.resource_operators",
        ],
        roster=[actor],
        targets=[full_resource],
        primary_character_id=actor.id,
        selected_character_ids=[actor.id],
        ui=UIState(
            active_screen="world",
            dialogue_open=False,
            modal_open=False,
        ),
    )

    assert not any(
        offer.operation_kind == "produce_resource_output"
        for offer in offered_affordances(observation)
    )


def test_resource_operations_are_withheld_without_complete_engine_state() -> None:
    actor = CharacterState(id="entity-bark", name="Bark")
    incomplete = WorldTarget(
        id="resource-copper",
        name="Copper Resource",
        kind="natural_resource",
        position=Vec3(x=10, y=0, z=20),
        distance=25,
        context_actions=[ContextActionKind.OPERATE],
        default_task="operate_machinery",
        operator_capacity=1,
        current_operator_ids=[actor.id],
        current_operators_complete=False,
        output_inventory_complete=False,
    )
    observation = _observation(
        capabilities=[
            "control.perform_context_action",
            "control.produce_resource_output",
            "game.pause",
            "game.speed",
            "identity.stable_handles",
            "world.context_targets",
            "world.resource_operators",
        ],
        roster=[actor],
        targets=[incomplete],
        primary_character_id=actor.id,
        selected_character_ids=[actor.id],
    )

    operation_kinds = {
        offer.operation_kind for offer in offered_affordances(observation)
    }
    assert "perform_context_action" not in operation_kinds
    assert "produce_resource_output" not in operation_kinds


def test_resource_production_is_withheld_without_native_speed_control() -> None:
    actor = CharacterState(id="entity-bark", name="Bark")
    resource = WorldTarget(
        id="resource-copper",
        name="Copper Resource",
        kind="natural_resource",
        position=Vec3(x=10, y=0, z=20),
        distance=25,
        context_actions=[ContextActionKind.OPERATE],
        default_task="operate_machinery",
        operator_capacity=1,
        current_operator_ids=[],
        current_operators_complete=True,
        output_inventory_complete=True,
    )
    observation = _observation(
        capabilities=[
            "control.produce_resource_output",
            "game.pause",
            "identity.stable_handles",
            "world.context_targets",
            "world.resource_operators",
        ],
        roster=[actor],
        targets=[resource],
        primary_character_id=actor.id,
        selected_character_ids=[actor.id],
    )

    assert not any(
        offer.operation_kind == "produce_resource_output"
        for offer in offered_affordances(observation)
    )


def test_resource_output_and_inventory_pair_are_both_offered() -> None:
    actor = CharacterState(
        id="entity-bark",
        name="Bark",
        alive=True,
        conscious=True,
        down=False,
    )
    resource = WorldTarget(
        id="resource-copper",
        name="Copper Resource",
        kind="natural_resource",
        position=Vec3(x=10, y=0, z=20),
        distance=25,
        context_actions=[ContextActionKind.OPERATE],
        default_task="operate_machinery",
        operator_capacity=1,
        current_operator_ids=[],
        current_operators_complete=True,
        output_inventory_complete=True,
    )
    observation = _observation(
        capabilities=[
            "control.open_trade_window",
            "control.produce_resource_output",
            "game.pause",
            "game.speed",
            "identity.stable_handles",
            "world.context_targets",
            "world.resource_operators",
        ],
        roster=[actor],
        nearby=[
            NearbyEntity(id=f"entity-nearby-{index:02d}", name=f"Nearby {index}")
            for index in range(12)
        ],
        targets=[resource],
        primary_character_id=actor.id,
        selected_character_ids=[actor.id],
        ui=UIState(
            active_screen="world",
            dialogue_open=False,
            modal_open=False,
        ),
    )

    offers = offered_affordances(observation)
    resource_offers = [
        offer
        for offer in offers
        if offer.target is not None and offer.target.target_id == resource.id
    ]

    assert {
        (offer.semantic, offer.operation_kind) for offer in resource_offers
    } == {
        ("produce_resource_output", "produce_resource_output"),
        ("open_trade_window", "open_trade_window"),
    }


def test_trade_window_requires_local_distance_while_approach_remains_available() -> None:
    actor = CharacterState(
        id="entity-bark",
        name="Bark",
        position=Vec3(x=0, y=0, z=0),
    )
    far_vendor = NearbyEntity(
        id="entity-barman",
        name="Barman",
        kind="character",
        is_animal=False,
        has_vendor_list=True,
        is_squad_leader=True,
        has_dialogue=True,
        conscious=True,
        disposition=Disposition.NEUTRAL,
        distance=120,
        position=Vec3(x=120, y=0, z=0),
    )
    observation = _observation(
        capabilities=[
            "control.approach_dialogue_target",
            "control.open_trade_window",
            "game.pause",
            "identity.stable_handles",
            "nearby.characters",
            "nearby.roles",
        ],
        roster=[actor],
        nearby=[far_vendor],
        primary_character_id=actor.id,
        selected_character_ids=[actor.id],
    )

    far_offers = offered_affordances(observation)
    assert not [offer for offer in far_offers if offer.operation_kind == "open_trade_window"]
    assert [offer for offer in far_offers if offer.operation_kind == "approach_dialogue_target"]
    far_binding = OPEN_TRADE_WINDOW_DEFINITION.bind(
        OpenTradeWindowAction(
            first_owner_id=actor.id,
            second_owner_id=far_vendor.id,
        ),
        observation,
    )
    assert isinstance(far_binding, BindingFailure)
    assert "outside" in far_binding.reason

    near = observation.model_copy(
        update={
            "telemetry": observation.telemetry.model_copy(
                update={
                    "nearby_entities": [
                        far_vendor.model_copy(
                            update={
                                "distance": 20,
                                "position": Vec3(x=20, y=0, z=0),
                            }
                        )
                    ]
                }
            )
        }
    )
    near_offers = [
        offer
        for offer in offered_affordances(near)
        if offer.operation_kind == "open_trade_window"
    ]
    assert len(near_offers) == 1
    assert near_offers[0].target is not None
    assert near_offers[0].target.target_id == far_vendor.id
    near_binding = OPEN_TRADE_WINDOW_DEFINITION.bind(
        OpenTradeWindowAction(
            first_owner_id=actor.id,
            second_owner_id=far_vendor.id,
        ),
        near,
    )
    assert not isinstance(near_binding, BindingFailure)


def test_runtime_wait_offer_exposes_live_safe_bounds() -> None:
    observation = _observation(
        capabilities=["game.pause", "game.speed"],
        ui=UIState(active_screen="world", dialogue_open=False, modal_open=False),
    )
    assert observation.telemetry is not None
    observation = observation.model_copy(
        update={
            "telemetry": observation.telemetry.model_copy(
                update={"game": GameState(loaded=True, paused=False, speed_multiplier=1.0)}
            )
        }
    )

    waits = [
        offer for offer in offered_affordances(observation) if offer.operation_kind == "wait"
    ]
    speeds = [
        offer
        for offer in offered_affordances(observation)
        if offer.operation_kind == "set_speed"
    ]
    assert len(waits) == 1
    assert len(waits[0].parameters) == 1
    assert waits[0].parameters[0].minimum == 0
    assert waits[0].parameters[0].maximum == 60
    assert len(speeds) == 1
    assert speeds[0].semantic == "set_playback_speed"
    assert len(speeds[0].parameters) == 1
    assert speeds[0].parameters[0].minimum == 1
    assert speeds[0].parameters[0].maximum == 3
    assert "3x" in speeds[0].description
    assert "5x" in speeds[0].description


def test_reviewed_first_aid_context_order_uses_the_generic_native_route() -> None:
    healer = CharacterState(id="squad-healer", name="Plant")
    target = WorldTarget(
        id="squad-injured",
        name="Bark",
        kind="squad_character",
        position=Vec3(x=1, y=0, z=2),
        distance=3,
        context_actions=[ContextActionKind("first_aid")],
        default_task="first_aid",
    )
    observation = _observation(
        capabilities=[
            "control.perform_context_action",
            "world.context_targets",
            "game.pause",
            "identity.stable_handles",
        ],
        primary_character_id=healer.id,
        selected_character_ids=[healer.id],
        ui=UIState(
            active_screen="world",
            dialogue_open=False,
            modal_open=False,
        ),
        roster=[healer, CharacterState(id="squad-injured", name="Bark")],
        targets=[target],
    )

    offer = next(
        offer
        for offer in offered_affordances(observation)
        if offer.target is not None and offer.target.target_id == target.id
    )

    assert offer.semantic == "first_aid"
    assert offer.operation_kind == "perform_context_action"


def test_map_adapter_offers_every_currently_travelable_exact_destination() -> None:
    actor = CharacterState(
        id="actor-1",
        name="Bark",
        alive=True,
        conscious=True,
        down=False,
    )
    observation = _observation(
        capabilities=[
            "control.travel_to_map_destination",
            "game.location.identity",
            "game.pause",
            "game.speed",
            "identity.stable_handles",
            "roster.health",
            "world.known_map_destinations",
        ],
        roster=[actor],
        primary_character_id=actor.id,
        selected_character_ids=[actor.id],
        ui=UIState(
        ),
    )
    assert observation.telemetry is not None
    observation.telemetry.game = observation.telemetry.game.model_copy(
        update={
            "location_id": "current-town",
            "location_name": "Current Town",
            "inside_town_walls": True,
        }
    )
    observation.telemetry.known_map_destinations = [
        KnownMapDestination(
            id="current-town",
            name="Current Town",
            distance=1000,
            has_gates=True,
        ),
        KnownMapDestination(
            id="destination-1",
            name="Squin",
            distance=9000,
            has_gates=True,
        ),
        KnownMapDestination(
            id="destination-2",
            name="The Hub",
            distance=12000,
            has_gates=False,
        ),
    ]

    assert {
        offer.target.target_id
        for offer in offered_affordances(observation)
        if offer.source is AffordanceSource.MAP and offer.target is not None
    } == {"destination-1", "destination-2"}


def test_exact_current_offer_is_the_only_action_language() -> None:
    actor = CharacterState(id="actor-1", name="Bark")
    target = NearbyEntity(
        id="person-1",
        name="Wanderer",
        is_animal=False,
        has_dialogue=True,
        disposition=Disposition.FRIENDLY,
        distance=15,
    )
    observation = _observation(
        capabilities=[
            "control.approach_dialogue_target",
            "identity.stable_handles",
            "nearby.characters",
            "nearby.roles",
        ],
        roster=[actor],
        primary_character_id=actor.id,
        selected_character_ids=[actor.id],
        ui=UIState(
            active_screen="world",
            modal_open=False,
            dialogue_open=False,
        ),
        nearby=[target],
    )
    offer = next(
        offer
        for offer in offered_affordances(observation)
        if offer.operation_kind == "approach_dialogue_target"
    )
    selection = selection_for(offer)
    bound = bind_affordance(selection, observation)
    assert isinstance(bound, BoundOperation)
    assert bound.definition is APPROACH_DIALOGUE_TARGET_DEFINITION
    assert isinstance(bound.binding, BoundActor)
    assert bound.binding.source_revision == observation.world_revision
    assert bound.based_on_revision == observation.world_revision
    assert bound.operation.kind == "approach_dialogue_target"
    assert bound.operation.target_id == target.id
    assert (
        OPERATION_BINDING_AUTHORITY.rebind(bound, observation)
        == bound
    )

    assert observation.telemetry is not None
    later_revision = observation.world_revision.model_copy(
        update={"telemetry_sequence": observation.telemetry.sequence + 1}
    )
    later_current = observation.model_copy(
        update={
            "world_revision": later_revision,
            "telemetry": observation.telemetry.model_copy(
                update={"sequence": observation.telemetry.sequence + 1}
            ),
        }
    )
    rebound = OPERATION_BINDING_AUTHORITY.rebind(bound, later_current)
    assert rebound.affordance == bound.affordance
    assert rebound.based_on_revision == later_revision
    assert rebound.binding.source_revision == later_revision

    with pytest.raises(ValueError, match="is offered, but not on"):
        bind_affordance(
            selection.model_copy(update={"target_id": "person-invented"}),
            observation,
        )

    later = observation.model_copy(
        update={"telemetry_stale": True, "telemetry_age_seconds": 9.0}
    )
    with pytest.raises(ValueError, match="no current choice is named"):
        bind_affordance(selection, later)


def test_planner_projection_excludes_runtime_mechanics() -> None:
    selected = CharacterState(
        id="actor-1",
        name="Bark",
        alive=True,
        conscious=True,
        down=False,
        blood=100,
        in_combat=True,
        position=Vec3(x=0, y=0, z=0),
    )
    observation = _observation(
        capabilities=[
            "control.respond_to_immediate_threat",
            "control.move_in_direction",
            "game.pause",
            "game.speed",
            "nearby.visible_entities",
            "roster.health",
        ],
        roster=[selected],
        nearby=[
            NearbyEntity(
                id="hostile-1",
                name="Hungry Bandit",
                is_animal=False,
                disposition=Disposition.HOSTILE,
                distance=10,
                visible=True,
                position=Vec3(x=10, y=0, z=0),
            )
        ],
        primary_character_id=selected.id,
        selected_character_ids=[selected.id],
        ui=UIState(
        ),
    )
    offer = next(
        offer
        for offer in offered_affordances(observation)
        if offer.semantic == "respond_to_immediate_threat"
    )
    digest = offer.planner_digest()
    assert set(digest) == {
        "affordance_id",
        "semantic",
        "source",
        "description",
        "target",
        "parameters",
    }
    assert "policy" not in digest
    assert "operation_kind" not in digest
    assert "operation_arguments" not in digest

    bound = bind_affordance(selection_for(offer, strategy="withdraw"), observation)
    assert bound.operation.kind == "respond_to_immediate_threat"
    assert bound.operation.strategy.value == "withdraw"
    with pytest.raises(ValueError, match="must be one of"):
        bind_affordance(selection_for(offer, strategy="panic"), observation)


def test_stale_or_absent_telemetry_has_no_affordance_surface() -> None:
    stale = _observation(capabilities=[], stale=True)
    absent = Observation(run_id="absent", step_index=0, mode="live")
    assert offered_affordances(stale) == ()
    assert offered_affordances(absent) == ()


def test_every_adapter_closes_with_the_same_runtime_owned_lifecycle() -> None:
    observation = _observation(
        capabilities=["camera.position", "game.pause", "game.speed"]
    )
    offers = offered_affordances(observation)
    assert offers

    for offer in offers:
        required = {
            spec.name: (
                int(spec.minimum or 1)
                if spec.kind.value == "integer"
                else float(spec.minimum or 1)
                if spec.kind.value == "number"
                else spec.choices[0]
                if spec.choices
                else "runtime-owned"
            )
            for spec in offer.parameters
            if spec.required
        }
        materialized = bind_affordance(selection_for(offer, **required), observation)
        completion = materialized.definition.resolve_terminal(
            materialized.operation,
            observation,
            selected_affordance=True,
        )
        assert completion.owner is not TerminalOwner.STEP_CONDITIONS
        assert (
            completion.owner is not TerminalOwner.RUNTIME_CONDITIONS
            or completion.conditions
        )
        receipt = terminal_affordance_receipt(
            bound_affordance(materialized),
            status=AffordanceLifecycleStatus.SUCCEEDED,
            message="Runtime verified completion and cleanup.",
            telemetry_sequence=42,
            execution_started=True,
            monitoring_started=(
                bound_affordance(materialized).execution.value
                in {"monitored", "composite"}
            ),
        )
        statuses = [event.status for event in receipt.lifecycle]
        assert statuses[:3] == [
            AffordanceLifecycleStatus.OFFERED,
            AffordanceLifecycleStatus.BOUND,
            AffordanceLifecycleStatus.EXECUTING,
        ]
        assert statuses[-1] is AffordanceLifecycleStatus.SUCCEEDED
        assert receipt.affordance.source is offer.source
        assert receipt.affordance.operation_kind == materialized.operation.kind

    with pytest.raises(ValueError, match="status must be terminal"):
        terminal_affordance_receipt(
            bound_affordance(materialized),
            status=AffordanceLifecycleStatus.OFFERED,
            message="An offered affordance is not a terminal receipt.",
            telemetry_sequence=42,
            execution_started=False,
            monitoring_started=False,
        )


def test_rejected_before_dispatch_receipt_does_not_invent_execution() -> None:
    observation = _observation(
        capabilities=["camera.position", "game.pause", "game.speed"]
    )
    offer = next(iter(offered_affordances(observation)))
    materialized = bind_affordance(selection_for(offer), observation)

    receipt = terminal_affordance_receipt(
        bound_affordance(materialized),
        status=AffordanceLifecycleStatus.REJECTED,
        message="A precondition failed before dispatch.",
        telemetry_sequence=42,
        execution_started=False,
        monitoring_started=False,
    )

    assert [event.status for event in receipt.lifecycle] == [
        AffordanceLifecycleStatus.OFFERED,
        AffordanceLifecycleStatus.BOUND,
        AffordanceLifecycleStatus.REJECTED,
    ]


def test_adapter_declarations_guard_every_emitted_offer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observation = _observation(capabilities=[])
    runtime_adapter = next(
        adapter for adapter in AFFORDANCE_ADAPTERS if adapter.name == "runtime"
    )
    monkeypatch.setattr(
        affordance_module,
        "AFFORDANCE_ADAPTERS",
        (replace(runtime_adapter, operation_kinds=frozenset()),),
    )

    with pytest.raises(RuntimeError, match="emitted undeclared operation"):
        offered_affordances(observation)


def test_open_window_ui_controls_are_projected_and_authorable_when_enabled() -> None:
    import json

    from kenshi_agent.core.telemetry import NormalizedPointerBounds, VisibleUIControl
    from kenshi_agent.planner_context import render_planner_payload

    bounds = NormalizedPointerBounds(min_x=0.4, min_y=0.3, max_x=0.6, max_y=0.7)
    observation = _observation(
        capabilities=["ui.visible_controls", "control.close_active_interface"],
        ui=UIState(
            active_screen="message_box",
            modal_open=True,
            visible_controls=[
                VisibleUIControl(
                    label="Pay Bounty",
                    role="text",
                    bounds=bounds,
                    widget_name="0,000,000,0A1,3DE,D10_CaptionTextBox",
                    window="Pay Bounty",
                ),
                VisibleUIControl(
                    label="0/1",
                    role="text",
                    bounds=bounds,
                    widget_name="0,000,000,0A1,3DE,D10_CharacterCountTextBox",
                    window="Pay Bounty",
                ),
                VisibleUIControl(
                    label="Ruka",
                    role="text",
                    bounds=bounds,
                    widget_name="0,000,000,0D5,3E1,230_NameTextBox",
                    window="Pay Bounty",
                    section="Ruka (c.2,000)",
                ),
                VisibleUIControl(
                    label="0,000,000,0D5,3E1,230_CheckBox",
                    role="button",
                    bounds=bounds,
                    widget_name="0,000,000,0D5,3E1,230_CheckBox",
                    window="Pay Bounty",
                    section="Ruka (c.2,000)",
                    enabled=True,
                    selected=False,
                ),
                VisibleUIControl(
                    label="CONFIRM",
                    role="button",
                    bounds=bounds,
                    widget_name="0,000,000,0A1,3DE,D10_ConfirmButton",
                    window="Pay Bounty",
                    enabled=False,
                ),
                VisibleUIControl(
                    label="CANCEL",
                    role="button",
                    bounds=bounds,
                    widget_name="0,000,000,0A1,3DE,D10_CancelButton",
                    window="Pay Bounty",
                    enabled=True,
                ),
            ],
        ),
    )

    projected = json.loads(render_planner_payload(observation))
    assert projected["telemetry"]["ui"]["visible_controls"] == []
    assert projected["telemetry"]["ui"]["open_windows"] == [
        {
            "window": "Pay Bounty",
            "texts": ["0/1", "Ruka (c.2,000): Ruka"],
            "controls": [
                {
                    "control": "CheckBox",
                    "section": "Ruka (c.2,000)",
                    "enabled": True,
                    "selected": False,
                },
                {
                    "control": "ConfirmButton",
                    "label": "CONFIRM",
                    "enabled": False,
                },
                {
                    "control": "CancelButton",
                    "label": "CANCEL",
                    "enabled": True,
                },
            ],
        }
    ]

    offers = offered_affordances(observation)
    ui_offers = [
        offer
        for offer in offers
        if offer.operation_kind == "activate_ui_control"
    ]
    assert [offer.target.target_id for offer in ui_offers if offer.target] == [
        "0,000,000,0D5,3E1,230_CheckBox",
        "0,000,000,0A1,3DE,D10_CancelButton",
    ]
    assert "Ruka (c.2,000)" in ui_offers[0].description

    bound_checkbox = bind_affordance(selection_for(ui_offers[0]), observation)
    assert bound_checkbox.operation.kind == "activate_ui_control"
    assert bound_checkbox.operation.widget_name == "0,000,000,0D5,3E1,230_CheckBox"
    assert bound_checkbox.operation.window_name == "Pay Bounty"



def test_squad_platoon_and_multiselection_affordances_cover_reunion_and_multi_squad_cases() -> None:
    caps = [
        "control.select_squad_member",
        "control.add_squad_member_to_selection",
        "control.remove_squad_member_from_selection",
        "control.select_platoon",
        "control.assign_character_to_platoon",
        "control.split_character_to_new_platoon",
        "identity.stable_handles",
        "roster.basic",
        "selection.complete",
        "platoons.membership",
        "platoons.active",
    ]
    zill = CharacterState(id="char-zill", name="Zill", platoon_id="platoon-0", alive=True)
    slowline = CharacterState(
        id="char-slowline", name="Slowline", platoon_id="platoon-0", alive=True
    )
    ruka = CharacterState(id="char-ruka", name="Ruka", platoon_id="platoon-1", alive=True)
    platoons_two = [
        PlatoonState(id="platoon-0", name="Nameless_0", member_ids=["char-zill", "char-slowline"]),
        PlatoonState(id="platoon-1", name="Nameless_1", member_ids=["char-ruka"]),
    ]

    obs = _observation(
        capabilities=caps,
        roster=[zill, slowline, ruka],
        platoons=platoons_two,
        platoons_complete=True,
        active_platoon_id="platoon-0",
        primary_character_id="char-zill",
        selected_character_ids=["char-zill"],
    )
    offers = offered_affordances(obs)
    by_sem_target = {
        (offer.semantic, offer.target.target_id if offer.target else None): offer
        for offer in offers
    }

    assert ("add_to_selection", "char-slowline") in by_sem_target
    assert ("add_to_selection", "char-ruka") in by_sem_target
    assert ("add_to_selection", "char-zill") not in by_sem_target
    assert not [offer for offer in offers if offer.semantic == "remove_from_selection"]

    # Active platoon-0 only has Zill selected (Slowline unselected), so both platoons offer select.
    assert ("select_platoon", "platoon-0") in by_sem_target
    assert ("select_platoon", "platoon-1") in by_sem_target

    # Two platoons -> zero-parameter direct reassignment for all three living members.
    ruka_assign = by_sem_target[("assign_to_platoon", "char-ruka")]
    assert ruka_assign.parameters == ()
    bound_assign = bind_affordance(selection_for(ruka_assign), obs)
    assert bound_assign.operation.kind == "assign_character_to_platoon"
    assert bound_assign.operation.target_id == "char-ruka"
    assert bound_assign.operation.destination_platoon_id == "platoon-0"

    # Split is offered for multi-member platoon-0, withheld for solo Ruka in platoon-1.
    assert ("split_to_new_platoon", "char-zill") in by_sem_target
    assert ("split_to_new_platoon", "char-slowline") in by_sem_target
    assert ("split_to_new_platoon", "char-ruka") not in by_sem_target
    bound_split = bind_affordance(
        selection_for(by_sem_target[("split_to_new_platoon", "char-slowline")]),
        obs,
    )
    assert bound_split.operation.kind == "split_character_to_new_platoon"
    assert bound_split.operation.target_id == "char-slowline"

    bound_add = bind_affordance(
        selection_for(by_sem_target[("add_to_selection", "char-ruka")]),
        obs,
    )
    assert bound_add.operation.kind == "add_squad_member_to_selection"
    assert bound_add.operation.target_id == "char-ruka"

    bound_platoon = bind_affordance(
        selection_for(by_sem_target[("select_platoon", "platoon-0")]),
        obs,
    )
    assert bound_platoon.operation.kind == "select_platoon"
    assert bound_platoon.operation.target_id == "platoon-0"

    # Once all living members of active platoon-0 are selected, select_platoon is withheld for it
    # and remove_from_selection becomes available for both selected members.
    multi_obs = _observation(
        capabilities=caps,
        roster=[zill, slowline, ruka],
        platoons=platoons_two,
        platoons_complete=True,
        active_platoon_id="platoon-0",
        primary_character_id="char-zill",
        selected_character_ids=["char-zill", "char-slowline"],
    )
    multi_offers = {
        (offer.semantic, offer.target.target_id if offer.target else None): offer
        for offer in offered_affordances(multi_obs)
    }
    assert ("select_platoon", "platoon-0") not in multi_offers
    assert ("select_platoon", "platoon-1") in multi_offers
    assert ("remove_from_selection", "char-zill") in multi_offers
    assert ("remove_from_selection", "char-slowline") in multi_offers
    bound_remove = bind_affordance(
        selection_for(multi_offers[("remove_from_selection", "char-zill")]),
        multi_obs,
    )
    assert bound_remove.operation.kind == "remove_squad_member_from_selection"
    assert bound_remove.operation.target_id == "char-zill"

    # Three platoons -> ENUM parameter destination_platoon_id without (semantic, target_id) clashes.
    kang = CharacterState(id="char-kang", name="Kang", platoon_id="platoon-2", alive=True)
    three_obs = _observation(
        capabilities=caps,
        roster=[zill, slowline, ruka, kang],
        platoons=[
            *platoons_two,
            PlatoonState(id="platoon-2", name="Nameless_2", member_ids=["char-kang"]),
        ],
        platoons_complete=True,
        active_platoon_id="platoon-0",
        primary_character_id="char-zill",
        selected_character_ids=["char-zill"],
    )
    three_offers = offered_affordances(three_obs)
    zill_assign_offers = [
        offer
        for offer in three_offers
        if offer.semantic == "assign_to_platoon"
        and offer.target is not None
        and offer.target.target_id == "char-zill"
    ]
    assert len(zill_assign_offers) == 1
    assert len(zill_assign_offers[0].parameters) == 1
    param = zill_assign_offers[0].parameters[0]
    assert param.name == "destination_platoon_id"
    assert param.choices == ("platoon-1", "platoon-2")
    bound_three = bind_affordance(
        selection_for(zill_assign_offers[0], destination_platoon_id="platoon-2"),
        three_obs,
    )
    assert bound_three.operation.kind == "assign_character_to_platoon"
    assert bound_three.operation.destination_platoon_id == "platoon-2"
    with pytest.raises(ValueError, match="must be one of"):
        bind_affordance(
            selection_for(zill_assign_offers[0], destination_platoon_id="platoon-0"),
            three_obs,
        )
