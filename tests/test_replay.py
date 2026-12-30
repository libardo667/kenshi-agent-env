"""Playing a recorded run back to an agent that chooses for itself."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from operation_test_support import execute_operation
from test_demo import play

from kenshi_agent.affordances import offered_affordances
from kenshi_agent.cli import main
from kenshi_agent.config import PlanningConfig
from kenshi_agent.core.observation import Observation
from kenshi_agent.core.operation import ControlMode, WaitAction
from kenshi_agent.core.world import WorldStateRevision
from kenshi_agent.env.replay import ReplayEnvironment
from kenshi_agent.planners.base import PlannerOutput
from kenshi_agent.planners.heuristic import HeuristicPlanner
from kenshi_agent.planners.plan_proposal import compile_plan_proposal

Events = list[dict[str, Any]]


@pytest.fixture(scope="module")
def recorded(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Events]:
    work = tmp_path_factory.mktemp("recorded")
    code, events = play(work)
    assert code == 0
    return work, events


def replay(
    work: Path, log: Path, name: str, *, steps: int = 60, **safety: Any
) -> tuple[int, Events]:
    config = yaml.safe_load((work / "config.yaml").read_text())
    config["paths"]["runs_dir"] = str(log.parent / "replays")
    config["paths"]["memory_db"] = str(log.parent / f"{name}.sqlite3")
    config["safety"].update(safety)
    path = log.parent / f"{name}.yaml"
    path.write_text(yaml.safe_dump(config))
    code = main(
        ["run", "--config", str(path), "--mode", "replay", "--log", str(log)]
        + ["--run-id", name, "--steps", str(steps)]
    )
    return code, read(log.parent / "replays" / name / "events.jsonl")


def read(log: Path) -> Events:
    return [json.loads(line) for line in log.read_text().splitlines()]


def write(log: Path, events: Events) -> Path:
    log.write_text("".join(json.dumps(event) + "\n" for event in events))
    return log


def of(events: Events, kind: str) -> list[dict[str, Any]]:
    return [event["payload"] for event in events if event["event_type"] == kind]


def asked_at(events: Events) -> list[int]:
    return [
        call["world_revision"]["telemetry_sequence"]
        for call in of(events, "strategic_planner_call")
    ]


def chosen(events: Events) -> list[dict[str, Any]]:
    return [outcome["action"] for outcome in of(events, "action_outcome")]


@pytest.mark.parametrize("thinks_for", [0.0, 0.1])
def test_the_same_rules_make_the_same_choices_in_the_same_places(
    recorded: tuple[Path, Events],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    thinks_for: float,
) -> None:
    work, original = recorded
    decide = HeuristicPlanner.decide

    async def slowly(self: HeuristicPlanner, observation: Observation) -> PlannerOutput:
        await asyncio.sleep(thinks_for)
        return await decide(self, observation)

    monkeypatch.setattr(HeuristicPlanner, "decide", slowly)
    log = write(tmp_path / "events.jsonl", original)
    code, again = replay(work, log, "again")

    assert code == 0
    assert asked_at(again) == asked_at(original)
    assert chosen(again) == chosen(original)
    assert of(again, "run_finished")[0]["stop_reason"] == (
        of(original, "run_finished")[0]["stop_reason"]
    )
    # What was seen on the way was seen again, not skipped over.
    seen = [
        [o["world_revision"]["telemetry_sequence"] for o in of(events, "observation")]
        for events in (original, again)
    ]
    assert set(seen[1]) == {sequence for sequence in seen[0] if sequence <= asked_at(again)[-1]}


def test_nothing_in_a_replay_is_carried_out_or_claimed_to_be(
    recorded: tuple[Path, Events], tmp_path: Path
) -> None:
    work, original = recorded
    _, again = replay(work, write(tmp_path / "events.jsonl", original), "again")

    receipts = of(again, "action_receipt")
    assert len(receipts) == len(of(original, "action_receipt")) > 10
    assert not any(receipt["executed"] for receipt in receipts)
    assert {outcome["assessment"] for outcome in of(again, "action_outcome")} == {"not_executed"}


def test_the_rate_limit_on_input_does_not_hold_up_orders_that_send_none(
    recorded: tuple[Path, Events], tmp_path: Path
) -> None:
    work, original = recorded
    log = write(tmp_path / "events.jsonl", original)
    _, again = replay(work, log, "again", max_actions_per_minute=12)

    assert chosen(again) == chosen(original)


def test_an_agent_that_never_stops_is_stopped_by_the_end_of_the_recording(
    recorded: tuple[Path, Events], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def anything(self: HeuristicPlanner, observation: Observation) -> PlannerOutput:
        offer = next(
            offer
            for offer in offered_affordances(observation)
            if offer.operation_kind in {"pause", "set_speed"}
        )
        return compile_plan_proposal(
            {
                "objective": "Do anything at all.",
                "steps": [{"selection": {"semantic": offer.semantic}}],
            },
            observation=observation,
            context_id="anything",
            planning=PlanningConfig(),
        ).plan

    monkeypatch.setattr(HeuristicPlanner, "decide", anything)
    work, original = recorded
    code, again = replay(work, write(tmp_path / "events.jsonl", original), "again")

    assert code == 0
    assert asked_at(again) == asked_at(original)
    finished = of(again, "run_finished")[0]
    assert finished["terminated"]
    assert "The recording ends here." in finished["stop_reason"]


def test_a_plan_the_recording_does_not_follow_goes_back_to_the_agent(
    recorded: tuple[Path, Events], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Live, three failures in a row end the run. Here they are nobody's fault."""

    work, original = recorded
    events = json.loads(json.dumps(original))
    for payload in of(events, "observation"):
        payload["telemetry"]["game"].update(paused=True, speed_multiplier=0.0)
    told: list[str | None] = []
    decide = HeuristicPlanner.decide

    async def listen(self: HeuristicPlanner, observation: Observation) -> PlannerOutput:
        told.append(observation.planner_feedback)
        # Unpauses, and then sets the speed of a game it takes to be running.
        return await decide(self, observation)

    monkeypatch.setattr(HeuristicPlanner, "decide", listen)
    code, again = replay(work, write(tmp_path / "events.jsonl", events), "again")

    assert code == 0
    assert asked_at(again) == asked_at(original)
    assert told[0] is None
    assert all("does not follow your orders" in (words or "") for words in told[1:])
    assert "The recording ends here." in of(again, "run_finished")[0]["stop_reason"]


