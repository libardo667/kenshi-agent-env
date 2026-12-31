"""Regression suite for full-sandbox agency unlocks and anti-nanny-lock invariants."""

from __future__ import annotations

from kenshi_agent.affordance_sources import _character_order_description, _trade_window_offers
from kenshi_agent.affordances import bind_affordance, offered_affordances, selection_for
from kenshi_agent.approach import ApproachMonitor
from kenshi_agent.config import SafetyConfig
from kenshi_agent.core.observation import Observation
from kenshi_agent.core.operation import (
    ControlMode,
    MoveInDirectionAction,
    PerformObjectOrderAction,
    RegroupWithSquadMemberAction,
    RespondToImmediateThreatAction,
    SetSpeedAction,
    ThreatResponseStrategy,
    WaitAction,
)
from kenshi_agent.core.telemetry import (
    AdvertisedTask,
    AdvertisedTaskSource,
    CharacterState,
    CharacterWorkState,
    ContextActionKind,
    DiscoveredObject,
    Disposition,
    GameState,
    NearbyEntity,
    TaskCollection,
    TaskCollectionCompleteness,
    TaskEntry,
    TelemetrySnapshot,
    UIState,
    Vec3,
    WorldTarget,
)
from kenshi_agent.core.transport import ActionReceipt, CommandDispatchContext, Transition
from kenshi_agent.core.world import WorldStateRevision
from kenshi_agent.input_boundary import ExecutionToken
from kenshi_agent.operation_binders import (
    BindingFailure,
    bind_move_in_direction,
    bind_perform_object_order,
    bind_regroup_with_squad_member,
)
from kenshi_agent.options import OptionStatus, StatefulNativeMovementOption
from kenshi_agent.safety import OperationPolicy
from kenshi_agent.threat_response import (
    threat_response_authority_error,
    visible_immediate_hostile,
    withdrawal_move,
)


def _obs(
    *,
    capabilities: list[str],
    paused: bool = True,
    speed_multiplier: float = 1.0,
    roster: list[CharacterState] | None = None,
    primary_character_id: str | None = None,
    selected_character_ids: list[str] | None = None,
    nearby: list[NearbyEntity] | None = None,
    targets: list[WorldTarget] | None = None,
    discovered: list[DiscoveredObject] | None = None,
) -> Observation:
    return Observation(
        run_id="sandbox-agency-test",
        step_index=1,
        mode="live",
        control_mode=ControlMode.NATIVE_ASSISTED,
        world_revision=WorldStateRevision(telemetry_sequence=50, capability_epoch=2),
        telemetry=TelemetrySnapshot(
            sequence=50,
            identity_session_id="session-sandbox-agency",
            capabilities=capabilities,
            game=GameState(
                loaded=True,
                paused=paused,
                speed_multiplier=speed_multiplier,
            ),
            ui=UIState(
                active_screen="world",
                modal_open=False,
                dialogue_open=False,
            ),
            roster=roster or [],
            primary_character_id=primary_character_id,
            selected_character_ids=selected_character_ids or [],
            nearby_entities=nearby or [],
            world_targets=targets or [],
            discovered_objects=discovered or [],
        ),
        telemetry_stale=False,
        telemetry_age_seconds=0.1,
    )


def test_playback_gears_and_sixty_second_wait_are_authorized() -> None:
    policy = OperationPolicy(
        SafetyConfig(
            live_actions_enabled=True,
            allow_live_unpause_actions=True,
            allow_action_kinds=["*"],
        ),
        control_mode=ControlMode.NATIVE_ASSISTED,
    )
    obs = _obs(capabilities=["game.pause", "game.speed"], paused=False)
    for gear in (1, 2, 3):
        policy.validate(SetSpeedAction(speed=gear), obs)
    policy.validate(WaitAction(seconds=60.0), obs)


def test_standing_operate_and_monitored_production_are_both_offered_and_bindable() -> None:
    miner = CharacterState(id="entity-plant", name="Plant")
    copper = WorldTarget(
        id="resource-copper",
        name="Copper Resource",
        kind="natural_resource",
        position=Vec3(x=12, y=0, z=18),
        distance=20.0,
        context_actions=[ContextActionKind.OPERATE],
        default_task="operate_machinery",
        operator_capacity=2,
        current_operator_ids=[],
        current_operators_complete=True,
        output_inventory_complete=True,
    )
    obs = _obs(
        capabilities=[
            "control.perform_context_action",
            "control.produce_resource_output",
            "game.pause",
            "game.speed",
            "identity.stable_handles",
            "world.context_targets",
            "world.resource_operators",
        ],
        roster=[miner],
        primary_character_id=miner.id,
        selected_character_ids=[miner.id],
        targets=[copper],
    )

    offers = offered_affordances(obs)
    operate_offers = [
        offer
        for offer in offers
        if offer.operation_kind == "perform_context_action" and offer.semantic == "operate"
    ]
    produce_offers = [
        offer for offer in offers if offer.operation_kind == "produce_resource_output"
    ]
    assert len(operate_offers) == 1
    assert len(produce_offers) == 1
    bound_operate = bind_affordance(selection_for(operate_offers[0]), obs)
    assert bound_operate.operation.kind == "perform_context_action"


