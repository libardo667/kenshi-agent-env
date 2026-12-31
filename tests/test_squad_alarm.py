"""What counts as news about the squad while an order or a wait runs."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from operation_test_support import working_on

from kenshi_agent.core.observation import Observation
from kenshi_agent.core.operation import (
    ControlMode,
    RespondToImmediateThreatAction,
)
from kenshi_agent.core.telemetry import CharacterState, GameState, TelemetrySnapshot, Vec3
from kenshi_agent.core.world import WorldStateRevision
from kenshi_agent.execution.handlers import movement
from kenshi_agent.squad_alarm import SquadWatch

START = datetime(2026, 12, 29, tzinfo=UTC)


class Squad:
    """Zill and Ruka, reported to the watch once a second."""

    def __init__(self) -> None:
        self.watch = SquadWatch()
        self.second = 0
        self.paused = False
        self.fighting: set[str] = set()
        self.unconscious: set[str] = set()
        self.dead: set[str] = set()
        self.carried: dict[str, str | None] = {}
        """Who is carried, and which of the squad does it, if any of them."""
        self.orders: dict[str, str | None] = {}
        self.at = {"Zill": 0.0, "Ruka": 5.0}
        self.stale = False
        self.last = self.live(1)

    def live(self, seconds: int) -> Observation:
        for _ in range(seconds):
            self.second += 1
            self.last = Observation(
                run_id="run",
                step_index=0,
                mode="live",
                control_mode=ControlMode.NATIVE_ASSISTED,
                world_revision=WorldStateRevision(telemetry_sequence=self.second),
                telemetry_stale=self.stale,
                telemetry=TelemetrySnapshot(
                    sequence=self.second,
                    captured_at=START + timedelta(seconds=self.second),
                    game=GameState(loaded=True, paused=self.paused),
                    roster=[
                        CharacterState(
                            id=name,
                            name=name,
                            alive=name not in self.dead,
                            conscious=name not in self.unconscious | self.dead,
                            can_act=name
                            not in self.unconscious | self.dead | self.carried.keys(),
                            carried=name in self.carried,
                            carrying_id=next(
                                (who for who, by in self.carried.items() if by == name), None
                            ),
                            in_combat=name in self.fighting,
                            work=working_on(self.orders.get(name)),
                            position=Vec3(x=x, y=0.0, z=0.0),
                        )
                        for name, x in self.at.items()
                    ],
                ),
            )
            self.watch.see(self.last)
        return self.last

    def decide(self) -> None:
        self.watch.told(self.last)


def test_a_new_fight_is_news_after_a_known_one_ended() -> None:
    squad = Squad()
    squad.fighting = {"Zill"}
    squad.live(1)
    squad.decide()
    squad.live(5)
    squad.fighting = set()
    squad.live(30)
    assert squad.watch.news is None

    squad.fighting = {"Zill"}
    squad.live(1)
    assert squad.watch.news == "Zill got into a fight"


def test_drifting_in_and_out_of_a_known_fight_is_not_news() -> None:
    squad = Squad()
    squad.fighting = {"Zill"}
    squad.live(1)
    squad.decide()
    for _ in range(10):
        squad.fighting ^= {"Zill"}
        squad.live(4)
        assert squad.watch.news is None


def test_a_fight_does_not_end_because_the_world_is_paused() -> None:
    squad = Squad()
    squad.fighting = {"Zill"}
    squad.live(3)
    squad.fighting, squad.paused = set(), True
    squad.live(60)
    squad.decide()
    squad.fighting, squad.paused = {"Zill"}, False
    squad.live(1)
    assert squad.watch.news is None


@pytest.mark.parametrize(("ruka_at", "news"), [(150.0, None), (900.0, "Ruka got into a fight")])
def test_only_joining_in_nearby_is_the_same_fight(ruka_at: float, news: str | None) -> None:
    squad = Squad()
    squad.at["Ruka"] = ruka_at
    squad.fighting = {"Zill"}
    squad.live(1)
    squad.decide()
    squad.fighting = {"Zill", "Ruka"}
    squad.live(1)
    assert squad.watch.news == news


def test_being_knocked_out_again_is_news_again() -> None:
    squad = Squad()
    squad.unconscious = {"Ruka"}
    squad.live(1)
    squad.decide()
    squad.live(5)
    assert squad.watch.news is None
    squad.unconscious = set()
    squad.live(1)
    squad.unconscious = {"Ruka"}
    squad.live(1)
    assert squad.watch.news == "Ruka lost consciousness"


def test_somebody_who_joined_since_is_watched_too() -> None:
    squad = Squad()
    squad.decide()
    squad.at["Slowline"] = 0.0
    squad.unconscious = {"Slowline"}
    squad.live(1)
    assert squad.watch.news is None
    squad.unconscious = set()
    squad.live(1)
    squad.dead = {"Slowline"}
    squad.live(1)
    assert squad.watch.news == "Slowline died"


def test_what_happened_after_the_agent_looked_is_still_news() -> None:
    """It may think for a while, and a fight may be over again by then."""

    squad = Squad()
    looked = squad.last
    squad.fighting = {"Zill"}
    squad.live(1)
    squad.fighting = set()
    squad.live(20)
    squad.watch.told(looked)
    assert squad.watch.news == "Zill got into a fight"
    squad.decide()
    assert squad.watch.news is None


def test_what_the_agent_was_shown_stays_unanswered_until_it_decides() -> None:
    squad = Squad()
    squad.fighting = {"Zill"}
    squad.live(1)
    squad.watch.told(squad.last)
    assert squad.watch.news is None
    assert squad.watch.unanswered == "Zill got into a fight"

    squad.unconscious = {"Ruka"}
    squad.live(1)
    squad.watch.answered()
    # It answered about the fight; this happened after it was asked.
    assert squad.watch.unanswered == squad.watch.news == "Ruka lost consciousness"


def test_an_answered_fight_is_not_news_but_somebody_knocked_out_in_it_is() -> None:
    squad = Squad()
    squad.fighting, squad.unconscious = {"Zill"}, {"Ruka"}
    squad.live(1)
    assert squad.watch.news == "Zill got into a fight and Ruka lost consciousness"
    squad.watch.fight_was_answered("Zill")
    assert squad.watch.news == "Ruka lost consciousness"


def test_answering_one_fight_does_not_answer_another_far_away() -> None:
    squad = Squad()
    squad.at["Ruka"] = 5000.0
    squad.fighting = {"Zill", "Ruka"}
    squad.live(1)
    squad.watch.fight_was_answered("Zill")
    assert squad.watch.news == "Ruka got into a fight"


def test_a_stale_snapshot_is_not_believed() -> None:
    squad = Squad()
    squad.stale, squad.fighting = True, {"Zill"}
    squad.live(5)
    assert squad.watch.news is None


def run_handler(
    monkeypatch: pytest.MonkeyPatch, handler: object, action: object
) -> tuple[Squad, dict[str, object]]:
    """Run one handler up to the point where it would start watching."""

    squad = Squad()
    seen: dict[str, object] = {}

    async def started(*_args: object, **options: object) -> str:
        seen.update(options)
        squad.fighting, squad.unconscious = {"Zill"}, {"Ruka"}
        squad.live(1)
        return "watched"

    monkeypatch.setattr(movement, "run_prepared_option", started)
    selected = squad.last.model_copy(
        update={
            "telemetry": squad.last.telemetry.model_copy(  # type: ignore[union-attr]
                update={"selected_character_ids": ["Zill"]}
            )
        }
    )
    context = SimpleNamespace(
        world=SimpleNamespace(latest=selected, squad=squad.watch),
        scope=SimpleNamespace(plan_id="p", plan_version=1, step_id="s"),
    )
    bound = SimpleNamespace(operation=action)
    asyncio.run(handler.execute(bound, context))  # type: ignore[attr-defined]
    return squad, seen


def test_responding_to_a_threat_is_not_interrupted_by_that_threat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def operation(*_args: object, **_options: object) -> None: ...

    squad, options = run_handler(
        monkeypatch,
        movement.ThreatResponseHandler(operation, operation, operation),  # type: ignore[arg-type]
        RespondToImmediateThreatAction(actor_id="Zill", strategy="engage"),
    )
    assert options["heed_squad_alarm"] is False
    assert squad.watch.news == "Ruka lost consciousness"


def test_running_out_of_orders_is_worth_waiting_for_and_no_alarm() -> None:
    squad = Squad()
    squad.orders = {"Ruka": "First aid"}
    squad.live(5)
    squad.decide()
    squad.live(5)
    assert squad.watch.worth_waiting_for is None

    squad.orders = {}
    squad.live(3)
    assert squad.watch.worth_waiting_for == (
        "Ruka ran out of orders (the last was 'First aid')"
    )
    assert squad.watch.news is None
    assert squad.watch.unanswered is None

    squad.decide()
    squad.live(30)
    assert squad.watch.worth_waiting_for is None


def test_a_moment_between_two_orders_is_not_the_end_of_them() -> None:
    squad = Squad()
    for order in ("Walk", "First aid", "Walk"):
        squad.orders = {"Ruka": order}
        squad.live(3)
        squad.orders = {}
        squad.live(1)
    squad.orders = {"Ruka": "First aid"}
    squad.live(10)
    assert squad.watch.worth_waiting_for is None


def test_an_end_the_agent_was_shown_is_not_worth_waiting_for() -> None:
    """It takes a moment to be sure of, and the question came within that moment."""

    squad = Squad()
    squad.orders = {"Ruka": "First aid"}
    squad.live(3)
    squad.orders = {}
    squad.live(1)
    squad.decide()
    squad.live(10)
    assert squad.watch.worth_waiting_for is None


def test_an_end_the_agent_was_not_shown_waits_for_it() -> None:
    """It thought for seconds about a snapshot in which the order still ran."""

    squad = Squad()
    squad.orders = {"Ruka": "First aid"}
    squad.live(3)
    squad.decide()
    squad.orders = {}
    squad.live(5)
    squad.watch.answered()
    assert squad.watch.worth_waiting_for is not None


def test_orders_do_not_run_out_while_the_world_is_paused() -> None:
    squad = Squad()
    squad.orders = {"Ruka": "First aid"}
    squad.live(3)
    squad.orders, squad.paused = {}, True
    squad.live(30)
    squad.orders = {"Ruka": "Walk"}
    squad.live(3)
    assert squad.watch.worth_waiting_for is None


def test_getting_up_is_not_an_order_anybody_gave() -> None:
    squad = Squad()
    squad.orders = {"Ruka": "Get up"}
    squad.live(3)
    squad.orders = {}
    squad.live(5)
    assert squad.watch.worth_waiting_for is None


def test_somebody_knocked_out_did_not_run_out_of_orders() -> None:
    squad = Squad()
    squad.orders = {"Ruka": "First aid"}
    squad.live(3)
    squad.unconscious, squad.orders = {"Ruka"}, {}
    squad.live(5)
    assert squad.watch.news == "Ruka lost consciousness"
    assert squad.watch.worth_waiting_for is None

    squad.unconscious = set()
    squad.live(1)
    assert squad.watch.worth_waiting_for == "Ruka came to"


def test_a_fight_is_over_once_nobody_is_in_it() -> None:
    squad = Squad()
    squad.fighting = {"Zill", "Ruka"}
    squad.live(3)
    squad.decide()
    squad.fighting = {"Ruka"}
    squad.live(30)
    assert squad.watch.worth_waiting_for is None

    squad.fighting = set()
    squad.live(30)
    assert squad.watch.worth_waiting_for == "Ruka and Zill stopped fighting"
    assert squad.watch.news is None


def test_somebody_who_lost_the_fight_did_not_stop_fighting() -> None:
    squad = Squad()
    squad.fighting = {"Zill"}
    squad.live(3)
    squad.fighting, squad.unconscious = set(), {"Zill"}
    squad.live(30)
    assert squad.watch.worth_waiting_for is None


def test_what_is_no_longer_so_does_not_end_a_later_wait() -> None:
    """A new order can be given before the end of the last one was ever told."""

    squad = Squad()
    squad.unconscious, squad.fighting = {"Zill"}, {"Ruka"}
    squad.orders = {"Ruka": "First aid"}
    squad.live(3)
    squad.decide()
    squad.unconscious, squad.fighting, squad.orders = set(), set(), {}
    squad.live(15)
    told = squad.watch.worth_waiting_for
    assert told is not None
    assert all(what in told for what in ("Zill came to", "Ruka stopped", "Ruka ran out"))

    squad.unconscious, squad.fighting = {"Zill"}, {"Ruka"}
    squad.orders = {"Ruka": "Splint"}
    squad.live(1)
    assert squad.watch.worth_waiting_for is None


def test_somebody_awake_who_is_carried_neither_passes_out_nor_finishes_anything() -> None:
    """Lifting a healthy friend stopped the clock on 31 December 2026, three times."""

    squad = Squad()
    squad.orders = {"Zill": "Walk"}
    squad.live(3)
    squad.carried, squad.orders = {"Zill": "Ruka"}, {}
    squad.live(5)
    squad.carried = {}
    squad.live(5)
    assert squad.watch.news is None
    assert squad.watch.worth_waiting_for is None


@pytest.mark.parametrize("unconscious", [set(), {"Zill"}])
def test_a_stranger_carrying_somebody_off_is_news(unconscious: set[str]) -> None:
    squad = Squad()
    squad.unconscious = unconscious
    squad.live(3)
    squad.decide()
    squad.carried = {"Zill": None}
    squad.live(2)
    assert squad.watch.news == "Zill got picked up by somebody outside the squad"
    squad.decide()
    squad.live(5)
    assert squad.watch.news is None
    # From a friend's shoulder onto a stranger's is the same news again.
    squad.carried = {"Zill": "Ruka"}
    squad.live(2)
    assert squad.watch.news is None
    squad.carried = {"Zill": None}
    squad.live(2)
    assert squad.watch.news == "Zill got picked up by somebody outside the squad"


def test_a_knockout_is_news_for_somebody_already_carried() -> None:
    squad = Squad()
    squad.live(3)
    squad.carried = {"Zill": "Ruka"}
    squad.live(2)
    squad.decide()
    squad.unconscious = {"Zill"}
    squad.live(2)
    assert squad.watch.news == "Zill lost consciousness"
