"""The demo a visitor runs first, and the town it is set in."""

from __future__ import annotations

import asyncio
import json
import os
import random
from collections import Counter
from pathlib import Path
from typing import Any

import conftest
import pytest
import yaml
from operation_test_support import execute_operation

from kenshi_agent import application
from kenshi_agent.affordances import offered_affordances
from kenshi_agent.cli import main
from kenshi_agent.config import MockConfig, load_config
from kenshi_agent.core.observation import Observation
from kenshi_agent.core.operation import (
    Action,
    CloseActiveInterfaceAction,
    ControlMode,
    ExitCurrentBuildingAction,
    GoToPlaceAction,
    OpenTradeWindowAction,
    PauseAction,
    ProduceResourceOutputAction,
    StopAction,
    TransferItemAction,
)
from kenshi_agent.core.planning import PlannerDecision
from kenshi_agent.core.telemetry import NativeCommandStatus
from kenshi_agent.env.mock import (
    TOWN_CONTROL_CAPABILITIES,
    MockEnvironment,
    MockOperationPort,
)
from kenshi_agent.env.mock_town import MEAL, ORE, WANDERER_ID, MockTown
from kenshi_agent.planners.base import PlannerOutput
from kenshi_agent.planners.heuristic import HeuristicPlanner
from kenshi_agent.reflexes import ReflexEngine

ROOT = Path(__file__).resolve().parents[1]


def play(
    work: Path,
    *,
    arguments: tuple[str, ...] = (),
    supervisor: bool = True,
    **changes: Any,
) -> tuple[int, list[dict[str, Any]]]:
    """Run the config a visitor gets, looking around faster than they would."""

    config = yaml.safe_load((ROOT / "config/default.yaml").read_text())
    config["paths"].update(
        runs_dir=str(work / "runs"),
        prompt_file=str(ROOT / "prompts/planner_system.md"),
        topics_dir=str(ROOT / "prompts/topics"),
        memory_db=str(work / "memory.sqlite3"),
    )
    config["planning"]["observation_pump_seconds"] = 0.01
    config["runtime"]["log_full_observations"] = True
    config["mock"].update(changes)
    config["safety"]["supervisor_enabled"] = supervisor
    path = work / "config.yaml"
    path.write_text(yaml.safe_dump(config))
    code = main(["run", "--config", str(path), "--run-id", "demo", *arguments])
    log = work / "runs/demo/events.jsonl"
    return code, [json.loads(line) for line in log.read_text().splitlines()]


def last_town(events: list[dict[str, Any]]) -> dict[str, Any]:
    seen = [event["payload"] for event in events if event["event_type"] == "observation"]
    return seen[-1]["telemetry"]