def test_move_to_character_includes_hostiles_and_animals() -> None:
    bark = CharacterState(
        id="entity-bark",
        name="Bark",
        alive=True,
        conscious=True,
        down=False,
    )
    bandit = NearbyEntity(
        id="entity-bandit",
        name="Hungry Bandit",
        kind="character",
        is_animal=False,
        disposition=Disposition.HOSTILE,
        distance=45.0,
        position=Vec3(x=45, y=0, z=0),
    )
    garru = NearbyEntity(
        id="entity-garru",
        name="Wild Garru",
        kind="character",
        is_animal=True,
        disposition=Disposition.NEUTRAL,
        distance=60.0,
        position=Vec3(x=60, y=0, z=0),
    )
    obs = _obs(
        capabilities=[
            "control.move_to_character",
            "game.pause",
            "identity.stable_handles",
            "nearby.characters",
            "roster.health",
        ],
        roster=[bark],
        primary_character_id=bark.id,
        selected_character_ids=[bark.id],
        nearby=[bandit, garru],
    )

    move_targets = {
        offer.target.target_id
        for offer in offered_affordances(obs)
        if offer.operation_kind == "move_to_character" and offer.target is not None
    }
    assert move_targets == {bandit.id, garru.id}


def test_move_in_direction_supports_multi_selection_and_crawlers_but_rejects_unconscious() -> None:
    bark = CharacterState(
        id="entity-bark",
        name="Bark",
        alive=True,
        conscious=True,
        down=True,
    )
    plant = CharacterState(
        id="entity-plant",
        name="Plant",
        alive=True,
        conscious=True,
        down=False,
    )
    obs = _obs(
        capabilities=["control.move_in_direction", "game.pause", "roster.health"],
        roster=[bark, plant],
        primary_character_id=bark.id,
        selected_character_ids=[bark.id, plant.id],
    )

    action = MoveInDirectionAction(
        bearing_degrees=45.0,
        distance_units=120.0,
        expected_effect="crawl and walk together",
    )
    binding = bind_move_in_direction(action, obs)
    assert not isinstance(binding, BindingFailure)
    assert any(
        offer.operation_kind == "move_in_direction" for offer in offered_affordances(obs)
    )

    # Awake but carried is no more able to walk than knocked out.
    for helpless in ({"conscious": False}, {"can_act": False}):
        ko_obs = _obs(
            capabilities=["control.move_in_direction", "game.pause", "roster.health"],
            roster=[bark.model_copy(update=helpless), plant],
            primary_character_id=bark.id,
            selected_character_ids=[bark.id, plant.id],
        )
        ko_binding = bind_move_in_direction(action, ko_obs)
        assert isinstance(ko_binding, BindingFailure)
        assert not any(
            offer.operation_kind == "move_in_direction" for offer in offered_affordances(ko_obs)
        )


def test_squad_regroup_works_unpaused_with_multi_selection() -> None:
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
        conscious=True,
        down=False,
        position=Vec3(x=4, y=0, z=0),
    )
    ruka = CharacterState(
        id="entity-ruka",
        name="Ruka",
        alive=True,
        conscious=False,
        down=True,
        position=Vec3(x=240, y=0, z=0),
    )
    obs = _obs(
        capabilities=[
            "control.regroup_with_squad_member",
            "game.pause",
            "game.speed",
            "identity.stable_handles",
            "roster.basic",
            "roster.health",
        ],
        paused=False,
        speed_multiplier=3.0,
        roster=[bark, plant, ruka],
        primary_character_id=bark.id,
        selected_character_ids=[bark.id, plant.id],
    )

    offers = [
        offer
        for offer in offered_affordances(obs)
        if offer.operation_kind == "regroup_with_squad_member"
    ]
    assert len(offers) == 1
    assert offers[0].target is not None
    assert offers[0].target.target_id == ruka.id

    action = RegroupWithSquadMemberAction(actor_id=bark.id, target_id=ruka.id)
    binding = bind_regroup_with_squad_member(action, obs)
    assert not isinstance(binding, BindingFailure)

    async def unused_operation(
        *,
        command: CommandDispatchContext | None = None,
        token: ExecutionToken | None = None,
    ) -> Transition:
        del command, token
        raise AssertionError("prepare must not execute")

    option = StatefulNativeMovementOption(
        option_id="opt-regroup",
        action=action,
        operation=unused_operation,
        require_paused_start=False,
    )
    poll = option.prepare(obs)
    assert poll.status is OptionStatus.PREPARED


