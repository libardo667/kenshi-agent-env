import asyncio
import json
from pathlib import Path

import pytest
from operation_test_support import one_step_plan, operation_port

from kenshi_agent.config import SafetyConfig
from kenshi_agent.core.observation import Observation
from kenshi_agent.core.operation import (
    Action,
    MoveInDirectionAction,
    PauseAction,
    SelectSquadMemberExactAction,
    StopAction,
)
from kenshi_agent.core.planning import PlanEnvelope, PlannerDecision
from kenshi_agent.core.telemetry import (
    GameState,
    TelemetrySnapshot,
)
from kenshi_agent.core.transport import (
    ActionReceipt,
    Transition,
)
from kenshi_agent.core.world import WorldStateRevision
from kenshi_agent.env.base import AgentEnvironment
from kenshi_agent.final_safe_state import (
    FinalSafeStateOutcome,
    FinalSafeStateStatus,
)
from kenshi_agent.outcome_recorder import OutcomeRecorder, TelemetryChange
from kenshi_agent.planners.base import Planner
from kenshi_agent.reflexes import ReflexEngine
from kenshi_agent.runtime import AgentRuntime
from kenshi_agent.safety import OperationPolicy
from kenshi_agent.session_log import SessionLogger


@pytest.mark.parametrize(
    "exit_kind",
    [
        "budget",
        "stop",
        "environment_error",
        "reset_exception",
        "cancellation",
    ],
)
def test_every_runtime_exit_has_one_durable_final_state_owner(
    tmp_path: Path,
    exit_kind: str,
) -> None:
    class ExitEnvironment(AgentEnvironment):
        def __init__(self) -> None:
            self.close_calls = 0

        def observation(self) -> Observation:
            return Observation(
                run_id=exit_kind,
                step_index=0,
                mode="mock",
                world_revision=WorldStateRevision(
                    telemetry_sequence=0,
                    capability_epoch=1,
                ),
            )

        async def reset(self, *, seed: int | None = None) -> Observation:
            del seed
            if exit_kind == "reset_exception":
                raise RuntimeError("reset failed")
            return self.observation()

        async def observe(self) -> Observation:
            return self.observation()

        async def step(self, action: Action) -> Transition:
            if exit_kind == "environment_error":
                raise RuntimeError("dispatch failed")
            return Transition(
                receipt=ActionReceipt(
                    action=action,
                    accepted=True,
                    executed=False,
                    dry_run=True,
                ),
                observation=self.observation(),
                terminated=isinstance(action, StopAction),
            )

        async def close(self) -> FinalSafeStateOutcome:
            self.close_calls += 1
            return FinalSafeStateOutcome(
                status=FinalSafeStateStatus.PAUSE_CONFIRMED,
                reason="Confirmed by the exit invariant.",
                initial_sequence=10,
                confirmed_sequence=11,
            )

    class ExitPlanner(Planner):
        def __init__(self) -> None:
            self.entered = asyncio.Event()

        async def decide(self, observation: Observation) -> PlannerDecision:
            del observation
            if exit_kind == "cancellation":
                self.entered.set()
                await asyncio.Event().wait()
            return PlannerDecision(
                intent="Stop.",
                rationale="Exercise the selected runtime exit.",
                action=StopAction(reason="done"),
                confidence=1.0,
            )

    async def scenario() -> None:
        environment = ExitEnvironment()
        planner = ExitPlanner()
        logger = SessionLogger(tmp_path / f"{exit_kind}.jsonl", exit_kind)
        runtime = AgentRuntime(
            run_id=exit_kind,
            environment=environment,
            operation_port=operation_port(environment),
            planner=planner,
            policy=OperationPolicy(
                SafetyConfig(
                    allow_action_kinds=["stop"],
                    max_actions_per_minute=500,
                ),
            ),
            reflexes=ReflexEngine(),
            logger=logger,
            memory=None,
            memory_limit=0,
            minimum_memory_salience=0.0,
        )
        try:
            if exit_kind == "cancellation":
                task = asyncio.create_task(runtime.run(max_steps=1))
                await planner.entered.wait()
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            elif exit_kind == "budget":
                await runtime.run(max_steps=0)
            elif exit_kind == "reset_exception":
                with pytest.raises(RuntimeError, match="reset failed"):
                    await runtime.run(max_steps=1)
            else:
                await runtime.run(max_steps=1)
        finally:
            logger.close()

        assert environment.close_calls == 1
        events = [
            json.loads(line) for line in (tmp_path / f"{exit_kind}.jsonl").read_text().splitlines()
        ]
        final_events = [event for event in events if event["event_type"] == "run_finished_safety"]
        assert len(final_events) == 1
        assert final_events[0]["payload"]["status"] == "pause_confirmed"

    asyncio.run(scenario())


