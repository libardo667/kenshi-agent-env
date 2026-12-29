"""What counts as news about the squad while an order or a wait runs."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from kenshi_agent.config import PlanningConfig
from kenshi_agent.core.observation import Observation
from kenshi_agent.core.operation import (
    ControlMode,
    PerformCharacterOrderAction,
    RespondToImmediateThreatAction,
)
from kenshi_agent.core.telemetry import CharacterState, GameState, TelemetrySnapshot, Vec3
from kenshi_agent.core.world import WorldStateRevision
from kenshi_agent.execution.handlers import movement
from kenshi_agent.squad_alarm import SquadWatch, order_starts_a_fight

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
                            in_combat=name in self.fighting,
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


def test_the_fight_somebody_was_sent_into_is_not_news() -> None:
    squad = Squad()
    squad.watch.fight_was_ordered(["Zill"])
    squad.live(20)
    squad.fighting = {"Zill"}
    squad.live(1)
    squad.fighting = {"Zill", "Ruka"}
    squad.live(1)
    assert squad.watch.news is None
    # Only that one: the next fight was not asked for.
    squad.fighting = set()
    squad.live(20)
    squad.fighting = {"Zill"}
    squad.live(1)
    assert squad.watch.news == "Zill got into a fight"


def test_an_answered_fight_is_not_news_but_somebody_knocked_out_in_it_is() -> None:
    squad = Squad()
    squad.fighting, squad.unconscious = {"Zill"}, {"Ruka"}
    squad.live(1)
    assert squad.watch.news == "Zill got into a fight and Ruka lost consciousness"
    squad.watch.fight_was_answered()
    assert squad.watch.news == "Ruka lost consciousness"


def test_a_stale_snapshot_is_not_believed() -> None:
    squad = Squad()
    squad.stale, squad.fighting = True, {"Zill"}
    squad.live(5)
    assert squad.watch.news is None


@pytest.mark.parametrize(
    ("order", "fight"),
    [
        ("melee_attack", True),
        ("unprovoked_focused_melee_attack", True),
        ("stealth_knockout", True),
        ("player_talk_to", False),
        ("loot_target", False),
        ("first_aid_order", False),
    ],
)
def test_which_orders_start_a_fight(order: str, fight: bool) -> None:
    assert order_starts_a_fight(order) is fight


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


@pytest.mark.parametrize(
    ("order", "news"),
    [
        ("melee_attack", "Ruka lost consciousness"),
        ("loot_target", "Zill got into a fight and Ruka lost consciousness"),
    ],
)
def test_attacking_somebody_is_the_order_that_expects_a_fight(
    monkeypatch: pytest.MonkeyPatch, order: str, news: str
) -> None:
    async def operation(*_args: object, **_options: object) -> None: ...

    squad, options = run_handler(
        monkeypatch,
        movement.NativeMovementHandler(operation, PlanningConfig()),  # type: ignore[arg-type]
        PerformCharacterOrderAction(target_id="bandit", order=order),
    )
    assert squad.watch.news == news
    assert options.get("heed_squad_alarm", True) is True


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