def test_trade_windows_uncapped_distance_sorted_and_include_probed_containers() -> None:
    actor = CharacterState(
        id="entity-bark",
        name="Bark",
        position=Vec3(x=0, y=0, z=0),
    )
    nearby = [
        NearbyEntity(
            id=f"entity-person-{idx:02d}",
            name=f"Person {idx}",
            kind="character",
            distance=float(25 - idx),
            position=Vec3(x=float(25 - idx), y=0, z=0),
        )
        for idx in range(15)
    ]
    crate = DiscoveredObject(
        id="container-crate-1",
        name="Storage Crate",
        category="building",
        distance=6.0,
        advertised_tasks=[
            AdvertisedTask(value=44, name="LOOT_CONTAINER", source=AdvertisedTaskSource.MENU)
        ],
        advertised_tasks_probed=True,
    )
    wall = DiscoveredObject(
        id="wall-segment-1",
        name="Town Wall",
        category="building",
        distance=5.0,
        advertised_tasks=[],
        advertised_tasks_probed=True,
    )
    obs = _obs(
        capabilities=[
            "control.open_trade_window",
            "game.pause",
            "identity.stable_handles",
        ],
        roster=[actor],
        primary_character_id=actor.id,
        selected_character_ids=[actor.id],
        nearby=nearby,
        discovered=[crate, wall],
    )

    raw_order = [
        offer.target.target_id
        for offer in _trade_window_offers(obs)
        if offer.target is not None
    ]
    nearby_order = [oid for oid in raw_order if oid.startswith("entity-person-")]
    assert nearby_order[0] == "entity-person-14"
    assert nearby_order[-1] == "entity-person-00"

    trade_offers = [
        offer
        for offer in offered_affordances(obs)
        if offer.operation_kind == "open_trade_window" and offer.target is not None
    ]
    offered_ids = {offer.target.target_id for offer in trade_offers if offer.target is not None}
    assert len(offered_ids) == 16
    assert crate.id in offered_ids
    assert wall.id not in offered_ids


def test_exit_current_building_withheld_for_mixed_indoor_outdoor_selection() -> None:
    bark = CharacterState(
        id="entity-bark",
        name="Bark",
        alive=True,
        conscious=True,
        indoors=True,
    )
    plant = CharacterState(
        id="entity-plant",
        name="Plant",
        alive=True,
        conscious=True,
        indoors=False,
    )
    mixed_obs = _obs(
        capabilities=[
            "control.exit_current_building",
            "game.pause",
            "identity.stable_handles",
            "roster.indoors",
        ],
        roster=[bark, plant],
        primary_character_id=bark.id,
        selected_character_ids=[bark.id, plant.id],
    )
    assert not any(
        offer.operation_kind == "exit_current_building"
        for offer in offered_affordances(mixed_obs)
    )

    both_indoors_obs = _obs(
        capabilities=[
            "control.exit_current_building",
            "game.pause",
            "identity.stable_handles",
            "roster.indoors",
        ],
        roster=[bark, plant.model_copy(update={"indoors": True})],
        primary_character_id=bark.id,
        selected_character_ids=[bark.id, plant.id],
    )
    assert any(
        offer.operation_kind == "exit_current_building"
        for offer in offered_affordances(both_indoors_obs)
    )