def test_telemetry_changes_report_vendor_route_progress() -> None:
    before = TelemetrySnapshot.model_validate(
        {
            "nearby_entities": [
                {
                    "id": "nearby:3",
                    "name": "Barman",
                    "kind": "character",
                    "is_animal": False,
                    "has_vendor_list": True,
                    "is_squad_leader": True,
                    "has_dialogue": True,
                    "faction": "Trade Ninjas",
                    "disposition": "neutral",
                    "distance": 96.0,
                    "camera_bearing_degrees": -70.0,
                }
            ]
        }
    )
    after = TelemetrySnapshot.model_validate(
        {
            "nearby_entities": [
                {
                    "id": "nearby:8",
                    "name": "Barman",
                    "kind": "character",
                    "is_animal": False,
                    "has_vendor_list": True,
                    "is_squad_leader": True,
                    "has_dialogue": True,
                    "faction": "Trade Ninjas",
                    "disposition": "neutral",
                    "distance": 82.0,
                    "camera_bearing_degrees": -25.0,
                }
            ]
        }
    )

    changes = OutcomeRecorder._telemetry_changes(before, after)

    assert "distance to Barman: 96.00 -> 82.00 (14.00 closer)" in changes
    assert "camera bearing to Barman: -70.0 -> -25.0 degrees" in changes


def test_displacement_without_new_choices_is_not_progress() -> None:
    """A move that reveals nothing is a no-op, however far it travelled.

    Live run live-trade-surface-20260729-r1 assessed five blind
    `move_in_direction` hops as `changed` because the actor's coordinates and
    the option's own pause/speed transitions differed. The planner was told
    five times that it had produced an observed change while the choice set
    never moved, and it kept walking.
    """

    receipt = ActionReceipt(
        action=MoveInDirectionAction(
            bearing_degrees=270.0,
            distance_units=100.0,
            expected_effect="Move west to explore The Hub for the bar.",
        ),
        accepted=True,
        executed=True,
        dry_run=False,
    )

    assessment, feedback = OutcomeRecorder._assess_outcome(
        receipt,
        TelemetrySnapshot(),
        visual_change=0.6,
        telemetry_changes=[
            TelemetryChange("paused: True -> False", decision_relevant=False),
            TelemetryChange("speed: 0.0 -> 1.0", decision_relevant=False),
            TelemetryChange("Puhat moved 103.69 world units", decision_relevant=False),
        ],
        movement_distance=103.69,
    )

    assert assessment == "no_op"
    assert "moved" in feedback
    assert "do not repeat" in feedback.lower()


def test_displacement_that_reveals_a_new_choice_is_progress() -> None:
    receipt = ActionReceipt(
        action=MoveInDirectionAction(
            bearing_degrees=0.0,
            distance_units=50.0,
            expected_effect="Move north to search for the bar.",
        ),
        accepted=True,
        executed=True,
        dry_run=False,
    )

    assessment, _ = OutcomeRecorder._assess_outcome(
        receipt,
        TelemetrySnapshot(),
        visual_change=0.6,
        telemetry_changes=[
            TelemetryChange("Puhat moved 49.10 world units", decision_relevant=False),
            TelemetryChange("visible entities appeared: Hesric"),
        ],
        movement_distance=49.10,
    )

    assert assessment == "changed"