@pytest.mark.parametrize("unusable", range(3))
def test_an_answer_that_cannot_be_used_is_an_answer_all_the_same(
    recorded: tuple[Path, Events],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    unusable: int,
) -> None:
    """The recorded run would have moved on, and so does the recording."""

    work, original = recorded
    asked_about: list[int | None] = []
    decide = HeuristicPlanner.decide

    async def stumble(self: HeuristicPlanner, observation: Observation) -> PlannerOutput:
        asked_about.append(observation.world_revision.telemetry_sequence)
        if len(asked_about) == unusable + 1:
            raise ValueError("Not an answer.")
        return await decide(self, observation)

    monkeypatch.setattr(HeuristicPlanner, "decide", stumble)
    replay(work, write(tmp_path / "events.jsonl", original), "again")

    assert asked_about == asked_at(original)


def test_what_befell_the_squad_on_the_way_is_told(
    recorded: tuple[Path, Events], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Knocked out and up again within one order, so no question shows it."""

    work, original = recorded
    events = json.loads(json.dumps(original))
    first, second = asked_at(events)[1:3]
    halfway = next(
        payload
        for payload in of(events, "observation")
        if payload["world_revision"]["telemetry_sequence"] == (first + second) // 2
    )
    halfway["telemetry"]["roster"][0]["conscious"] = False
    told: dict[int, str | None] = {}
    decide = HeuristicPlanner.decide

    async def listen(self: HeuristicPlanner, observation: Observation) -> PlannerOutput:
        sequence = observation.world_revision.telemetry_sequence
        assert sequence is not None
        told[sequence] = observation.planner_feedback
        return await decide(self, observation)

    monkeypatch.setattr(HeuristicPlanner, "decide", listen)
    _, again = replay(work, write(tmp_path / "events.jsonl", events), "again")

    assert "lost consciousness" in (told[second] or "")
    assert [at for at, words in told.items() if words] == [second]
    assert asked_at(again) == asked_at(original)


def test_an_emergency_that_is_over_does_not_use_up_a_choice(
    recorded: tuple[Path, Events], tmp_path: Path
) -> None:
    """Live, the clock would be stopped for this before the agent is asked."""

    work, original = recorded
    events = json.loads(json.dumps(original))
    for payload in of(events, "observation"):
        if payload["world_revision"]["telemetry_sequence"] >= asked_at(events)[2]:
            assert payload["telemetry"]["game"]["paused"] is False
            payload["telemetry"]["roster"][0]["getting_eaten"] = True
    _, again = replay(work, write(tmp_path / "events.jsonl", events), "again")

    assert asked_at(again) == asked_at(original)
    assert chosen(again) == chosen(original)


def seen(sequence: int) -> dict[str, Any]:
    observation = Observation(
        run_id="source",
        step_index=sequence,
        mode="mock",
        control_mode=ControlMode.NATIVE_ASSISTED,
        world_revision=WorldStateRevision(
            frame_sequence=sequence, observed_at_monotonic=float(sequence)
        ),
    )
    return {"event_type": "observation", "payload": observation.model_dump(mode="json")}


def asked(sequence: int, source: str = "planner") -> dict[str, Any]:
    revision = seen(sequence)["payload"]["world_revision"]
    return {
        "event_type": "strategic_planner_call",
        "payload": {"source": source, "world_revision": revision},
    }


def step(name: str) -> dict[str, Any]:
    plan, _, step_id = name.partition(".")
    return {
        "event_type": "plan_step_started",
        "payload": {"plan_id": plan, "plan_version": 1, "step_id": step_id},
    }


def decision(source: str) -> dict[str, Any]:
    return {"event_type": "decision", "payload": {"source": source}}


@pytest.mark.parametrize(
    ("events", "places"),
    [
        pytest.param([seen(0), seen(1), seen(2)], [0, 1, 2], id="nothing but observations"),
        pytest.param(
            [seen(0), seen(1), asked(0), step("a.1"), seen(2), seen(3)],
            [0, 3],
            id="the world moved on while the agent thought",
        ),
        pytest.param(
            [seen(0), asked(0), step("a.1"), seen(1), seen(2), step("a.2"), seen(3), seen(4)],
            [0, 2, 4],
            id="a plan of two steps",
        ),
        pytest.param(
            [seen(0), asked(0), step("a.1"), seen(1), step("a.1"), seen(2), asked(2)],
            [0, 2, 2],
            id="a step tried twice is one choice",
        ),
        pytest.param(
            [seen(0), asked(0), step("a.1"), seen(1), asked(1, "concurrent_option"), seen(2)]
            + [step("a.2"), seen(3)],
            [0, 2, 3],
            id="planning ahead does not interrupt",
        ),
        pytest.param(
            [seen(0), asked(0), step("a.1"), seen(1), decision("reflex"), step("r.1")]
            + [seen(2), asked(2), decision("planner"), step("b.1"), seen(3)],
            [0, 2, 3],
            id="a reflex was not the agent's choice",
        ),
        pytest.param(
            [seen(0), asked(0), seen(1), asked(1), step("a.1"), seen(2)],
            [0, 1, 2],
            id="an answer that could not be used",
        ),
        pytest.param(
            [seen(0), asked(0), step("a.1"), asked(0), step("b.1"), seen(1), seen(2)]
            + [asked(2), step("c.1"), seen(3)],
            [0, 2, 3],
            id="an order passes over what was only looked up",
        ),
        pytest.param(
            [seen(0), asked(0), step("a.1"), seen(1), asked(1)],
            [0, 1, 1],
            id="the recorded agent was asked and never answered",
        ),
    ],
)
def test_orders_lead_from_one_recorded_choice_to_the_next(
    tmp_path: Path, events: Events, places: list[int]
) -> None:
    path = write(tmp_path / "events.jsonl", events)

    async def scenario() -> list[int]:
        environment = ReplayEnvironment(path)
        first = await environment.reset()
        assert first.mode == "replay"
        assert first.control_mode == environment.control_mode == ControlMode.NATIVE_ASSISTED
        visited = [first.step_index]
        while True:
            transition = await execute_operation(environment, WaitAction(seconds=0.1))
            assert transition.receipt.dry_run and not transition.receipt.executed
            visited.append(transition.observation.step_index)
            # Holding still is not moving on, however often anybody looks.
            assert (await environment.observe()) == (await environment.observe())
            if transition.terminated:
                return visited

    assert asyncio.run(scenario()) == places


def test_looking_something_up_leaves_the_recorded_order_still_to_come(tmp_path: Path) -> None:
    events = [seen(0), asked(0), step("a.1"), asked(0), step("b.1"), seen(1), asked(1)]
    environment = ReplayEnvironment(write(tmp_path / "events.jsonl", events))

    assert environment.to_next_choice(later=False) == []
    assert not environment.at_end
    assert [o.step_index for o in environment.to_next_choice(later=False)] == [1]
    assert not environment.at_end


def test_a_digest_log_is_refused(tmp_path: Path) -> None:
    path = write(
        tmp_path / "events.jsonl",
        [{"event_type": "observation", "payload": {"digest": True}}],
    )
    with pytest.raises(ValueError, match="log_full_observations"):
        ReplayEnvironment(path)