def test_unconscious_hostiles_and_injured_unselected_squadmates_do_not_veto_actions() -> None:
    healthy_selected = CharacterState(
        id="entity-bark",
        name="Bark",
        alive=True,
        conscious=True,
        down=False,
        in_combat=True,
        blood=100.0,
        position=Vec3(x=0, y=0, z=0),
    )
    injured_resting = CharacterState(
        id="entity-ruka",
        name="Ruka",
        alive=True,
        conscious=False,
        down=True,
        blood=15.0,
        position=Vec3(x=500, y=0, z=500),
    )
    ko_bandit = NearbyEntity(
        id="entity-ko-bandit",
        name="Dust Bandit",
        kind="character",
        disposition=Disposition.HOSTILE,
        visible=True,
        conscious=False,
        distance=4.0,
        position=Vec3(x=4, y=0, z=0),
    )
    vendor = NearbyEntity(
        id="entity-barman",
        name="Barman",
        kind="character",
        is_animal=False,
        has_dialogue=True,
        has_vendor_list=True,
        conscious=True,
        disposition=Disposition.NEUTRAL,
        distance=18.0,
        position=Vec3(x=18, y=0, z=0),
    )
    ko_only_obs = _obs(
        capabilities=["game.pause", "game.speed", "roster.health"],
        roster=[healthy_selected, injured_resting],
        primary_character_id=healthy_selected.id,
        selected_character_ids=[healthy_selected.id],
        nearby=[ko_bandit, vendor],
    )

    monitor = ApproachMonitor(target_id=vendor.id, arrival_distance=5.0, threat_distance=15.0)
    status = monitor.begin(ko_only_obs)
    assert status.hostile_in_threat_range is False
    assert visible_immediate_hostile(ko_only_obs) is False

    # Nor is one who is awake and can do nothing, whom the menu does not call unconscious.
    limp = ko_bandit.model_copy(update={"conscious": True, "can_act": False})
    limp_obs = ko_only_obs.model_copy(
        update={
            "telemetry": ko_only_obs.telemetry.model_copy(  # type: ignore[union-attr]
                update={"nearby_entities": [limp, vendor]}
            )
        }
    )
    assert visible_immediate_hostile(limp_obs) is False
    assert monitor.begin(limp_obs).hostile_in_threat_range is False
    assert "conscious, but carried, limp" in _character_order_description("loot_target", limp)
    assert "unconscious" in _character_order_description("loot_target", ko_bandit)

    active_bandit = ko_bandit.model_copy(
        update={
            "id": "entity-active-bandit",
            "conscious": True,
            "distance": 10.0,
            "position": Vec3(x=10, y=0, z=0),
        }
    )
    combat_obs = _obs(
        capabilities=["game.pause", "game.speed", "roster.health"],
        roster=[healthy_selected, injured_resting],
        primary_character_id=healthy_selected.id,
        selected_character_ids=[healthy_selected.id],
        nearby=[ko_bandit, active_bandit],
    )
    response_action = RespondToImmediateThreatAction(
        actor_id=healthy_selected.id,
        strategy=ThreatResponseStrategy.WITHDRAW,
    )
    assert threat_response_authority_error(response_action, combat_obs) is None
    move = withdrawal_move(response_action, combat_obs)
    assert move is not None
    assert isinstance(ActionReceipt, type)