def test_world_time_transition_alone_is_not_progress() -> None:
    receipt = ActionReceipt(
        action=PauseAction(paused=True),
        accepted=True,
        executed=True,
        dry_run=False,
    )

    assessment, feedback = OutcomeRecorder._assess_outcome(
        receipt,
        TelemetrySnapshot(),
        visual_change=0.0,
        telemetry_changes=[
            TelemetryChange("paused: False -> True", decision_relevant=False),
            TelemetryChange("speed: 1.0 -> 0.0", decision_relevant=False),
        ],
        movement_distance=0.0,
    )

    assert assessment == "no_op"
    assert "world time" in feedback.lower()


def test_telemetry_changes_mark_mechanical_deltas_as_not_decision_relevant() -> None:
    before = TelemetrySnapshot.model_validate(
        {
            "game": {"paused": True, "speed_multiplier": 0.0},
            "roster": [
                {
                    "id": "char-puhat",
                    "name": "Puhat",
                    "position": {"x": 0.0, "y": 0.0, "z": 0.0},
                }
            ],
            "primary_character_id": "char-puhat",
            "selected_character_ids": ["char-puhat"],
        }
    )
    after = TelemetrySnapshot.model_validate(
        {
            "game": {"paused": False, "speed_multiplier": 1.0},
            "roster": [
                {
                    "id": "char-puhat",
                    "name": "Puhat",
                    "position": {"x": 0.0, "y": 0.0, "z": 50.0},
                }
            ],
            "primary_character_id": "char-puhat",
            "selected_character_ids": ["char-puhat"],
        }
    )

    changes = OutcomeRecorder._telemetry_changes_detailed(before, after)
    relevant = {change.label for change in changes if change.decision_relevant}
    mechanical = {change.label for change in changes if not change.decision_relevant}

    assert mechanical == {
        "paused: True -> False",
        "speed: 0.0 -> 1.0",
        "Puhat moved 50.00 world units",
    }
    assert not relevant
    assert [change.label for change in changes] == OutcomeRecorder._telemetry_changes(
        before,
        after,
    )


def test_selection_set_change_is_progress_when_primary_character_is_unchanged() -> None:
    """Pin the fresh KAE 03 group-to-singleton live-selection regression."""

    flashbox = "char-flashbox"
    swiff = "char-swiff"
    before = TelemetrySnapshot.model_validate(
        {
            "roster": [
                {"id": flashbox, "name": "Flashbox"},
                {"id": swiff, "name": "Swiff"},
            ],
            "primary_character_id": flashbox,
            "selected_character_ids": [flashbox, swiff],
        }
    )
    after = TelemetrySnapshot.model_validate(
        {
            "roster": [
                {"id": flashbox, "name": "Flashbox"},
                {"id": swiff, "name": "Swiff"},
            ],
            "primary_character_id": flashbox,
            "selected_character_ids": [flashbox],
        }
    )

    changes = OutcomeRecorder._telemetry_changes_detailed(before, after)
    assessment, _ = OutcomeRecorder._assess_outcome(
        ActionReceipt(
            action=SelectSquadMemberExactAction(target_id=flashbox),
            accepted=True,
            executed=True,
            dry_run=False,
            causal_revision_advanced=True,
        ),
        after,
        visual_change=0.007,
        telemetry_changes=changes,
        movement_distance=0.0,
    )

    assert [change.label for change in changes] == [
        "selected characters: ['char-flashbox', 'char-swiff'] -> ['char-flashbox']"
    ]
    assert changes[0].decision_relevant is True
    assert assessment == "changed"

    reordered = before.model_copy(
        update={"selected_character_ids": [swiff, flashbox]}
    )
    assert OutcomeRecorder._telemetry_changes(before, reordered) == []


def test_telemetry_changes_name_nutrition_by_its_model_facing_meaning() -> None:
    before = TelemetrySnapshot.model_validate(
        {
            "roster": [{"id": "char-hep", "name": "Hep", "hunger": 2.8}],
            "primary_character_id": "char-hep",
            "selected_character_ids": ["char-hep"],
        }
    )
    after = TelemetrySnapshot.model_validate(
        {
            "roster": [{"id": "char-hep", "name": "Hep", "hunger": 2.6}],
            "primary_character_id": "char-hep",
            "selected_character_ids": ["char-hep"],
        }
    )

    labels = OutcomeRecorder._telemetry_changes(before, after)

    assert "Hep nutrition reserve: 2.80 -> 2.60" in labels
    assert not any("hunger" in label for label in labels)


