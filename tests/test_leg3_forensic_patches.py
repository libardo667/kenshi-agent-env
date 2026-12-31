"""Regression tests for Marathon Leg #3 forensic audit patches (Patches 1-9)."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from kenshi_agent.advisor import (
    AdvisorDraft,
    AdvisorSession,
    GuideCorpus,
    GuideFact,
    GuideSource,
    OpenRouterStrategyAdvisor,
    _advisor_response_format,
    _clamp_advisor_draft_bounds,
    _normalize_and_validate_source_ids,
    advisor_world_payload,
)
from kenshi_agent.affordance_sources import (
    _same_character_handle_id,
    _selection_already_holds_character_order,
)
from kenshi_agent.affordances import (
    AffordanceChoiceError,
    AffordanceSelection,
    bind_affordance,
    offered_affordances,
)
from kenshi_agent.config import AdvisorConfig
from kenshi_agent.continuity import ContinuityLedger
from kenshi_agent.core.advisor import (
    AdvisorConsultStatus,
    AdvisorRecommendation,
)
from kenshi_agent.core.affordance import AffordanceParameter
from kenshi_agent.core.observation import Observation
from kenshi_agent.core.operation import (
    AdvisorFocus,
    ClearCharacterJobsAction,
    ConsultAdvisorAction,
    ControlMode,
    MoveToCharacterAction,
    PerformCharacterOrderAction,
    TravelToMapDestinationAction,
)
from kenshi_agent.core.telemetry import (
    AdvertisedTask,
    AdvertisedTaskSource,
    BodyPartState,
    CharacterState,
    CharacterWorkState,
    ContextActionKind,
    Disposition,
    GameState,
    InventoryItem,
    KnownMapDestination,
    NativeCommandAcknowledgement,
    NativeCommandStatus,
    NativeControlState,
    NearbyEntity,
    PlatoonState,
    TaskCollection,
    TaskCollectionCompleteness,
    TaskEntry,
    TelemetrySnapshot,
    UIState,
    Vec3,
    WorldTarget,
)
from kenshi_agent.core.transport import ActionReceipt, Transition
from kenshi_agent.core.world import WorldStateRevision
from kenshi_agent.operation_binders import (
    BindingFailure,
    bind_clear_character_jobs,
    bind_move_to_character,
    bind_perform_character_order,
    bind_travel_to_map_destination,
)
from kenshi_agent.outcome_recorder import OutcomeRecorder, _OutcomeIntent
from kenshi_agent.planner_context import render_planner_payload
from kenshi_agent.planners.openrouter_planner import _strip_trailing_json_commas
from kenshi_agent.session_log import SessionLogger
from kenshi_agent.world_state import StoreUpdate, WorldStateStore


def _base_capabilities() -> list[str]:
    return [
        "identity.stable_handles",
        "game.pause",
        "game.speed",
        "game.location.identity",
        "roster.basic",
        "roster.health",
        "roster.inventory",
        "roster.work_channels",
        "selection.complete",
        "platoons.membership",
        "platoons.active",
        "nearby.characters",
        "nearby.orderable_tasks",
        "world.context_targets",
        "world.resource_operators",
        "world.known_map_destinations",
        "ui.dialogue.options",
        "ui.dialogue.target",
        "ui.inventory",
        "ui.visible_controls",
        "control.select_squad_member",
        "control.add_squad_member_to_selection",
        "control.remove_squad_member_from_selection",
        "control.select_platoon",
        "control.assign_character_to_platoon",
        "control.split_character_to_new_platoon",
        "control.clear_character_jobs",
        "control.move_to_character",
        "control.travel_to_map_destination",
        "control.perform_character_order",
        "control.perform_context_action",
        "control.produce_resource_output",
        "control.select_dialogue_option",
    ]


def _empty_tasks() -> TaskCollection:
    return TaskCollection(
        completeness=TaskCollectionCompleteness.COMPLETE,
        known_total=0,
        items=[],
    )


def _task_entry(
    value: int,
    name: str,
    *,
    subject_id: str | None = None,
    position: int = 0,
) -> TaskEntry:
    return TaskEntry(
        task_value=value,
        task_name=name,
        subject_id=subject_id,
        description=None,
        position=position,
    )


def _make_observation(
    *,
    sequence: int = 100,
    roster: list[CharacterState],
    primary_character_id: str,
    selected_character_ids: list[str],
    nearby_entities: list[NearbyEntity] | None = None,
    world_targets: list[WorldTarget] | None = None,
    known_map_destinations: list[KnownMapDestination] | None = None,
    platoons: list[PlatoonState] | None = None,
    ui: UIState | None = None,
    controller_commands: NativeControlState | None = None,
) -> Observation:
    effective_ui = ui or UIState(
        active_screen="world",
        modal_open=False,
        dialogue_open=False,
    )
    if platoons is None:
        default_platoon_id = "platoon-Nameless_0"
        normalized_roster = [
            member
            if member.platoon_id is not None
            else member.model_copy(update={"platoon_id": default_platoon_id})
            for member in roster
        ]
        effective_platoons = [
            PlatoonState(
                id=default_platoon_id,
                name="Nameless_0",
                member_ids=[member.id for member in normalized_roster],
            )
        ]
    else:
        normalized_roster = roster
        effective_platoons = platoons
    return Observation(
        run_id="leg3-patch-test",
        step_index=10,
        mode="live",
        control_mode=ControlMode.NATIVE_ASSISTED,
        world_revision=WorldStateRevision(
            telemetry_sequence=sequence,
            capability_epoch=1,
            observed_at_monotonic=float(sequence),
        ),
        telemetry=TelemetrySnapshot(
            sequence=sequence,
            identity_session_id="session-leg3",
            capabilities=_base_capabilities(),
            game=GameState(
                loaded=True,
                paused=True,
                speed_multiplier=1.0,
                location_name="The Hub",
                location_id="town-hub",
                inside_town_walls=True,
                money=11430,
            ),
            ui=effective_ui,
            roster=normalized_roster,
            roster_complete=True,
            platoons=effective_platoons,
            platoons_complete=True,
            active_platoon_id=effective_platoons[0].id,
            primary_character_id=primary_character_id,
            selected_character_ids=selected_character_ids,
            selected_character_ids_complete=True,
            nearby_entities=nearby_entities or [],
            world_targets=world_targets or [],
            known_map_destinations=known_map_destinations or [],
            controller_commands=controller_commands or NativeControlState(available=True),
        ),
        telemetry_stale=False,
        telemetry_age_seconds=0.05,
    )


def _sample_corpus() -> GuideCorpus:
    return GuideCorpus(
        corpus_version="test-v1",
        updated_on=date(2026, 11, 1),
        sources=[
            GuideSource(
                source_id="kenshi_wiki_medical",
                title="Medical Supplies",
                url="https://example.invalid/medical",
                source_type="wiki",
                accessed_on=date(2026, 11, 1),
            ),
            GuideSource(
                source_id="reddit_food_guide",
                title="Food Guide",
                url="https://example.invalid/food",
                source_type="community",
                accessed_on=date(2026, 11, 1),
            ),
        ],
        facts=[
            GuideFact(
                fact_id="medical_supplies_matter",
                claim="First aid kits stop cut damage from worsening.",
                source_ids=["kenshi_wiki_medical"],
                tags=["survival", "general"],
                confidence="high",
            ),
            GuideFact(
                fact_id="food_should_be_verified_as_edible",
                claim="Check nutrition items before buying.",
                source_ids=["reddit_food_guide"],
                tags=["economy", "general"],
                confidence="high",
            ),
        ],
    )


def test_patch1_failed_monitored_transition_never_regresses_or_verifies(
    tmp_path: Path,
) -> None:
    start_obs = _make_observation(
        sequence=100,
        roster=[
            CharacterState(
                id="char-slowline",
                name="Slowline",
                alive=True,
                conscious=True,
                down=False,
                position=Vec3(x=0.0, y=0.0, z=0.0),
            )
        ],
        primary_character_id="char-slowline",
        selected_character_ids=["char-slowline"],
    )
    later_obs = _make_observation(
        sequence=150,
        roster=[
            CharacterState(
                id="char-slowline",
                name="Slowline",
                alive=True,
                conscious=True,
                down=False,
                hunger=2.5,
                position=Vec3(x=420.0, y=0.0, z=120.0),
            )
        ],
        primary_character_id="char-slowline",
        selected_character_ids=["char-slowline"],
        known_map_destinations=[
            KnownMapDestination(id="dest-squin", name="Squin", distance=900.0)
        ],
    )
    store = WorldStateStore()
    store.publish(start_obs)
    store.publish(later_obs)
    ledger = ContinuityLedger(run_id="leg3-patch-test", action_outcome_limit=8)
    events_path = tmp_path / "events.jsonl"
    logger = SessionLogger(events_path, "leg3-patch-test")
    updates: list[StoreUpdate] = []
    recorder = OutcomeRecorder(
        ledger=ledger,
        logger=logger,
        reporter=None,
        run_id="leg3-patch-test",
        decorate=lambda obs: obs,
        log_observation=lambda obs: None,
        log_world_state_update=updates.append,
        state_store=lambda: store,
    )
    cmd_id = "cmd-" + "a" * 32
    action = TravelToMapDestinationAction(destination_id="dest-squin")
    now = datetime.now(UTC)
    receipt = ActionReceipt(
        action=action,
        accepted=True,
        executed=True,
        dry_run=False,
        command_id=cmd_id,
        started_after_revision=start_obs.world_revision,
        completed_at_revision=later_obs.world_revision,
        causal_revision_advanced=True,
        error_type="OperationFailed",
        message="The monitored option exceeded its step timeout before terminal success.",
        native_acknowledgement=NativeCommandAcknowledgement(
            command_id=cmd_id,
            command="travel_to_map_destination",
            status=NativeCommandStatus.ACCEPTED,
            reason="issued",
            target_id="dest-squin",
            selected_character_ids=["char-slowline"],
            based_on_telemetry_sequence=100,
            acknowledged_at_telemetry_sequence=101,
            accepted_at_telemetry_sequence=101,
        ),
        started_at=now,
        finished_at=now,
    )
    transition = Transition(
        observation=later_obs,
        receipt=receipt,
    )
    recorded_obs = recorder.record_transition(
        _OutcomeIntent(intent="Travel to Squin"),
        start_obs,
        transition,
        command_id=cmd_id,
        action_start_revision=start_obs.world_revision,
        plan_id="plan-88",
        plan_version=1,
        step_id="step-travel",
    )
    logger.close()

    assert recorded_obs.world_revision.telemetry_sequence == 150
    logged_lines = [
        json.loads(line)
        for line in events_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert not [ev for ev in logged_lines if ev["event_type"] == "observation_rejected"]
    outcomes = ledger.recent_action_outcomes
    assert len(outcomes) == 1
    outcome = outcomes[0]
    assert outcome.controller_verified is False
    assert outcome.semantic_status == "timed_out"
    assert outcome.feedback.startswith("The operation did not reach terminal success")


def test_patch2_oversized_advisor_exception_is_bounded_to_1000_chars() -> None:
    class ExplodingAdvisor:
        provider = "test"
        model = "exploding"

        async def advise(
            self,
            *,
            action: ConsultAdvisorAction,
            observation: Observation,
            corpus: GuideCorpus,
        ) -> AdvisorDraft:
            del action, observation, corpus
            raise ValueError("X" * 2400)

    corpus = _sample_corpus()
    session = AdvisorSession(
        AdvisorConfig(enabled=True, max_calls_per_run=4),
        corpus,
        ExplodingAdvisor(),
    )
    obs = _make_observation(
        roster=[CharacterState(id="c1", name="Ruka", alive=True, conscious=True)],
        primary_character_id="c1",
        selected_character_ids=["c1"],
    )
    evidence = asyncio.run(
        session.consult(
            ConsultAdvisorAction(
                question="What should we prioritize right now?",
                focus=AdvisorFocus.SURVIVAL,
            ),
            obs,
        )
    )
    assert evidence.status is AdvisorConsultStatus.FAILED
    assert len(evidence.reason) == 1000
    assert evidence.reason.endswith("...")


def test_patch3_advisor_schema_enum_fact_id_resolution_clamping_and_empty_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    corpus = _sample_corpus()
    schema_payload = _advisor_response_format(corpus)
    schema_str = json.dumps(schema_payload)
    assert '"kenshi_wiki_medical"' in schema_str
    assert '"reddit_food_guide"' in schema_str

    draft = AdvisorDraft(
        summary="Stabilize wounds and verify food.",
        recommendations=[
            AdvisorRecommendation(
                rank=1,
                goal="Bandage Ruka immediately.",
                why_now="Cut damage worsens without medical treatment.",
                prerequisites=[],
                cautions=[],
                source_ids=["medical_supplies_matter", "nonexistent_slug"],
            )
        ],
        uncertainties=[],
    )
    normalized, ordered = _normalize_and_validate_source_ids(draft, corpus)
    assert ordered == ["kenshi_wiki_medical"]
    assert normalized.recommendations[0].source_ids == ["kenshi_wiki_medical"]

    oversized_json = json.dumps(
        {
            "summary": "S" * 1500,
            "recommendations": [
                {
                    "rank": 1,
                    "goal": "G" * 700,
                    "why_now": "W" * 1000,
                    "prerequisites": ["p"] * 9,
                    "cautions": ["c"] * 9,
                    "source_ids": ["kenshi_wiki_medical"] * 10,
                }
            ],
            "uncertainties": ["u"] * 12,
        }
    )
    clamped = AdvisorDraft.model_validate_json(_clamp_advisor_draft_bounds(oversized_json))
    assert len(clamped.summary) == 1200
    assert len(clamped.recommendations[0].goal) == 500
    assert len(clamped.recommendations[0].why_now) == 800
    assert len(clamped.uncertainties) == 8

    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    advisor = OpenRouterStrategyAdvisor(AdvisorConfig(enabled=True))
    calls: list[int] = []
    valid_reply = json.dumps(
        {
            "summary": "Bandage Ruka first.",
            "recommendations": [
                {
                    "rank": 1,
                    "goal": "Bandage Ruka",
                    "why_now": "Unconscious at The Hub.",
                    "prerequisites": [],
                    "cautions": [],
                    "source_ids": ["kenshi_wiki_medical"],
                }
            ],
            "uncertainties": [],
        }
    )

    async def fake_create(**kwargs: Any) -> Any:
        del kwargs
        calls.append(1)
        content = "" if len(calls) == 1 else valid_reply
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    finish_reason="stop",
                    message=SimpleNamespace(content=content, reasoning=None),
                )
            ]
        )

    advisor.client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=fake_create))
    )
    obs = _make_observation(
        roster=[CharacterState(id="c1", name="Ruka", alive=True, conscious=True)],
        primary_character_id="c1",
        selected_character_ids=["c1"],
    )
    recovered = asyncio.run(
        advisor.advise(
            action=ConsultAdvisorAction(
                question="How do we recover?",
                focus=AdvisorFocus.SURVIVAL,
            ),
            observation=obs,
            corpus=corpus,
        )
    )
    assert len(calls) == 2
    assert recovered.summary == "Bandage Ruka first."


def test_patch4_advisor_and_planner_expose_wounds_shackles_work_and_15452u_spread() -> None:
    ruka = CharacterState(
        id="char-ruka",
        name="Ruka",
        platoon_id="platoon-Nameless_2",
        alive=True,
        conscious=False,
        down=True,
        enslaved=True,
        hunger=2.4,
        blood=61.0,
        bleeding_rate=0.0,
        position=Vec3(x=0.0, y=0.0, z=0.0),
        body_parts=[
            BodyPartState(
                name="Chest",
                current_hp=-43.5,
                max_hp=125.0,
                cut_damage=30.0,
                wear_damage=0.0,
                bleeding_rate=0.0,
            ),
            BodyPartState(
                name="Head",
                current_hp=125.0,
                max_hp=125.0,
            ),
        ],
        inventory=[
            InventoryItem(
                name="Prisoner Shackles",
                quantity=1,
                section="boots",
                equipped=True,
            )
        ],
        inventory_complete=True,
        work=CharacterWorkState(
            has_player_orders=False,
            ordinary_orders=_empty_tasks(),
            jobs_enabled=True,
            jobs=_empty_tasks(),
            permanent_jobs=TaskCollection(
                completeness=TaskCollectionCompleteness.COMPLETE,
                known_total=1,
                items=[_task_entry(99, "_SLAVE_OBEDIENCE")],
            ),
            current_activity=None,
        ),
    )
    slowline = CharacterState(
        id="char-slowline",
        name="Slowline",
        platoon_id="platoon-Nameless_2",
        alive=True,
        conscious=True,
        down=False,
        hunger=2.7,
        position=Vec3(x=15452.0, y=0.0, z=0.0),
    )
    obs = _make_observation(
        roster=[ruka, slowline],
        primary_character_id="char-ruka",
        selected_character_ids=["char-ruka", "char-slowline"],
        platoons=[
            PlatoonState(
                id="platoon-Nameless_2",
                name="Nameless_2",
                member_ids=["char-ruka", "char-slowline"],
            )
        ],
    )

    adv_payload = advisor_world_payload(obs)
    squad_digest = adv_payload["squad_roster"]
    assert squad_digest is not None
    assert squad_digest["selection_max_spread_units"] == 15452.0
    ruka_digest = squad_digest["members"][0]
    ruka_wounds = adv_payload["roster_wounds"]["members"][0]["wounds"]
    assert [wound["name"] for wound in ruka_wounds] == ["Chest"]
    assert ruka_wounds[0]["current_hp"] == -43.5
    assert ruka_digest["inventory"][0]["name"] == "Prisoner Shackles"
    assert ruka_digest["work"]["permanent_jobs"] == ["_SLAVE_OBEDIENCE"]
    assert squad_digest["members"][1]["distance_from_primary"] == 15452.0

    planner_doc = json.loads(render_planner_payload(obs))
    assert planner_doc["telemetry"]["selection_max_spread_units"] == 15452.0
    assert planner_doc["telemetry"]["roster"][0]["distance_from_primary"] == 0.0
    assert planner_doc["telemetry"]["roster"][1]["distance_from_primary"] == 15452.0


def test_patch5_prebound_parameter_echoes_and_trailing_comma_repair() -> None:
    obs = _make_observation(
        roster=[CharacterState(id="c1", name="Ruka", alive=True, conscious=True)],
        primary_character_id="c1",
        selected_character_ids=["c1"],
        ui=UIState(
            active_screen="dialogue",
            modal_open=True,
            dialogue_open=True,
            dialogue_target_id="npc-bounty",
            dialogue_options=["1. I'm a bounty hunter, looking for work."],
        ),
    )
    bound_reply = bind_affordance(
        AffordanceSelection(
            semantic="reply_1",
            target_id=None,
            parameters=[
                AffordanceParameter(name="target_id", value="npc-bounty"),
                AffordanceParameter(name="option_index", value=0),
                AffordanceParameter(
                    name="option_text",
                    value="1. I'm a bounty hunter, looking for work.",
                ),
            ],
        ),
        obs,
    )
    assert bound_reply.operation.kind == "select_dialogue_option"

    with pytest.raises(AffordanceChoiceError, match="does not match offered target"):
        bind_affordance(
            AffordanceSelection(
                semantic="reply_1",
                target_id=None,
                parameters=[
                    AffordanceParameter(name="target_id", value="wrong-npc"),
                ],
            ),
            obs,
        )

    mining_obs = _make_observation(
        roster=[CharacterState(id="c1", name="Ruka", alive=True, conscious=True)],
        primary_character_id="c1",
        selected_character_ids=["c1"],
        world_targets=[
            WorldTarget(
                id="res-copper",
                name="Copper Resource",
                kind="natural_resource",
                position=Vec3(x=10.0, y=0.0, z=10.0),
                distance=20.0,
                context_actions=[ContextActionKind.OPERATE],
                default_task="operate_machinery",
                mining_resource_level=0.8,
                operator_capacity=2,
                current_operator_ids=[],
                current_operators_complete=True,
                output_inventory_complete=True,
            )
        ],
    )
    mining_offers = [
        offer
        for offer in offered_affordances(mining_obs)
        if offer.operation_kind == "produce_resource_output"
    ]
    assert len(mining_offers) == 1
    bound_mine = bind_affordance(
        AffordanceSelection(
            semantic=mining_offers[0].semantic,
            target_id=None,
            parameters=[
                AffordanceParameter(name="minimum_output_quantity", value=1),
            ],
        ),
        mining_obs,
    )
    assert bound_mine.operation.kind == "produce_resource_output"

    raw_trailing = (
        '{"objective": "Keep comma, inside string", "salience": 1.0, "items": [1, 2, ],}'
    )
    repaired = json.loads(_strip_trailing_json_commas(raw_trailing))
    assert repaired["objective"] == "Keep comma, inside string"
    assert repaired["items"] == [1, 2]


def test_patch6_group_movement_and_map_travel_withheld_when_selected_member_unconscious() -> None:
    ruka = CharacterState(
        id="char-ruka",
        name="Ruka",
        alive=True,
        conscious=False,
        down=True,
        position=Vec3(x=0.0, y=0.0, z=0.0),
    )
    slowline = CharacterState(
        id="char-slowline",
        name="Slowline",
        alive=True,
        conscious=True,
        down=False,
        position=Vec3(x=100.0, y=0.0, z=100.0),
    )
    guard = NearbyEntity(
        id="npc-guard",
        name="Hundred Guardian",
        kind="character",
        conscious=True,
        is_animal=False,
        disposition=Disposition.NEUTRAL,
        distance=40.0,
    )
    squin = KnownMapDestination(id="town-squin", name="Squin", distance=2400.0)

    mixed_obs = _make_observation(
        roster=[ruka, slowline],
        primary_character_id="char-ruka",
        selected_character_ids=["char-ruka", "char-slowline"],
        nearby_entities=[guard],
        known_map_destinations=[squin],
    )
    assert isinstance(
        bind_travel_to_map_destination(
            TravelToMapDestinationAction(destination_id="town-squin"),
            mixed_obs,
        ),
        BindingFailure,
    )
    assert isinstance(
        bind_move_to_character(
            MoveToCharacterAction(target_id="npc-guard"),
            mixed_obs,
        ),
        BindingFailure,
    )
    mixed_kinds = {offer.operation_kind for offer in offered_affordances(mixed_obs)}
    assert "travel_to_map_destination" not in mixed_kinds
    assert "move_to_character" not in mixed_kinds
    assert "remove_squad_member_from_selection" in mixed_kinds

    mobile_obs = _make_observation(
        roster=[ruka, slowline],
        primary_character_id="char-slowline",
        selected_character_ids=["char-slowline"],
        nearby_entities=[guard],
        known_map_destinations=[squin],
    )
    mobile_kinds = {offer.operation_kind for offer in offered_affordances(mobile_obs)}
    assert "travel_to_map_destination" in mobile_kinds
    assert "move_to_character" in mobile_kinds


def test_patch7_character_handle_container_normalization_and_follow_move_suppression() -> None:
    nearby_guard_id = "entity-s-1-00000001-00000000-00000000-000001ca-a217a100"
    platoon_guard_id = "entity-s-1-00000001-0000003d-d73cc500-000001ca-a217a100"
    other_npc_id = "entity-s-1-00000001-0000003d-d73cc500-000001cb-a217a100"
    building_id = "entity-s-1-00000002-00000000-00000000-000001ca-a217a100"

    assert _same_character_handle_id(nearby_guard_id, platoon_guard_id) is True
    assert _same_character_handle_id(nearby_guard_id, other_npc_id) is False
    assert _same_character_handle_id(nearby_guard_id, building_id) is False

    slowline = CharacterState(
        id="char-slowline",
        name="Slowline",
        alive=True,
        conscious=True,
        down=False,
        work=CharacterWorkState(
            has_player_orders=False,
            ordinary_orders=_empty_tasks(),
            jobs_enabled=True,
            jobs=_empty_tasks(),
            permanent_jobs=TaskCollection(
                completeness=TaskCollectionCompleteness.TRUNCATED,
                known_total=14,
                items=[_task_entry(12, "BODYGUARD", subject_id=platoon_guard_id)],
            ),
            current_activity=None,
        ),
    )
    guard = NearbyEntity(
        id=nearby_guard_id,
        name="Hundred Guardian",
        kind="character",
        conscious=True,
        is_animal=False,
        disposition=Disposition.NEUTRAL,
        distance=35.0,
        advertised_tasks_probed=True,
        advertised_tasks=[
            AdvertisedTask(
                value=14,
                name="STAY_CLOSE_TO_TARGET",
                source=AdvertisedTaskSource.MENU,
            ),
            AdvertisedTask(
                value=20,
                name="PLAYER_TALK_TO",
                source=AdvertisedTaskSource.MENU,
            ),
        ],
    )
    obs = _make_observation(
        roster=[slowline],
        primary_character_id="char-slowline",
        selected_character_ids=["char-slowline"],
        nearby_entities=[guard],
    )
    assert obs.telemetry is not None
    assert (
        _selection_already_holds_character_order(
            obs.telemetry,
            nearby_guard_id,
            "stay_close_to_target",
        )
        is True
    )
    guard_ops = {
        offer.operation_kind
        for offer in offered_affordances(obs)
        if offer.target is not None and offer.target.target_id == nearby_guard_id
    }
    guard_semantics = {
        (offer.operation_kind, offer.semantic)
        for offer in offered_affordances(obs)
        if offer.target is not None and offer.target.target_id == nearby_guard_id
    }
    assert ("perform_character_order", "stay_close_to_target") not in guard_semantics
    assert "move_to_character" not in guard_ops
    assert ("perform_character_order", "player_talk_to") in guard_semantics


@pytest.mark.parametrize("one_talks", [False, True])
@pytest.mark.parametrize("selected", [1, 2, 3])
def test_sending_a_group_to_talk_says_who_will(selected: int, one_talks: bool) -> None:
    people = [
        CharacterState(
            id=f"char-{index}",
            name=f"Person {index}",
            alive=True,
            conscious=True,
            down=False,
        )
        for index in range(3)
    ]
    trader = NearbyEntity(
        id="entity-trader",
        name="Trader",
        kind="character",
        conscious=True,
        is_animal=False,
        has_dialogue=True,
        is_squad_leader=True,
        disposition=Disposition.NEUTRAL,
        distance=10.0,
        advertised_tasks_probed=True,
        advertised_tasks=[
            AdvertisedTask(value=value, name=name, source=AdvertisedTaskSource.MENU)
            for value, name in ((14, "STAY_CLOSE_TO_TARGET"), (20, "PLAYER_TALK_TO"))
        ],
    )
    observation = _make_observation(
        roster=people,
        primary_character_id="char-0",
        selected_character_ids=[person.id for person in people[:selected]],
        nearby_entities=[trader],
    )
    assert observation.telemetry is not None
    can_approach = [
        *observation.telemetry.capabilities,
        "nearby.roles",
        "control.approach_dialogue_target",
        *(["control.one_person_talks"] if one_talks else []),
    ]
    observation = observation.model_copy(
        update={
            "telemetry": observation.telemetry.model_copy(
                update={"capabilities": sorted(set(can_approach))}
            )
        }
    )

    described = {
        offer.semantic: offer.description
        for offer in offered_affordances(observation)
        if offer.target is not None and offer.target.target_id == "entity-trader"
    }

    # A mod from before it could call the others off has all of them talk.
    one = f"One of the {selected} people selected will start this conversation"
    everybody = f"All {selected} people selected will start this conversation"
    for semantic in ("player_talk_to", "approach_for_dialogue"):
        assert (one in described[semantic]) is (selected > 1 and one_talks)
        assert (everybody in described[semantic]) is (selected > 1 and not one_talks)
    assert "conversation" not in described["stay_close_to_target"]


def test_patch8_clear_character_jobs_respects_slave_obedience_and_truncated_permajobs() -> None:
    slowline = CharacterState(
        id="char-slowline",
        name="Slowline",
        alive=True,
        conscious=True,
        work=CharacterWorkState(
            has_player_orders=False,
            ordinary_orders=_empty_tasks(),
            jobs_enabled=True,
            jobs=_empty_tasks(),
            permanent_jobs=TaskCollection(
                completeness=TaskCollectionCompleteness.TRUNCATED,
                known_total=14,
                items=[_task_entry(12, "BODYGUARD")],
            ),
            current_activity=None,
        ),
    )
    ruka_shackled_only = CharacterState(
        id="char-ruka",
        name="Ruka",
        alive=True,
        conscious=False,
        down=True,
        work=CharacterWorkState(
            has_player_orders=False,
            ordinary_orders=_empty_tasks(),
            jobs_enabled=True,
            jobs=_empty_tasks(),
            permanent_jobs=TaskCollection(
                completeness=TaskCollectionCompleteness.COMPLETE,
                known_total=1,
                items=[_task_entry(99, "_SLAVE_OBEDIENCE")],
            ),
            current_activity=None,
        ),
    )
    zill_shackled_with_mining_job = CharacterState(
        id="char-zill",
        name="Zill",
        alive=True,
        conscious=True,
        work=CharacterWorkState(
            has_player_orders=False,
            ordinary_orders=_empty_tasks(),
            jobs_enabled=True,
            jobs=TaskCollection(
                completeness=TaskCollectionCompleteness.COMPLETE,
                known_total=1,
                items=[_task_entry(45, "OPERATE_MACHINERY")],
            ),
            permanent_jobs=TaskCollection(
                completeness=TaskCollectionCompleteness.COMPLETE,
                known_total=1,
                items=[_task_entry(99, "_SLAVE_OBEDIENCE")],
            ),
            current_activity=None,
        ),
    )
    obs = _make_observation(
        roster=[slowline, ruka_shackled_only, zill_shackled_with_mining_job],
        primary_character_id="char-slowline",
        selected_character_ids=["char-slowline"],
    )
    clear_targets = {
        offer.target.target_id
        for offer in offered_affordances(obs)
        if offer.operation_kind == "clear_character_jobs" and offer.target is not None
    }
    assert clear_targets == {"char-slowline", "char-zill"}
    assert not isinstance(
        bind_clear_character_jobs(
            ClearCharacterJobsAction(target_id="char-slowline"),
            obs,
        ),
        BindingFailure,
    )
    assert isinstance(
        bind_clear_character_jobs(
            ClearCharacterJobsAction(target_id="char-ruka"),
            obs,
        ),
        BindingFailure,
    )


def test_patch9_squad_character_rescue_and_shackle_orders_and_first_aid_dedup() -> None:
    slowline = CharacterState(
        id="char-slowline",
        name="Slowline",
        alive=True,
        conscious=True,
        down=False,
    )
    ruka = CharacterState(
        id="char-ruka",
        name="Ruka",
        alive=True,
        conscious=False,
        down=True,
    )
    obs = _make_observation(
        roster=[slowline, ruka],
        primary_character_id="char-slowline",
        selected_character_ids=["char-slowline"],
        world_targets=[
            WorldTarget(
                id="char-ruka",
                name="Ruka",
                kind="squad_character",
                position=Vec3(x=5.0, y=0.0, z=5.0),
                distance=7.0,
                context_actions=[ContextActionKind("first_aid")],
                default_task="first_aid",
                advertised_tasks_probed=True,
                advertised_tasks=[
                    AdvertisedTask(
                        value=25,
                        name="FIRST_AID_ORDER",
                        source=AdvertisedTaskSource.MENU,
                    ),
                    AdvertisedTask(
                        value=31,
                        name="PICKUP",
                        source=AdvertisedTaskSource.MENU,
                    ),
                    AdvertisedTask(
                        value=48,
                        name="PICK_LOCK",
                        source=AdvertisedTaskSource.MENU,
                    ),
                ],
            ),
            WorldTarget(
                id="char-slowline",
                name="Slowline",
                kind="squad_character",
                position=Vec3(x=0.0, y=0.0, z=0.0),
                distance=0.0,
                context_actions=[ContextActionKind("first_aid")],
                default_task="first_aid",
                advertised_tasks_probed=True,
                advertised_tasks=[
                    AdvertisedTask(
                        value=25,
                        name="FIRST_AID_ORDER",
                        source=AdvertisedTaskSource.MENU,
                    ),
                ],
            ),
        ],
    )
    offers = offered_affordances(obs)
    ruka_offers = {
        (offer.operation_kind, offer.semantic)
        for offer in offers
        if offer.target is not None and offer.target.target_id == "char-ruka"
    }
    assert ("perform_character_order", "first_aid_order") in ruka_offers
    assert ("perform_character_order", "pickup") in ruka_offers
    assert ("perform_character_order", "pick_lock") in ruka_offers
    assert ("perform_context_action", "first_aid") not in ruka_offers

    self_offers = {
        (offer.operation_kind, offer.semantic)
        for offer in offers
        if offer.target is not None and offer.target.target_id == "char-slowline"
    }
    assert ("perform_context_action", "first_aid") in self_offers
    assert ("perform_character_order", "first_aid_order") not in self_offers

    for order_name in ("first_aid_order", "pickup", "pick_lock"):
        bound = bind_perform_character_order(
            PerformCharacterOrderAction(target_id="char-ruka", order=order_name),
            obs,
        )
        assert not isinstance(bound, BindingFailure)
