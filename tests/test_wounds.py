"""What the agent is told about wounds, checked against run 20261230-trade-01."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import pytest

from kenshi_agent.advisor import advisor_world_payload
from kenshi_agent.affordances import enumerate_affordance_set
from kenshi_agent.core.observation import Observation
from kenshi_agent.core.planning import ControlMode
from kenshi_agent.core.telemetry import (
    BodyPartState,
    CharacterState,
    GameState,
    TelemetrySnapshot,
    UIState,
    WorldTarget,
)
from kenshi_agent.planner_context import render_planner_payload
from kenshi_agent.wounds import roster_wound_digest

NOW = datetime(2026, 12, 30, tzinfo=UTC)


def _part(name: str, hp: float, **facts: Any) -> BodyPartState:
    return BodyPartState(
        **{
            "name": name,
            "current_hp": hp,
            "max_hp": 100.0,
            "stun_damage": 0.0,
            "treated_hp": 0.0,
            "splinted_hp": 0.0,
            "vital": name in {"Head", "Stomach", "Chest"},
            "robotic": False,
            "missing": False,
        }
        | facts
    )


def _person(name: str, *parts: BodyPartState, **facts: Any) -> CharacterState:
    return CharacterState(
        **{
            "id": f"char-{name.lower()}",
            "name": name,
            "alive": True,
            "conscious": True,
            "in_bed": False,
            "blood": 79.0,
            "knockout_seconds": 0.0,
            "knockout_point": -10.0,
            "body_parts": list(parts),
        }
        | facts
    )


def _slowline(**facts: Any) -> CharacterState:
    return _person("Slowline", _part("Stomach", 30.0, stun_damage=25.0), **facts)


def _member(person: CharacterState) -> dict[str, Any]:
    member: dict[str, Any] = roster_wound_digest([person])["members"][0]
    return member


@pytest.mark.parametrize(
    ("hp", "treated", "state", "worsens"),
    [
        (30.0, 0.0, "getting worse until treated", True),
        # Kenshi's line is a fifth of the part's health left open.
        (79.0, 0.0, "getting worse until treated", True),
        (81.0, 0.0, "slight", False),
        (30.0, 70.0, "treated and healing", False),
        (30.0, 45.0, "getting worse until treated", True),
    ],
)
def test_a_wound_worsens_by_what_is_left_untreated(
    hp: float, treated: float, state: str, worsens: bool
) -> None:
    person = _person("Zill", _part("Left Arm", hp, treated_hp=treated))

    assert _member(person)["wounds"][0]["state"] == state
    assert _member(person)["getting_worse"] == (["Left Arm"] if worsens else [])


def test_a_bed_stops_wounds() -> None:
    assert _member(_slowline(in_bed=True))["getting_worse"] == []
    assert _member(_slowline(in_bed=True))["wounds"][0]["state"] == "needs treatment"


def test_robotic_parts_are_spared_only_when_not_vital() -> None:
    skeleton = _person(
        "Burn", _part("Chest", 20.0, robotic=True), _part("Left Arm", 20.0, robotic=True)
    )

    assert _member(skeleton)["getting_worse"] == ["Chest"]


@pytest.mark.parametrize(("conscious", "worsens"), [(True, []), (False, ["Chest"])])
def test_a_self_healing_part_treats_itself_only_while_awake(
    conscious: bool, worsens: list[str]
) -> None:
    animal = _person("Garru", _part("Chest", 20.0, self_healing=True), conscious=conscious)

    assert _member(animal)["getting_worse"] == worsens


def test_facts_the_mod_did_not_send_are_not_guessed() -> None:
    old = BodyPartState(name="Chest", current_hp=20.0, max_hp=100.0)

    assert _member(_person("Ruka", old))["wounds"][0]["state"] == "unknown"
    assert _member(_person("Ruka", old))["getting_worse"] == []


def test_stun_counts_towards_passing_out() -> None:
    # 30 health looks safe. Kenshi sees 5, and falls at -10.
    assert _member(_slowline())["closest_to_passing_out"] == {
        "part": "Stomach",
        "points_before_passing_out": 15.0,
    }
    out = _person(
        "Slowline",
        _part("Stomach", 19.0, stun_damage=31.0),
        _part("Left Arm", 5.0, stun_damage=20.0),
        conscious=False,
        knockout_seconds=42.0,
    )
    held = out.model_copy(update={"held_down_by_wounds": True})
    # Without that mark only the clock keeps somebody down.
    assert _member(out)["knocked_out_by"] == ["out for 42 more game seconds"]
    assert _member(held)["knocked_out_by"] == [
        "out for 42 more game seconds",
        "Stomach at -12, has to get back to 0",
    ]


def test_somebody_starving_is_not_said_to_wake_soon() -> None:
    starving = _person("Ruka", conscious=False, hunger=0.05, knockout_seconds=8.0)
    unexplained = _person("Ruka", conscious=False, hunger=2.4)

    assert _member(starving)["knocked_out_by"] == [
        "out for 8 more game seconds",
        "starving, and faints again and again until fed",
    ]
    assert _member(unexplained)["knocked_out_by"] == ["nothing Kenshi reported explains it"]


@pytest.mark.parametrize("people", [1, 8, 30, 256])
def test_a_badly_hurt_squad_keeps_its_choices(people: int) -> None:
    observation = _observation()
    assert observation.telemetry is not None
    parts = [_part(f"Part {index}", 20.0) for index in range(7)]
    crowd = [_person(f"Somebody with a long name {index}", *parts) for index in range(people)]
    worst = _person("Worst", _part("Chest", 1.0))
    telemetry = observation.telemetry.model_copy(
        update={"roster": [*observation.telemetry.roster, *crowd, worst]}
    )

    offers = enumerate_affordance_set(
        observation.model_copy(update={"telemetry": telemetry})
    ).offers

    waiting = next(offer for offer in offers if offer.semantic == "wait").description
    # Zill, Slowline, the crowd and the worst: named, or counted as left out.
    left_out = people + 3 - waiting.split("treated: ")[1].count("(")
    assert "treated: Worst (Chest 1/100)" in waiting
    assert (f"and {left_out} more people" in waiting) is (left_out > 0)


def _observation() -> Observation:
    selected = _slowline()
    zill = _person("Zill", _part("Left Arm", 27.0), _part("Chest", 95.0), conscious=False)
    ruka = _person("Ruka", _part("Head", 42.0, treated_hp=58.0), conscious=False)
    return Observation(
        run_id="wounds",
        step_index=18,
        observed_at=NOW,
        mode="live",
        control_mode=ControlMode.NATIVE_ASSISTED,
        telemetry=TelemetrySnapshot(
            captured_at=NOW,
            sequence=1,
            source="test",
            identity_session_id="wounds",
            capabilities=[
                "nearby.characters",
                "nearby.orderable_tasks",
                "control.perform_character_order",
                "control.perform_context_action",
                "world.context_targets",
                "game.pause",
                "identity.stable_handles",
                "roster.health",
            ],
            game=GameState(loaded=True, paused=False),
            ui=UIState(active_screen="world", modal_open=False, dialogue_open=False),
            primary_character_id=selected.id,
            selected_character_ids=[selected.id],
            roster=[ruka, zill, selected],
            world_targets=[
                WorldTarget.model_validate(
                    {
                        "id": person.id,
                        "name": person.name,
                        "kind": "squad_character",
                        "position": {"x": 0.0, "y": 0.0, "z": 0.0},
                        "distance": 5.0,
                        "context_actions": ["first_aid"],
                        "default_task": "first_aid",
                        "advertised_tasks_probed": True,
                        "advertised_tasks": [
                            {"value": 25, "name": "FIRST_AID_ORDER", "source": "menu"}
                        ],
                    }
                )
                for person in (ruka, zill, selected)
            ],
        ),
    )


def test_waiting_and_first_aid_both_name_the_wounds_getting_worse() -> None:
    offers = enumerate_affordance_set(_observation()).offers
    waiting = next(offer for offer in offers if offer.semantic == "wait")
    aid = {
        offer.target.label: offer.description
        for offer in offers
        if offer.semantic.startswith("first_aid") and offer.target is not None
    }

    assert waiting.description.endswith(
        "Getting worse until treated: Slowline (Stomach 30/100); Zill (Left Arm 27/100)."
    )
    assert aid["Zill"].endswith("Getting worse until treated: Zill (Left Arm 27/100).")
    assert "for their own wounds" in aid["Slowline"]
    assert aid["Slowline"].endswith("Slowline (Stomach 30/100).")
    assert "Getting worse" not in aid["Ruka"]


def test_agent_adviser_and_record_all_get_everybodys_wounds() -> None:
    observation = _observation()
    planner = json.loads(render_planner_payload(observation))
    adviser = advisor_world_payload(observation)
    record = observation.log_digest()["telemetry"]["squad"]

    assert planner["roster_wounds"] == adviser["roster_wounds"]
    # Told once, not again as raw numbers beside it.
    assert "stun_damage" not in json.dumps(planner["telemetry"])
    assert "stun_damage" not in json.dumps(adviser["telemetry"])
    assert [
        (member["name"], member["getting_worse"])
        for member in planner["roster_wounds"]["members"]
    ] == [("Ruka", []), ("Zill", ["Left Arm"]), ("Slowline", ["Stomach"])]
    assert [
        (member["name"], member["conscious"], [part["name"] for part in member["hurt_parts"]])
        for member in record
    ] == [
        ("Ruka", False, ["Head"]),
        ("Zill", False, ["Left Arm", "Chest"]),
        ("Slowline", True, ["Stomach"]),
    ]