def test_telemetry_changes_report_building_exit_targeted_route_and_squadmate_state() -> None:
    before = TelemetrySnapshot.model_validate(
        {
            "roster": [
                {
                    "id": "char-puhat",
                    "name": "Puhat",
                    "indoors": True,
                    "position": {"x": 0.0, "y": 0.0, "z": 0.0},
                },
                {
                    "id": "char-swiff",
                    "name": "Swiff",
                    "indoors": True,
                    "position": {"x": 20.0, "y": 0.0, "z": 0.0},
                    "inventory": [],
                },
            ],
            "primary_character_id": "char-puhat",
            "selected_character_ids": ["char-puhat"],
            "nearby_entities": [
                {
                    "id": "npc-hobbs",
                    "name": "Hobbs",
                    "kind": "character",
                    "is_animal": False,
                    "has_vendor_list": False,
                    "is_squad_leader": False,
                    "has_dialogue": True,
                    "distance": 40.0,
                }
            ],
        }
    )
    after = TelemetrySnapshot.model_validate(
        {
            "roster": [
                {
                    "id": "char-puhat",
                    "name": "Puhat",
                    "indoors": False,
                    "position": {"x": 15.0, "y": 0.0, "z": 0.0},
                },
                {
                    "id": "char-swiff",
                    "name": "Swiff",
                    "indoors": False,
                    "position": {"x": 20.0, "y": 0.0, "z": 0.0},
                    "inventory": [
                        {
                            "name": "Dried Gristle Flaps",
                            "quantity": 1,
                            "section": "main",
                            "equipped": False,
                        }
                    ],
                },
            ],
            "primary_character_id": "char-puhat",
            "selected_character_ids": ["char-puhat"],
            "nearby_entities": [
                {
                    "id": "npc-hobbs",
                    "name": "Hobbs",
                    "kind": "character",
                    "is_animal": False,
                    "has_vendor_list": False,
                    "is_squad_leader": False,
                    "has_dialogue": True,
                    "distance": 25.0,
                }
            ],
        }
    )

    untargeted = OutcomeRecorder._telemetry_changes(before, after)
    assert "Puhat indoors: True -> False" in untargeted
    assert "Swiff indoors: True -> False" in untargeted
    assert "Swiff inventory: +1 Dried Gristle Flaps" in untargeted
    assert not any(label.startswith("distance to Hobbs") for label in untargeted)

    targeted_npc = OutcomeRecorder._telemetry_changes(
        before,
        after,
        target_id="npc-hobbs",
    )
    assert "distance to Hobbs: 40.00 -> 25.00 (15.00 closer)" in targeted_npc

    targeted_squadmate = OutcomeRecorder._telemetry_changes(
        before,
        after,
        target_id="char-swiff",
    )
    assert "distance to Swiff: 20.00 -> 5.00 (15.00 closer)" in targeted_squadmate



