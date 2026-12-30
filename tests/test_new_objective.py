"""Replacing what a run is for while it is going."""

from __future__ import annotations

import asyncio
import json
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
    read_events,
    runtime_for,
)

from kenshi_agent.core.lifecycle import MonitorDisposition
from kenshi_agent.core.observation import Observation
from kenshi_agent.core.operation import Action, ControlMode
from kenshi_agent.objective_inbox import OBJECTIVE_FILE, ObjectiveInbox
from kenshi_agent.planners.base import Planner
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


def run_errand(tmp_path: Path, planner_for: Any) -> tuple[Errand, Any]:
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
        runtime.coordinator.objective_inbox = ObjectiveInbox(tmp_path, poll_seconds=0.0)
        waiting_for = (
            planner.thinking if isinstance(planner, ThinkingPlanner) else environment.under_way
        )
        try:
            run = asyncio.create_task(runtime.run(max_steps=4))
            sent = False
            for _ in range(2000):
                if waiting_for.is_set() and not sent:
                    send(tmp_path, SECOND)
                    sent = True
                pump_clock.advance(0.1)
                # The inbox is read on another thread.
                early = environment.observations_under_way < 30
                await asyncio.sleep(0.001 if sent and early else 0)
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
    store.set_objective(SECOND, request_id="two")
    assert store.news is None, "the same words again are not news"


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
