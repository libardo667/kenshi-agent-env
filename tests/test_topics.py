"""The guide to the game: which topics lie open, and that they reach the model."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from operation_test_support import one_step_plan, operation_port

from kenshi_agent.advisor import advisor_world_payload
from kenshi_agent.affordances import (
    OPERATION_BINDING_AUTHORITY,
    AffordanceSelection,
    bind_affordance,
    enumerate_affordance_set,
)
from kenshi_agent.config import MockConfig, PlanningConfig, SafetyConfig, load_config
from kenshi_agent.core.observation import Observation
from kenshi_agent.core.operation import NoopAction, OpenTopicAction, StopAction
from kenshi_agent.core.planning import PlannerDecision
from kenshi_agent.core.telemetry import TelemetrySnapshot
from kenshi_agent.core.topics import ClosedTopic, OpenTopic, TopicGuide
from kenshi_agent.env.mock import MockEnvironment
from kenshi_agent.observation_budget import PlannerPayloadContextError
from kenshi_agent.outcome_recorder import OutcomeRecorder
from kenshi_agent.planner_context import render_planner_payload
from kenshi_agent.planners.base import Planner
from kenshi_agent.reflexes import ReflexEngine
from kenshi_agent.runtime import AgentRuntime
from kenshi_agent.safety import OperationPolicy
from kenshi_agent.session_log import SessionLogger
from kenshi_agent.topics import ASKED_FOR, OPENS_BY_ITSELF, TopicBook, TopicShelf

ROOT = Path(__file__).resolve().parents[1]
BOOK = TopicBook.load(ROOT / "prompts" / "topics")
CLEAN: dict[str, Any] = {
    "crime": None,
    "jail": None,
    "slavery": None,
    "escaped_prisoner": False,
}


def _person(name: str = "Beep", **facts: Any) -> dict[str, Any]:
    return {"id": name, "name": name, "alive": True, "conscious": True, "hunger": 2.9} | facts


def _machine(function: str) -> dict[str, Any]:
    return {
        "function": function,
        "needs_operating": True,
        "needs_work_now": False,
        "operator_capacity": 1,
        "current_operators_complete": True,
        "power_wanted": 0.0,
        "power_on": False,
        "has_power": False,
    }


def _thing(function: str) -> dict[str, Any]:
    return {
        "id": function,
        "name": function,
        "category": "building",
        "distance": 5.0,
        "machine": _machine(function),
    }


def _window(**facts: Any) -> dict[str, Any]:
    return {
        "owner_id": "crate",
        "owner_name": "Crate",
        "owner_kind": "building",
        "player_owned": False,
        "money": 0,
        "total_weight": 0.0,
        "asks_payment": False,
    } | facts


def _goods(name: str, quantity: int, x: int = 0) -> dict[str, Any]:
    return {
        "item_name": name,
        "item_sell_value": 1,
        "item_base_value": 1,
        "item_quantity": quantity,
        "item_type": 4,
        "x": x,
        "y": 0,
        "w": 1,
        "h": 1,
    }


_DISPLAY_BOARD = {
    "id": "board", "name": "Weapon Display Board", "kind": "building", "distance": 4.0,
    "position": {"x": 0, "y": 0, "z": 0}, "context_actions": ["operate"],
    "default_task": "operate", "machine": _machine("resource_storage"),
}
# As Kenshi describes them: a guard of the shop has its stock list as well.
_GUARD = {
    "id": "g", "name": "Shop Guard", "is_animal": False, "conscious": True,
    "disposition": "neutral", "has_vendor_list": True, "has_dialogue": False,
    "is_squad_leader": False, "trader_squad": True, "distance": 5.0,
}
_BARMAN = _GUARD | {
    "id": "b", "name": "Barman", "has_dialogue": True, "is_squad_leader": True,
}


def _telemetry(*people: dict[str, Any], **facts: Any) -> TelemetrySnapshot:
    return TelemetrySnapshot.model_validate(
        {
            "sequence": 1,
            "captured_at": datetime(2026, 12, 30, tzinfo=UTC),
            "source": "test",
            "game": {"loaded": True, "paused": True},
            "roster": list(people) or [_person()],
        }
        | facts
    )


def _open_by_itself(telemetry: TelemetrySnapshot) -> dict[str, str]:
    return {
        name: because
        for name, matters in OPENS_BY_ITSELF.items()
        if (because := matters(telemetry)) is not None
    }


def _observation(topics: TopicGuide) -> Observation:
    return Observation(
        run_id="topics", step_index=0, mode="mock", telemetry=_telemetry(), topics=topics
    )


def test_every_topic_can_be_traced_to_something_in_this_repository() -> None:
    wiki = ROOT / "knowledge" / "wiki" / "kenshi_fandom_main_namespace.jsonl"
    articles = {json.loads(line)["title"] for line in wiki.open(encoding="utf-8")}
    for topic in BOOK.topics.values():
        assert topic.sources.research or topic.sources.wiki, topic.name
        assert not set(topic.sources.wiki) - articles, topic.name
        for package in topic.sources.research:
            assert (ROOT / "game_sources" / "research" / package / "conclusion.md").is_file()


@pytest.mark.parametrize(
    ("topic", "situation"),
    [
        ("law_and_jail", _telemetry(_person(law=CLEAN | {
            "bounties": [{
                "faction": "Shek Kingdom", "amount": 500, "crimes": [], "hours_left": 1.0,
                "claimed_before": False,
            }],
        }))),
        ("law_and_jail", _telemetry(_person(law=CLEAN | {
            "jail": {"faction": "Shek Kingdom", "hours_left": 3.0, "free_to_go": False},
        }))),
        # An older mod says no more than this.
        ("law_and_jail", _telemetry(_person(imprisoned=True))),
        ("stealing_and_sneaking", _telemetry(ui={
            "open_inventories": [_window(taken_into=[{"id": "Beep", "within_reach": True}])],
        })),
        ("stealing_and_sneaking", _telemetry(
            _person(inventory=[{"name": "Cotton", "stolen": True}])
        )),
        ("stealing_and_sneaking", _telemetry(_person(stealth=True))),
        ("trade_and_money", _telemetry(ui={"open_inventories": [_window(asks_payment=True)]})),
        ("trade_and_money", _telemetry(nearby_entities=[
            _BARMAN,
        ])),
        ("machines_and_mining", _telemetry(world_targets=[{
            "id": "ore", "name": "Copper", "kind": "natural_resource", "distance": 4.0,
            "position": {"x": 0, "y": 0, "z": 0}, "context_actions": ["operate"],
            "default_task": "operate",
        }])),
        ("machines_and_mining", _telemetry(discovered_objects=[_thing("refinery")])),
        ("health_and_food", _telemetry(_person(conscious=False))),
        ("health_and_food", _telemetry(_person(conscious=True, can_act=False))),
        ("health_and_food", _telemetry(_person(hunger=1.9))),
        ("health_and_food", _telemetry(_person(body_parts=[{
            "name": "Chest", "current_hp": 40.0, "max_hp": 100.0, "treated_hp": 0.0,
            "cut_damage": 60.0, "vital": True,
        }]))),
        ("fighting", _telemetry(_person(in_combat=True))),
        ("fighting", _telemetry(nearby_entities=[
            {"id": "d", "name": "Dust Bandit", "disposition": "hostile", "conscious": True},
        ])),
        ("towns_and_people", _telemetry(game={"loaded": True, "inside_town_walls": True})),
        ("travel_and_the_wilds", _telemetry(game={"loaded": True, "inside_town_walls": False})),
        ("working_as_a_squad", _telemetry(_person(), _person("Ruka"))),
    ],
)
def test_a_topic_opens_when_the_game_makes_it_matter(
    topic: str, situation: TelemetrySnapshot
) -> None:
    assert list(_open_by_itself(situation)) == [topic]


def test_a_quiet_moment_opens_nothing() -> None:
    quiet = _telemetry(
        _person(law=CLEAN, inventory=[{"name": "Cotton", "stolen": False}]),
        ui={"open_inventories": [_window()]},
        # Furniture is usable to Kenshi, but nobody earns a living with a chair, and
        # a shop's weapon cabinets only keep what is for sale.
        discovered_objects=[
            _thing(kind)
            for kind in ("chair", "bed", "cage", "light", "resource_storage", "general_storage")
        ],
        world_targets=[_DISPLAY_BOARD],
        nearby_entities=[
            _GUARD,
            _BARMAN | {"id": "k", "conscious": False},
            {"id": "a", "name": "Dead bandit", "disposition": "hostile", "conscious": False},
            {"id": "b", "name": "Passer-by", "disposition": "neutral", "conscious": True},
        ],
    )
    assert _open_by_itself(quiet) == {}


def test_the_reason_stays_short_for_any_squad() -> None:
    crowd = _telemetry(*(_person(f"{n} " + "x" * 300, conscious=False) for n in range(40)))
    guide = _shelf().guide(crowd)
    health = next(topic for topic in guide.open if topic.name == "health_and_food")
    assert "and 37 more" in health.because


def _shelf(logger: SessionLogger | None = None) -> TopicShelf:
    return TopicShelf(BOOK, logger=logger, control_mode="interface_only")  # type: ignore[arg-type]


def test_every_topic_is_either_open_or_named_as_closed() -> None:
    guide = _shelf().guide(_telemetry(_person(in_combat=True)))
    opened = [topic.name for topic in guide.open]
    assert opened == ["fighting"]
    assert sorted(opened + [topic.name for topic in guide.closed]) == sorted(BOOK.topics)
    assert guide.open[0].text == BOOK.topics["fighting"].text
    # Nothing is known of the game yet: everything is still on offer.
    assert len(_shelf().guide(None).closed) == len(BOOK.topics)


def test_what_the_model_asked_for_outlasts_the_game_s_own_reason() -> None:
    shelf = _shelf(_Quiet())  # type: ignore[arg-type]
    attacked = _telemetry(_person(in_combat=True))

    def fighting(telemetry: TelemetrySnapshot) -> str | None:
        reasons = {topic.name: topic.because for topic in shelf.guide(telemetry).open}
        return reasons.get("fighting")

    assert fighting(attacked) not in (None, ASKED_FOR)
    assert fighting(_telemetry()) is None
    shelf.open_topic(
        OpenTopicAction(topic="fighting"),
        _observation(TopicGuide()),
        plan_id="p",
        plan_version=1,
        step_id="s",
    )
    assert fighting(attacked) not in (None, ASKED_FOR)
    assert fighting(_telemetry()) == ASKED_FOR


def test_a_request_still_holds_when_the_game_opens_the_topic_first() -> None:
    before, after = _telemetry(), _telemetry(_person(in_combat=True))
    asked = bind_affordance(
        AffordanceSelection.model_validate(
            {"semantic": "open_topic", "parameters": [{"name": "topic", "value": "fighting"}]}
        ),
        _observation(_shelf().guide(before)),
    )
    again = OPERATION_BINDING_AUTHORITY.rebind(asked, _observation(_shelf().guide(after)))
    assert again.operation == OpenTopicAction(topic="fighting")


class _Quiet:
    def write(self, *_: Any, **__: Any) -> None:
        pass


def test_a_topic_is_offered_until_it_is_open_for_good() -> None:
    def offered(guide: TopicGuide) -> list[tuple[str, ...]]:
        return [
            offer.parameters[0].choices
            for offer in enumerate_affordance_set(_observation(guide)).offers
            if offer.semantic == "open_topic"
        ]

    closed = ClosedTopic(name="fighting", about="Fights.")
    passing = OpenTopic(name="fighting", because="In a fight: Beep.", text="Run.")
    kept = OpenTopic(name="fighting", because=ASKED_FOR, text="Run.", asked_for=True)
    assert offered(TopicGuide(closed=[closed])) == [("fighting",)]
    assert offered(TopicGuide(open=[passing])) == [("fighting",)]
    assert offered(TopicGuide(open=[kept])) == []
    assert offered(TopicGuide()) == []


def test_both_models_read_the_open_topics() -> None:
    guide = TopicGuide(
        open=[OpenTopic(name="fighting", because="In a fight: Beep.", text="Run.")],
        closed=[ClosedTopic(name="law_and_jail", about="Crimes.")],
    )
    observation = _observation(guide)
    expected = guide.model_dump(mode="json")
    assert json.loads(render_planner_payload(observation))["topics"] == expected
    assert advisor_world_payload(observation)["topics"] == expected
    assert observation.log_digest()["open_topics"] == {"fighting": "In a fight: Beep."}


def test_a_small_model_is_told_which_topics_it_had_no_room_for() -> None:
    guide = TopicGuide(
        open=[
            OpenTopic(name="law_and_jail", because="Wanted: Beep.", text="x" * 50_000),
            OpenTopic(name="fighting", because="In a fight: Beep.", text="y" * 15_000),
            OpenTopic(name="trade_and_money", because=ASKED_FOR, text="z" * 15_000, asked_for=True),
        ]
    )
    observation = _observation(guide)
    whole = render_planner_payload(observation)
    assert "did_not_fit" not in json.loads(whole)["topics"]

    def seen(less: int) -> dict[str, Any]:
        payload = render_planner_payload(observation, max_chars=len(whole) - less)
        assert len(payload) <= len(whole) - less
        return dict(json.loads(payload))

    small = seen(40_000)["topics"]
    assert [topic["name"] for topic in small["open"]] == ["trade_and_money", "fighting"]
    assert small["did_not_fit"] == [{"name": "law_and_jail", "because": "Wanted: Beep."}]
    # The model asked for one of them, so that one goes last.
    smaller = seen(60_000)
    assert [topic["name"] for topic in smaller["topics"]["open"]] == ["trade_and_money"]
    assert {topic["name"] for topic in smaller["topics"]["did_not_fit"]} == {
        "law_and_jail",
        "fighting",
    }
    assert smaller["observation_budget"]["omitted"]["collections"]["topics.open"] == {
        "original": 3,
        "retained": 1,
    }


def _in_a_crowd(*, topic: int, asked_for: bool = False) -> Observation:
    telemetry = _telemetry(
        nearby_entities=[
            {"id": f"b{n}", "name": f"Dust Bandit {n}", "disposition": "hostile", "distance": n}
            for n in range(40)
        ],
        known_map_destinations=[
            {"id": f"t{n}", "name": f"Town {n}", "distance": 900.0 - n} for n in range(30)
        ],
        warnings=["Something could not be read."],
    )
    because = ASKED_FOR if asked_for else "Hostile nearby."
    guide = TopicGuide(
        open=[
            OpenTopic(name="fighting", because=because, text="x" * topic, asked_for=asked_for)
        ]
    )
    return _observation(guide).model_copy(
        update={"telemetry": telemetry, "events": ["Somebody shouted."]}
    )


@pytest.mark.parametrize("asked_for", [False, True])
def test_the_guide_never_takes_the_place_of_the_people_nearby(asked_for: bool) -> None:
    observation = _in_a_crowd(topic=4_000, asked_for=asked_for)
    whole = render_planner_payload(observation)

    def seen(less: int) -> tuple[int, int, int]:
        payload = json.loads(render_planner_payload(observation, max_chars=len(whole) - less))
        return (
            len(payload["telemetry"]["nearby_entities"]),
            len(payload["telemetry"]["known_map_destinations"]),
            len(payload["topics"]["open"]),
        )

    assert seen(0) == (40, 30, 1)
    if asked_for:
        # What the model wanted to read outlasts the distant towns.
        people, towns, topics = seen(1_000)
        assert (people, topics) == (40, 1) and 0 < towns < 30
    else:
        assert seen(1_000) == (40, 30, 0)
    people, _, topics = seen(8_000)
    assert 0 < people < 40 and topics == 0


def test_leaving_the_guide_out_is_enough_whenever_it_can_be() -> None:
    observation = _in_a_crowd(topic=4_000)
    whole = render_planner_payload(observation)
    for less in (1, 1_500, 3_000):
        budget = json.loads(render_planner_payload(observation, max_chars=len(whole) - less))[
            "observation_budget"
        ]
        assert budget["omitted"] == {
            "collections": {"topics.open": {"original": 1, "retained": 0}},
            "fields": [],
        }


def test_naming_what_did_not_fit_never_stops_a_run() -> None:
    # One observation for both: the time in it is not always written equally long.
    observation = _observation(TopicGuide())

    def smallest(because: str) -> int:
        guide = TopicGuide(
            open=[OpenTopic(name=name, because=because, text="Run.") for name in BOOK.topics]
        )
        with pytest.raises(PlannerPayloadContextError) as refused:
            render_planner_payload(
                observation.model_copy(update={"topics": guide}), max_chars=1
            )
        return refused.value.required_units

    # The reasons are worth reading, but only where there is room for them.
    assert smallest("In a fight: Beep. " * 15) == smallest("In a fight.")


def _least_that_must_be_sent(observation: Observation) -> int:
    with pytest.raises(PlannerPayloadContextError) as refused:
        render_planner_payload(observation, max_chars=1)
    return refused.value.required_units


def _with_three_topics() -> Observation:
    reason = "This is how it matters now. " * 6
    guide = TopicGuide(
        open=[
            OpenTopic(name=name, because=reason, text="x" * 9_000, asked_for=name == "fighting")
            for name in ("law_and_jail", "health_and_food", "fighting")
        ]
    )
    return _in_a_crowd(topic=10).model_copy(update={"topics": guide})


def test_missing_topics_are_named_as_far_as_the_request_can_hold_them() -> None:
    observation = _with_three_topics()
    smallest = _least_that_must_be_sent(observation)

    def missing(hard: int) -> list[str]:
        # The target is out of reach, so only the hard limit still counts.
        payload = render_planner_payload(observation, max_chars=1_000, max_context_chars=hard)
        assert len(payload) <= hard
        return [topic["name"] for topic in json.loads(payload)["topics"].get("did_not_fit", [])]

    assert sorted(missing(smallest + 5_000)) == ["fighting", "health_and_food", "law_and_jail"]
    # The one the model asked for is the last to go unnamed.
    assert missing(smallest + 300) == ["fighting"]
    # Where not even a name fits, the run still goes on. The limits are part of
    # the payload, so a longer number may take a few characters more.
    assert missing(smallest + 10) == []


def test_the_names_of_missing_topics_push_nobody_out() -> None:
    guided = _with_three_topics()
    unguided = guided.model_copy(update={"topics": TopicGuide()})

    def people(observation: Observation, room: int) -> int:
        target = _least_that_must_be_sent(observation) + room
        payload = json.loads(
            render_planner_payload(
                observation, max_chars=target, max_context_chars=target + 6_000
            )
        )
        assert len(payload["topics"].get("did_not_fit", [])) == len(observation.topics.open)
        return len(payload["telemetry"]["nearby_entities"])

    for room in (500, 800, 1_600, 3_200):
        assert 0 < people(unguided, room) == people(guided, room) < 40


def test_the_nearest_towns_are_kept() -> None:
    observation = _in_a_crowd(topic=4_000)
    whole = render_planner_payload(observation)
    seen = json.loads(render_planner_payload(observation, max_chars=len(whole) - 5_500))
    kept = [town["distance"] for town in seen["telemetry"]["known_map_destinations"]]
    assert observation.telemetry is not None
    known = [town.distance for town in observation.telemetry.known_map_destinations]
    assert 0 < len(kept) < len(known)
    assert known != sorted(known)
    assert kept == sorted(known)[: len(kept)]


class _Silent(Planner):
    async def decide(self, observation: Observation) -> Any:
        raise NotImplementedError


def test_long_instructions_are_a_warning_once_and_never_a_stop(
    caplog: pytest.LogCaptureFixture,
) -> None:
    guide = TopicGuide(
        open=[OpenTopic(name="fighting", because=ASKED_FOR, text="x" * 30_000)]
    )
    planner = _Silent()
    with caplog.at_level(logging.WARNING):
        for tokens in (None, 1_000_000):
            planner.warn_if_crowded(
                _observation(guide), static_text="x" * 10_000, context_window_tokens=tokens
            )
        assert caplog.messages == []
        for _ in range(3):
            planner.warn_if_crowded(
                _observation(guide), static_text="x" * 10_000, context_window_tokens=80_000
            )
    assert len(caplog.messages) == 1
    assert "50%" in caplog.messages[0]


def test_the_operator_is_told_what_a_model_does_not_see(
    caplog: pytest.LogCaptureFixture,
) -> None:
    observation = _in_a_crowd(topic=30_000)
    whole = render_planner_payload(observation)
    planner = _Silent()

    def told(less: int) -> list[str]:
        caplog.clear()
        planner.warn_if_shortened(render_planner_payload(observation, max_chars=len(whole) - less))
        return list(caplog.messages)

    with caplog.at_level(logging.WARNING):
        assert told(0) == []
        assert len(first := told(100)) == 1 and "1 of 1 topics.open" in first[0]
        assert told(200) == []
        # Losing sight of people is news, though something was missing before.
        assert len(later := told(35_000)) == 1 and "telemetry.nearby_entities" in later[0]
        assert told(100) == []


@pytest.mark.parametrize("config_name", ["default.yaml", "live.yaml"])
def test_every_shipped_configuration_finds_the_guide(
    config_name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    config = load_config(ROOT / "config" / config_name)
    assert TopicBook.load(config.paths.topics_dir).topics.keys() == BOOK.topics.keys()


def test_a_guide_with_a_hole_in_it_is_refused_before_a_run(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="not at"):
        TopicBook.load(tmp_path / "nowhere")
    with pytest.raises(ValueError, match="fighting"):
        TopicBook(topic for topic in BOOK.topics.values() if topic.name != "fighting")
    (tmp_path / "fighting.md").write_text("Run.\n", encoding="utf-8")
    with pytest.raises(ValueError):
        TopicBook.load(tmp_path)


def test_a_topic_the_model_opens_stays_open_and_nothing_happens_in_the_game(
    tmp_path: Path,
) -> None:
    seen: list[Observation] = []

    class Reader(Planner):
        async def decide(self, current: Observation) -> Any:
            seen.append(current)
            if len(seen) == 1:
                return one_step_plan(
                    OpenTopicAction(topic="getting_stronger"),
                    current,
                    objective="Learn how people get stronger.",
                    plan_id="reading",
                )
            if len(seen) < 4:
                return one_step_plan(
                    NoopAction(reason="think"),
                    current,
                    objective="Think about it.",
                    plan_id=f"thinking-{len(seen)}",
                )
            return PlannerDecision(
                intent="Stop.", rationale="Read it.", action=StopAction(reason="done")
            )

    async def scenario() -> None:
        environment = MockEnvironment(
            MockConfig(seed=11, random_events=False), tmp_path / "frames", "topics-run"
        )
        logger = SessionLogger(tmp_path / "events.jsonl", "topics-run")
        runtime = AgentRuntime(
            run_id="topics-run",
            environment=environment,
            operation_port=operation_port(environment),
            planner=Reader(),
            planning_config=PlanningConfig(observation_pump_enabled=False),
            policy=OperationPolicy(
                SafetyConfig(allow_action_kinds=["*"], max_actions_per_minute=500)
            ),
            reflexes=ReflexEngine(),
            logger=logger,
            memory=None,
            memory_limit=12,
            minimum_memory_salience=0.0,
            topics=BOOK,
        )
        try:
            await runtime.run(max_steps=4)
        finally:
            logger.close()

    asyncio.run(scenario())

    def because(observation: Observation) -> str | None:
        return next(
            (
                topic.because
                for topic in observation.topics.open
                if topic.name == "getting_stronger"
            ),
            None,
        )

    assert [because(observation) for observation in seen] == [None] + [ASKED_FOR] * 3
    events = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    opened = [event["payload"] for event in events if event["event_type"] == "topic_opened"]
    assert [(event["topic"], event["exists"]) for event in opened] == [("getting_stronger", True)]
    receipt = next(
        event["payload"]
        for event in events
        if event["event_type"] == "action_receipt"
        and event["payload"]["action"]["kind"] == "open_topic"
    )
    assert receipt["accepted"] and receipt["primitive_actions"] == 0


def test_what_was_in_a_container_outlives_its_window() -> None:
    """Live, somebody opened the same empty barrel five times in a row."""

    def looking_into(*inventories: dict[str, Any]) -> TelemetrySnapshot:
        return _telemetry(ui={"open_inventories": list(inventories)})

    def holding(*goods: dict[str, Any]) -> dict[str, Any]:
        section = {"name": "main", "width": 8, "height": 8, "items": list(goods)}
        return _window(sections=[section])

    ours = _window(owner_id="Beep", owner_name="Beep", player_owned=True)

    def told(before: TelemetrySnapshot, after: TelemetrySnapshot) -> list[str]:
        changes = OutcomeRecorder._telemetry_changes(before, after)
        return [change for change in changes if change.startswith("looked into")]

    nothing = looking_into()
    assert told(nothing, looking_into(_window(), ours)) == ["looked into Crate: empty"]
    full = looking_into(holding(_goods("Cotton", 3), _goods("Cotton", 2, 1), _goods("Iron", 1, 2)))
    assert told(nothing, full) == ["looked into Crate: 5 Cotton, 1 Iron"]
    # Once, when it opens, and not at every change after that.
    assert told(full, looking_into(holding(_goods("Cotton", 3)))) == []
    many = looking_into(holding(*(_goods(f"Item {n}", 9 - n, n) for n in range(8))))
    assert told(nothing, many)[0].endswith("5 Item 4 and 3 other kinds")