def test_a_recorded_outcome_remembers_the_game_session_it_happened_in(
    tmp_path: Path,
) -> None:
    """Without this stamp, evidence outlives the world a load discarded.

    `run_id` is unchanged by a load, so it cannot answer "is this outcome still
    true?" once the agent can quickload for itself. The session is the only
    thing that rotates.
    """

    session = "session-AAAA0000AAAA0000-0000000000000002"

    class SessionEnvironment(AgentEnvironment):
        def observation(self) -> Observation:
            return Observation(
                run_id="session-run",
                step_index=0,
                mode="live",
                world_revision=WorldStateRevision(
                    telemetry_sequence=3,
                    capability_epoch=1,
                ),
                telemetry=TelemetrySnapshot(
                    sequence=3,
                    identity_session_id=session,
                    capabilities=["game.pause", "game.time"],
                    game=GameState(loaded=True, paused=True, elapsed_minutes=0.0),
                ),
                telemetry_age_seconds=0.0,
            )

        async def reset(self, *, seed: int | None = None) -> Observation:
            del seed
            return self.observation()

        async def observe(self) -> Observation:
            return self.observation()

        async def step(self, action: Action) -> Transition:
            return Transition(
                receipt=ActionReceipt(
                    action=action,
                    accepted=True,
                    executed=True,
                    dry_run=False,
                ),
                observation=self.observation(),
                terminated=isinstance(action, StopAction),
            )

        async def close(self) -> FinalSafeStateOutcome:
            return FinalSafeStateOutcome(
                status=FinalSafeStateStatus.PAUSE_CONFIRMED,
                reason="Confirmed by the test.",
                initial_sequence=3,
                confirmed_sequence=4,
            )

    class PausePlanner(Planner):
        async def decide(self, observation: Observation) -> PlanEnvelope:
            return one_step_plan(
                PauseAction(paused=True),
                observation,
                objective="Exercise one recorded outcome.",
                plan_id="pause-plan",
            )

    async def scenario() -> None:
        logger = SessionLogger(tmp_path / "session.jsonl", "session-run")
        environment = SessionEnvironment()
        runtime = AgentRuntime(
            run_id="session-run",
            environment=environment,
            operation_port=operation_port(environment),
            planner=PausePlanner(),
            policy=OperationPolicy(
                SafetyConfig(allow_action_kinds=["pause"], max_actions_per_minute=500),
            ),
            reflexes=ReflexEngine(),
            logger=logger,
            memory=None,
            memory_limit=0,
            minimum_memory_salience=0.0,
        )
        try:
            await runtime.run(max_steps=1)
        finally:
            logger.close()

        events = [
            json.loads(line) for line in (tmp_path / "session.jsonl").read_text().splitlines()
        ]
        outcomes = [e for e in events if e["event_type"] == "action_outcome"]
        assert outcomes, "expected one recorded action outcome"
        assert outcomes[0]["payload"]["identity_session_id"] == session

    asyncio.run(scenario())



def test_outcome_recorder_reports_platoon_reassignment_and_active_tab_changes() -> None:
    before = TelemetrySnapshot.model_validate(
        {
            "roster": [
                {"id": "char-zill", "name": "Zill", "platoon_id": "platoon-0"},
                {"id": "char-slowline", "name": "Slowline", "platoon_id": "platoon-0"},
                {"id": "char-ruka", "name": "Ruka", "platoon_id": "platoon-1"},
            ],
            "platoons": [
                {
                    "id": "platoon-0",
                    "name": "Nameless_0",
                    "member_ids": ["char-zill", "char-slowline"],
                },
                {"id": "platoon-1", "name": "Nameless_1", "member_ids": ["char-ruka"]},
            ],
            "platoons_complete": True,
            "active_platoon_id": "platoon-1",
            "primary_character_id": "char-zill",
            "selected_character_ids": ["char-zill"],
        }
    )
    after = TelemetrySnapshot.model_validate(
        {
            "roster": [
                {"id": "char-zill", "name": "Zill", "platoon_id": "platoon-0"},
                {"id": "char-slowline", "name": "Slowline", "platoon_id": "platoon-0"},
                {"id": "char-ruka", "name": "Ruka", "platoon_id": "platoon-0"},
            ],
            "platoons": [
                {
                    "id": "platoon-0",
                    "name": "Nameless_0",
                    "member_ids": ["char-zill", "char-slowline", "char-ruka"],
                },
            ],
            "platoons_complete": True,
            "active_platoon_id": "platoon-0",
            "primary_character_id": "char-zill",
            "selected_character_ids": ["char-zill"],
        }
    )
    changes = OutcomeRecorder._telemetry_changes(before, after, target_id="char-ruka")
    assert "active platoon: 'platoon-1' -> 'platoon-0'" in changes
    assert "platoon count: 2 -> 1" in changes
    assert "Ruka platoon: 'platoon-1' -> 'platoon-0'" in changes
