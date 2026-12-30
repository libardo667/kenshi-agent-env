"""Replacing what a run is for while it is going."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from test_continuous_runtime import (
    UNDER_WAY_ACTIONS,
    FakeClock,
    ManualPumpClock,
    SquadUnderWayEnvironment,
    SquadUnderWayPlanner,
    ThinkingPlanner,
    ThreatResponseEnvironment,
    ThreatResponsePlanner,
    read_events,
    runtime_for,
)

from kenshi_agent.core.lifecycle import MonitorDisposition
from kenshi_agent.core.observation import Observation
from kenshi_agent.core.operation import Action, ControlMode
from kenshi_agent.objective_inbox import OBJECTIVE_FILE, NewObjective, ObjectiveInbox
from kenshi_agent.planners.base import Planner, PlannerOutput
from kenshi_agent.world_state import WorldStateStore

FIRST = "Mine copper"
SECOND = "Buy food for everyone"


def send(run_dir: Path, objective: str, request_id: str = "one") -> None:
    (run_dir / OBJECTIVE_FILE).write_text(
        json.dumps({"request_id": request_id, "objective": objective}), encoding="utf-8"
    )


class Errand(SquadUnderWayEnvironment):
    """The environment goes on repeating the objective the run started with."""

    def __init__(self, *, clock: FakeClock) -> None:
        super().__init__(clock=clock, trouble=None)

    def observation(self) -> Observation:
        return super().observation().model_copy(update={"objective": FIRST})


class WatchedInbox(ObjectiveInbox):
    """The file is read on another thread, which takes as long as it takes."""

    def __init__(self, run_dir: Path) -> None:
        super().__init__(run_dir, poll_seconds=0.0)
        self.delivered = asyncio.Event()

    async def follow(self, deliver: Callable[[NewObjective], None]) -> None:
        def and_say_so(new: NewObjective) -> None:
            deliver(new)
            self.delivered.set()

        await super().follow(and_say_so)


def run_errand(
    tmp_path: Path, planner_for: Any, *, max_steps: int = 4, attacked: bool = False
) -> tuple[Errand, Any]:
    async def scenario() -> tuple[Errand, Any]:
        clock = FakeClock()
        pump_clock = ManualPumpClock()
        environment = Errand(clock=clock)
        planner: Planner = planner_for(environment)
        runtime, logger = runtime_for(
            tmp_path,
            environment,
            planner,
            clock,
            observation_pump_enabled=True,
            observation_clock=pump_clock,
            concurrent_option_planning_enabled=False,
            control_mode=ControlMode.NATIVE_ASSISTED,
            max_native_assisted_actions_per_plan=1,
            require_paused_between_actions=False,
        )
        inbox = WatchedInbox(tmp_path)
        runtime.coordinator.objective_inbox = inbox
        waiting_for = (
            planner.thinking if isinstance(planner, ThinkingPlanner) else environment.under_way
        )
        try:
            run = asyncio.create_task(runtime.run(max_steps=max_steps))
            sent = False
            for _ in range(2000):
                if waiting_for.is_set() and attacked and not environment.zill_fighting:
                    environment.zill_fighting = True
                    waiting_for.clear()
                elif waiting_for.is_set() and not sent:
                    send(tmp_path, SECOND)
                    sent = True
                    # Nothing happens in the world until it has arrived.
                    await asyncio.wait_for(inbox.delivered.wait(), timeout=30.0)
                pump_clock.advance(0.1)
                await asyncio.sleep(0)
                if run.done():
                    break
            await asyncio.wait_for(run, timeout=2.0)
        finally:
            logger.close()
        return environment, planner

    return asyncio.run(scenario())


def assert_asked_about_the_new_one(environment: Errand, shown: list[Observation]) -> None:
    assert [item.objective for item in shown] == [FIRST, SECOND]
    assert "you were given a new objective" in (shown[1].planner_feedback or "")
    # Nothing dangerous happened, so the clock is left as the agent had it.
    assert environment.paused is False
    assert "pause" not in [action.kind for action in environment.actions]


@pytest.mark.parametrize("action", UNDER_WAY_ACTIONS)
def test_a_new_objective_ends_a_walk_or_a_wait(tmp_path: Path, action: Action) -> None:
    environment, planner = run_errand(
        tmp_path, lambda environment: SquadUnderWayPlanner(environment, action)
    )

    assert not environment.finished.is_set()
    assert_asked_about_the_new_one(environment, planner.shown)
    assert [item.disposition for item in planner.shown[1].recent_plan_outcomes] == ["handed_back"]
    # The agent was asked again. Nothing about the order itself failed.
    assert planner.shown[1].recent_action_outcomes[-1].semantic_status == "interrupted"
    if action.kind == "move_in_direction":
        dispositions = [
            event["payload"]["evidence"]["monitor_disposition"]
            for event in read_events(tmp_path / "events.jsonl")
            if event["event_type"] == "order_disposition_observed"
        ]
        assert dispositions[0] == MonitorDisposition.DETACHED_ON_NEW_OBJECTIVE.value


def test_a_new_objective_reaches_an_agent_that_is_thinking(tmp_path: Path) -> None:
    environment, planner = run_errand(tmp_path, lambda _: ThinkingPlanner(2))

    assert planner.given_up
    assert environment.actions == []
    assert_asked_about_the_new_one(environment, planner.shown)
    cancelled = [
        event["payload"]["cause"]
        for event in read_events(tmp_path / "events.jsonl")
        if event["event_type"] == "strategic_planner_cancelled"
    ]
    assert cancelled == ["new_objective"]


def test_nothing_older_can_undo_a_new_objective() -> None:
    environment = Errand(clock=FakeClock())
    store = WorldStateStore()
    before = store.publish(environment.observation()).observation
    assert store.news is None

    store.set_objective(SECOND, request_id="one")
    assert store.news == "you were given a new objective"
    # Decorated for a planner before the change, and published by a world that
    # was only ever told the first one.
    assert store.decorate_latest(before).objective == SECOND
    environment.sequence += 1
    current = store.publish(environment.observation()).observation
    assert current.objective == SECOND
    assert store.latest is not None and store.latest.objective == SECOND

    store.told(before)
    assert store.news is not None, "it was asked about the old one"
    store.told(current)
    assert store.news is None
    assert store.unanswered == "you were given a new objective"
    store.answered()
    assert store.unanswered is None


def test_the_inbox_hands_over_each_objective_once(tmp_path: Path) -> None:
    inbox = ObjectiveInbox(tmp_path)
    assert inbox.take() is None

    send(tmp_path, SECOND)
    taken = inbox.take()
    assert taken is not None and taken.objective == SECOND
    assert inbox.take() is None

    (tmp_path / OBJECTIVE_FILE).write_text('{"request_id": "two", "obj')
    assert inbox.take() is None
    send(tmp_path, SECOND, "two")
    assert inbox.take() is not None


def shown_requests(store: WorldStateStore) -> list[object]:
    return [
        event.payload["request_id"]
        for event in store.events(event_type="objective_shown")
    ]


def test_an_objective_counts_as_given_once_the_agent_is_asked_with_it() -> None:
    environment = Errand(clock=FakeClock())
    store = WorldStateStore()
    before = store.publish(environment.observation()).observation
    store.set_objective(SECOND, request_id="one")
    store.told(before)
    assert shown_requests(store) == []

    assert store.latest is not None
    store.told(store.latest)
    store.told(store.latest)
    assert shown_requests(store) == ["one"]
    # The same words again: the agent already has them, and nobody is disturbed.
    store.set_objective(SECOND, request_id="two")
    assert store.news is None
    assert shown_requests(store) == ["one", "two"]


def test_a_run_that_ends_first_never_says_the_agent_was_given_it(tmp_path: Path) -> None:
    _, planner = run_errand(
        tmp_path,
        lambda environment: SquadUnderWayPlanner(environment, UNDER_WAY_ACTIONS[0].values[0]),
        max_steps=1,
    )

    assert [item.objective for item in planner.shown] == [FIRST]
    recorded = (tmp_path / "events.jsonl").read_text(encoding="utf-8")
    assert "objective_changed" in recorded
    assert "objective_shown" not in recorded


class ReconsideringPlanner(ThinkingPlanner):
    """Never finishes the first two answers, then stops."""

    async def decide(self, observation: Observation) -> PlannerOutput:
        if len(self.shown) < 2:
            self.shown.append(observation)
            self.thinking.set()
            await self.ready.wait()
        return await super().decide(observation)


def test_a_dropped_question_does_not_drop_what_it_was_about(tmp_path: Path) -> None:
    """Whoever watches a fight start is likely to send something at once."""

    _, planner = run_errand(tmp_path, lambda _: ReconsideringPlanner(2), attacked=True)

    assert len(planner.shown) == 3
    assert "Zill got into a fight" in (planner.shown[1].planner_feedback or "")
    last = planner.shown[2].planner_feedback or ""
    assert "Zill got into a fight" in last
    assert "you were given a new objective" in last


def test_a_new_objective_ends_a_fight_response_which_pauses_as_it_always_does(
    tmp_path: Path,
) -> None:
    """Telling somebody to run is most useful in the middle of a fight."""

    async def scenario() -> tuple[ThreatResponseEnvironment, ThreatResponsePlanner]:
        clock = FakeClock()
        pump_clock = ManualPumpClock()
        environment = ThreatResponseEnvironment(clock=clock)
        planner = ThreatResponsePlanner()
        runtime, logger = runtime_for(
            tmp_path,
            environment,
            planner,
            clock,
            observation_pump_enabled=True,
            observation_clock=pump_clock,
            concurrent_option_planning_enabled=False,
            control_mode=ControlMode.NATIVE_ASSISTED,
            max_native_assisted_actions_per_plan=1,
        )
        try:
            run = asyncio.create_task(runtime.run(max_steps=3))
            await asyncio.wait_for(environment.response_started.wait(), timeout=1.0)
            store = runtime.coordinator._state_store
            assert store is not None
            store.set_objective(SECOND, request_id="one")
            for _ in range(12):
                pump_clock.advance(0.1)
                await asyncio.sleep(0)
            await asyncio.wait_for(run, timeout=2.0)
        finally:
            logger.close()
        return environment, planner

    environment, planner = asyncio.run(scenario())
    assert planner.calls == 2
    assert environment.paused is True
    outcome = next(
        event["payload"]
        for event in read_events(tmp_path / "events.jsonl")
        if event["event_type"] == "plan_outcome"
    )
    assert "you were given a new objective" in json.dumps(outcome)
    assert "handed_back" in json.dumps(outcome)