def orders(events: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """Each order the town finished, with the answer it finished on."""

    answered: dict[str, tuple[str, str]] = {}
    for event in events:
        if event["event_type"] == "observation":
            commands = event["payload"]["telemetry"]["controller_commands"]["commands"]
            for command in commands:
                answered[command["command_id"]] = (command["command"], command["reason"])
    return list(answered.values())


def meals_in(telemetry: dict[str, Any]) -> int:
    return sum(
        item["quantity"]
        for item in telemetry["roster"][0]["inventory"]
        if item["name"] == MEAL
    )


def test_the_demo_earns_its_dinner(tmp_path: Path) -> None:
    code, events = play(tmp_path)

    assert code == 0
    town = last_town(events)
    assert meals_in(town) == 3
    # Twenty cats and two pieces of ore, less three meals.
    assert town["game"]["money"] == 20 + 2 * 92 - 3 * 67
    assert orders(events) == [
        ("produce_resource_output", "resource_output_ready_task_released"),
        ("produce_resource_output", "resource_output_ready_task_released"),
        ("open_trade_window", "trade_window_open"),
        ("transfer_item", "item_transferred"),
        ("close_active_interface", "active_interface_closed"),
        # It was open when they set out, and shut by the time they arrived.
        ("go_to_place", "place_door_reached"),
        ("go_to_place", "place_entered"),
        ("open_trade_window", "trade_window_open"),
        ("transfer_item", "item_transferred"),
        ("transfer_item", "item_transferred"),
        ("close_active_interface", "active_interface_closed"),
    ]
    assert not [event for event in events if event["event_type"] == "plan_rejected"]
    assert list((tmp_path / "runs/demo/frames").glob("*.png"))


def test_the_demo_is_not_a_script(tmp_path: Path) -> None:
    """With money, by day, the same rules skip the digging and use the store."""

    _, events = play(tmp_path, start_cats=500, start_minute_of_day=600)

    assert orders(events) == [
        ("go_to_place", "place_entered"),
        ("open_trade_window", "trade_window_open"),
        ("transfer_item", "item_transferred"),
        ("close_active_interface", "active_interface_closed"),
    ]
    town = last_town(events)
    assert town["game"]["money"] == 500 - 3 * 67
    assert town["places"][0]["use"] == "shop"


@pytest.mark.parametrize("asked", [None, "Buy a drink."])
def test_whoever_plays_the_demo_is_told_what_it_is_for(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, asked: str | None
) -> None:
    told: list[str | None] = []
    decide = HeuristicPlanner.decide

    async def listen(self: HeuristicPlanner, observation: Observation) -> PlannerOutput:
        told.append(observation.objective)
        return await decide(self, observation)

    monkeypatch.setattr(HeuristicPlanner, "decide", listen)
    play(
        tmp_path,
        arguments=() if asked is None else ("--objective", asked),
        start_cats=500,
        start_minute_of_day=600,
    )

    configured = load_config(ROOT / "config/default.yaml").runtime.objective
    assert configured
    assert set(told) == {asked or configured}


@pytest.mark.parametrize("asked", [None, "Buy a drink."])
def test_a_replay_keeps_its_own_objective_unless_asked_for_another(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, asked: str | None
) -> None:
    play(tmp_path, arguments=("--objective", "Find a hat."))
    told: list[str | None] = []

    async def listen(self: HeuristicPlanner, observation: Observation) -> PlannerOutput:
        told.append(observation.objective)
        return PlannerDecision(
            intent="Stop.", rationale="Heard.", action=StopAction(reason="Heard.")
        )

    monkeypatch.setattr(HeuristicPlanner, "decide", listen)
    log = tmp_path / "runs/demo/events.jsonl"
    arguments = ["--mode", "replay", "--log", str(log), "--run-id", "again"]
    if asked is not None:
        arguments += ["--objective", asked]
    main(["run", "--config", str(tmp_path / "config.yaml"), *arguments])

    assert told and set(told) == {asked or "Find a hat."}


def test_an_emergency_stops_the_clock_with_nobody_else_watching(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The pause must not be called off by the very thing it is for."""

    look = MockEnvironment.observe

    async def bitten(self: MockEnvironment) -> Observation:
        observation = await look(self)
        assert observation.telemetry is not None
        if self._sequence > 8:
            observation.telemetry.roster[0].getting_eaten = True
        return observation

    tries = 0
    think = ReflexEngine.decide

    def react(self: ReflexEngine, observation: Observation) -> PlannerDecision | None:
        nonlocal tries
        decision = think(self, observation)
        tries += decision is not None
        assert tries < 50, "the same emergency is being reacted to over and over"
        return decision

    monkeypatch.setattr(MockEnvironment, "observe", bitten)
    monkeypatch.setattr(ReflexEngine, "decide", react)
    _, events = play(tmp_path, arguments=("--steps", "6"), supervisor=False)

    paused = [
        event["payload"]
        for event in events
        if event["event_type"] == "action_receipt" and event["payload"]["executed"]
        and event["payload"]["action"] == {"kind": "pause", "paused": True}
    ]
    assert paused


def test_the_tests_use_nobodys_model_or_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whether they are set in the shell or in this repository's own `.env`."""

    mine = tmp_path / ".env"
    mine.write_text("KENSHI_AGENT_PLANNER=openrouter\nOPENROUTER_API_KEY=mine\n")
    monkeypatch.setattr(conftest, "ROOT", tmp_path)
    application.load_dotenv(dotenv_path=mine, override=False)
    application.load_dotenv(dotenv_path=mine, override=True)

    config = load_config(ROOT / "config/default.yaml")
    assert config.planner.kind == "heuristic"
    assert not os.environ["OPENROUTER_API_KEY"] and not os.environ["OPENAI_API_KEY"]


def test_a_store_that_is_already_locked_is_passed_over(tmp_path: Path) -> None:
    _, events = play(tmp_path, start_cats=500, start_minute_of_day=0)

    assert ("go_to_place", "place_door_reached") not in orders(events)
    assert meals_in(last_town(events)) == 3


def test_the_shipped_demo_cannot_reach_a_real_game() -> None:
    config = load_config(ROOT / "config/default.yaml")

    assert config.mode == "mock"
    assert not config.safety.live_actions_enabled


def test_the_mock_claims_exactly_the_orders_it_carries_out() -> None:
    """An order it only records must never be offered, nor a real one be hidden."""

    port = vars(MockOperationPort)
    carried_out = {
        f"control.{name}"
        for name, operation in port.items()
        if operation is port["_town_order"] and not name.startswith("_")
    }

    assert carried_out == set(TOWN_CONTROL_CAPABILITIES)


@pytest.mark.parametrize("mode", list(ControlMode))
def test_the_town_offers_its_orders_only_where_they_may_be_given(
    tmp_path: Path, mode: ControlMode
) -> None:
    async def scenario() -> set[str]:
        environment = MockEnvironment(MockConfig(), tmp_path, "menu", control_mode=mode)
        await environment.reset()
        after = await execute_operation(environment, PauseAction(paused=False))
        return {offer.operation_kind for offer in offered_affordances(after.observation)}

    offered = asyncio.run(scenario())
    town_orders = {"go_to_place", "produce_resource_output"}
    if mode is ControlMode.NATIVE_ASSISTED:
        assert town_orders <= offered
    else:
        assert not town_orders & offered


def some_order(town: MockTown, rng: random.Random) -> Action:
    """Any order, sensible or not, leaning towards what is close at hand.

    Orders picked with no eye to where things are get refused nearly every time,
    and refusals say little about the books balancing.
    """

    owners = [town.deposit.id, *(place.keeper.id for place in town.buildings)]
    other = town.trading_with
    if other is not None and rng.random() < 0.8:
        pair = [WANDERER_ID, other.id if rng.random() < 0.9 else rng.choice(owners)]
        rng.shuffle(pair)
        return TransferItemAction(
            source_owner_id=pair[0],
            destination_owner_id=pair[1],
            section_name="main",
            slot_x=0,
            slot_y=0,
            item_name=rng.choice([ORE, MEAL]),
            quantity=rng.randint(1, 4),
            unit_price=rng.choice([0, 16, 67, 92]),
        )
    if rng.random() < 0.5:
        near = town.inside.keeper.id if town.inside is not None else town.deposit.id
        return OpenTradeWindowAction(first_owner_id=WANDERER_ID, second_owner_id=near)
    return rng.choice(
        [
            GoToPlaceAction(
                place_id=rng.choice([place.id for place in town.buildings] + ["mock:nowhere"])
            ),
            ProduceResourceOutputAction(
                target_id=town.deposit.id, minimum_output_quantity=rng.randint(1, 7)
            ),
            ExitCurrentBuildingAction(),
            CloseActiveInterfaceAction(),
            OpenTradeWindowAction(
                first_owner_id=WANDERER_ID, second_owner_id=rng.choice(owners)
            ),
        ]
    )


def test_no_order_makes_or_loses_money_or_goods() -> None:
    moves: Counter[str] = Counter()
    for seed in range(60):
        rng = random.Random(seed)
        town = MockTown(carrying=Counter({MEAL: 2}), money=180)
        keepers = [place.keeper for place in town.buildings]
        cats = town.money + sum(keeper.money for keeper in keepers)
        meals = town.carrying[MEAL] + sum(keeper.goods[MEAL] for keeper in keepers)
        for sequence in range(1, 150):
            ore = town.deposit.stock + town.carrying[ORE]
            ore += sum(keeper.goods[ORE] for keeper in keepers)
            order = town.take_order(
                some_order(town, rng),
                command_id=f"cmd-{sequence:032x}",
                based_on=sequence - 1,
                sequence=sequence,
            )
            if isinstance(order.action, TransferItemAction):
                moves[order.reason] += 1
            if order.reason == "item_transferred":
                action = order.action
                assert isinstance(action, TransferItemAction)
                beside = {
                    town.inside.keeper.id if town.inside is not None else town.deposit.id
                }
                assert {action.source_owner_id, action.destination_owner_id} == {
                    WANDERER_ID,
                    *beside,
                }, "goods changed hands with somebody who is not there"
            # Every answer has to be one the mod could have given.
            order.acknowledgement()
            after = town.deposit.stock + town.carrying[ORE]
            after += sum(keeper.goods[ORE] for keeper in keepers)
            assert after == ore
            assert town.money + sum(keeper.money for keeper in keepers) == cats
            assert meals == town.carrying[MEAL] + sum(keeper.goods[MEAL] for keeper in keepers)
            assert town.money >= 0 and all(keeper.money >= 0 for keeper in keepers)
            assert min(town.carrying.values()) >= 0
            assert 0 <= town.deposit.stock <= town.deposit.capacity
            standing = [
                held for held in town.orders if held.status is NativeCommandStatus.ACCEPTED
            ]
            assert len(standing) <= 1
            for _ in range(rng.randint(0, 40)):
                town.advance(1.0, minute_of_day=rng.randrange(1440), sequence=sequence)
    # Otherwise this only proved that refusals change nothing.
    assert moves["item_transferred"] > 200
    assert {"cant_afford", "price_changed", "not_that_many", "goods_changed"} <= set(moves)