def test_perform_object_order_unlocks_beds_doors_campfires_and_pickups() -> None:
    bark = CharacterState(
        id="entity-bark",
        name="Bark",
        alive=True,
        conscious=True,
        down=False,
    )
    copper = WorldTarget(
        id="resource-copper",
        name="Copper Resource",
        kind="natural_resource",
        position=Vec3(x=12, y=0, z=18),
        distance=20.0,
        context_actions=[ContextActionKind.OPERATE],
        default_task="operate_machinery",
        operator_capacity=2,
        current_operator_ids=[],
        current_operators_complete=True,
        output_inventory_complete=True,
    )
    bed = DiscoveredObject(
        id="obj-bed-1",
        name="Camp Bed",
        category="BUILDING",
        distance=5.0,
        advertised_tasks=[
            AdvertisedTask(value=49, name="USE_BED_ORDER", source=AdvertisedTaskSource.MENU)
        ],
        advertised_tasks_probed=True,
    )
    locked_door = DiscoveredObject(
        id="obj-door-1",
        name="Wooden Door",
        category="BUILDING_PART",
        distance=4.0,
        advertised_tasks=[
            AdvertisedTask(
                value=108, name="UNLOCK_DOOR_PLAYER_ORDER", source=AdvertisedTaskSource.MENU
            ),
            AdvertisedTask(
                value=107, name="BASH_DOOR_PLAYER_ORDER", source=AdvertisedTaskSource.MENU
            ),
        ],
        advertised_tasks_probed=True,
    )
    campfire = DiscoveredObject(
        id="obj-campfire-1",
        name="Campfire",
        category="BUILDING",
        distance=7.0,
        advertised_tasks=[
            AdvertisedTask(
                value=15, name="OPERATE_MACHINERY", source=AdvertisedTaskSource.MENU
            ),
            AdvertisedTask(
                value=82, name="LOOT_CONTAINER", source=AdvertisedTaskSource.MENU
            ),
        ],
        advertised_tasks_probed=True,
    )
    ground_sword = DiscoveredObject(
        id="obj-sword-1",
        name="Rusted Junk Katana",
        category="WEAPON",
        distance=2.5,
        advertised_tasks=[
            AdvertisedTask(value=81, name="PICKUP", source=AdvertisedTaskSource.MENU)
        ],
        advertised_tasks_probed=True,
    )
    redundant_copper_discovery = DiscoveredObject(
        id="resource-copper",
        name="Copper Resource",
        category="BUILDING",
        distance=20.0,
        advertised_tasks=[
            AdvertisedTask(
                value=15, name="OPERATE_MACHINERY", source=AdvertisedTaskSource.MENU
            )
        ],
        advertised_tasks_probed=True,
    )
    discovered_npc = DiscoveredObject(
        id="entity-barman",
        name="Barman",
        category="CHARACTER",
        distance=12.0,
        advertised_tasks=[
            AdvertisedTask(value=14, name="PLAYER_TALK_TO", source=AdvertisedTaskSource.MENU)
        ],
        advertised_tasks_probed=True,
    )
    unprobed_chest = DiscoveredObject(
        id="obj-chest-unprobed",
        name="Wooden Chest",
        category="CONTAINER",
        distance=35.0,
        advertised_tasks=[],
        advertised_tasks_probed=False,
    )

    obs = _obs(
        capabilities=[
            "control.perform_context_action",
            "control.perform_object_order",
            "game.pause",
            "game.speed",
            "identity.stable_handles",
            "world.context_targets",
            "world.resource_operators",
        ],
        roster=[bark],
        primary_character_id=bark.id,
        selected_character_ids=[bark.id],
        targets=[copper],
        discovered=[
            bed,
            locked_door,
            campfire,
            ground_sword,
            redundant_copper_discovery,
            discovered_npc,
            unprobed_chest,
        ],
    )

    offers = offered_affordances(obs)
    object_offers = {
        (offer.target.target_id, offer.semantic): offer
        for offer in offers
        if offer.operation_kind == "perform_object_order" and offer.target is not None
    }
    assert set(object_offers) == {
        ("obj-bed-1", "use_bed_order"),
        ("obj-door-1", "unlock_door_player_order"),
        ("obj-door-1", "bash_door_player_order"),
        ("obj-campfire-1", "operate_machinery"),
        ("obj-campfire-1", "loot_container"),
        ("obj-sword-1", "pickup"),
    }

    for key in (
        ("obj-bed-1", "use_bed_order"),
        ("obj-door-1", "unlock_door_player_order"),
        ("obj-campfire-1", "operate_machinery"),
        ("obj-sword-1", "pickup"),
    ):
        bound = bind_affordance(selection_for(object_offers[key]), obs)
        assert bound.operation == PerformObjectOrderAction(
            target_id=key[0],
            order=key[1],
        )

    assert isinstance(
        bind_perform_object_order(
            PerformObjectOrderAction(target_id="entity-barman", order="player_talk_to"),
            obs,
        ),
        BindingFailure,
    )
    assert isinstance(
        bind_perform_object_order(
            PerformObjectOrderAction(target_id="obj-chest-unprobed", order="loot_container"),
            obs,
        ),
        BindingFailure,
    )

    empty_tasks = TaskCollection(
        items=[],
        completeness=TaskCollectionCompleteness.COMPLETE,
        known_total=0,
    )
    sleeping_bark = bark.model_copy(
        update={
            "work": CharacterWorkState(
                has_player_orders=False,
                ordinary_orders=empty_tasks,
                jobs_enabled=True,
                jobs=empty_tasks,
                permanent_jobs=empty_tasks,
                current_activity=TaskEntry(
                    task_value=50,
                    task_name="USE_BED",
                    subject_id="obj-bed-1",
                    description="Sleeping",
                    position=None,
                ),
            )
        }
    )
    sleeping_obs = _obs(
        capabilities=[
            "control.perform_object_order",
            "identity.stable_handles",
        ],
        roster=[sleeping_bark],
        primary_character_id=sleeping_bark.id,
        selected_character_ids=[sleeping_bark.id],
        discovered=[bed, ground_sword],
    )
    sleeping_offers = {
        (offer.target.target_id, offer.semantic)
        for offer in offered_affordances(sleeping_obs)
        if offer.operation_kind == "perform_object_order" and offer.target is not None
    }
    assert ("obj-bed-1", "use_bed_order") not in sleeping_offers
    assert ("obj-sword-1", "pickup") in sleeping_offers
