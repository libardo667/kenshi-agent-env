"""What the agent is told came of an order, checked against run 20261230-topics-01.

Ruka bandaged Zill for half a minute there while three outcomes said that nothing
had changed. Then an order to splint him was refused by Kenshi, because nobody had
a splint kit, and the agent was told `movement_stalled`.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from kenshi_agent.core.operation import WaitAction
from kenshi_agent.core.telemetry import (
    CharacterState,
    NativeCommandAcknowledgement,
    TelemetrySnapshot,
)
from kenshi_agent.core.transport import ActionReceipt
from kenshi_agent.member_changes import member_changes
from kenshi_agent.native_results import explain_native_result
from kenshi_agent.outcome_recorder import OutcomeRecorder
from kenshi_agent.reporting import describe_receipt

REFUSED = Path(__file__).parent / "fixtures/native_commands/valid_refused_acknowledgement.json"


def _part(name: str, hp: float, treated: float = 0.0, **facts: Any) -> dict[str, Any]:
    return {
        "name": name,
        "current_hp": hp,
        "max_hp": 100.0,
        "stun_damage": 0.0,
        "treated_hp": treated,
        "splinted_hp": 0.0,
        "vital": name == "Chest",
        "robotic": False,
        "missing": False,
    } | facts


def _member(name: str, *parts: dict[str, Any], **facts: Any) -> dict[str, Any]:
    return {
        "id": f"char-{name.lower()}",
        "name": name,
        "alive": True,
        "conscious": True,
        "in_bed": False,
        "body_parts": list(parts),
    } | facts


def _look(*members: dict[str, Any], selected: str = "Ruka") -> TelemetrySnapshot:
    chosen = f"char-{selected.lower()}"
    return TelemetrySnapshot.model_validate(
        {
            "roster": list(members),
            "primary_character_id": chosen,
            "selected_character_ids": [chosen],
        }
    )


def _told(before: dict[str, Any], after: dict[str, Any]) -> dict[str, bool]:
    changes = member_changes(
        CharacterState.model_validate(before), CharacterState.model_validate(after)
    )
    return {change.label: change.decision_relevant for change in changes}


def _judge_waiting(before: TelemetrySnapshot, after: TelemetrySnapshot) -> tuple[str, str]:
    assessment, feedback = OutcomeRecorder._assess_outcome(
        ActionReceipt(
            action=WaitAction(seconds=10.0), accepted=True, executed=True, dry_run=False
        ),
        after,
        visual_change=0.0,
        telemetry_changes=OutcomeRecorder._telemetry_changes_detailed(before, after),
        movement_distance=0.0,
    )
    return assessment.value, feedback


def test_waiting_while_a_friend_is_bandaged_is_not_nothing() -> None:
    ruka = _member("Ruka", current_goal="First aid")
    before = _look(ruka, _member("Zill", _part("Chest", -59.0, 0.0), conscious=False))
    after = _look(ruka, _member("Zill", _part("Chest", -62.0, 60.0), conscious=False))

    assert OutcomeRecorder._telemetry_changes(before, after) == [
        "Zill was treated, damage left untreated: Chest 159 -> 102"
    ]
    assert _judge_waiting(before, after)[0] == "changed"
    assert _judge_waiting(before, before)[0] == "no_op"


@pytest.mark.parametrize(
    ("before", "after", "label", "came_about"),
    [
        # Kenshi turns treated damage into health, which nobody did just now.
        ((20.0, 80.0), (24.0, 76.0), "Zill healed: Chest 20 -> 24", False),
        (
            (20.0, 0.0),
            (17.0, 0.0),
            "Zill got worse for want of treatment: Chest 20 -> 17",
            False,
        ),
        ((100.0, 0.0), (60.0, 0.0), "Zill got hurt: Chest 100 -> 60", True),
        ((20.0, 80.0), (5.0, 80.0), "Zill got hurt: Chest 20 -> 5", True),
    ],
)
def test_what_time_does_to_a_body_is_told_apart_from_what_somebody_did(
    before: tuple[float, float], after: tuple[float, float], label: str, came_about: bool
) -> None:
    old = _member("Zill", _part("Chest", *before))
    new = _member("Zill", _part("Chest", *after))

    assert _told(old, new) == {label: came_about}
    assert _told(old, old) == {}
    # Walking on does not become progress because somebody is healing meanwhile.
    judged, feedback = _judge_waiting(_look(old, selected="Zill"), _look(new, selected="Zill"))
    assert judged == ("changed" if came_about else "no_op")
    assert came_about or "came with that time" in feedback


def test_the_end_of_a_treatment_is_told() -> None:
    old = _member("Zill", _part("Chest", 20.0, 40.0), _part("Left Leg", 30.0, 50.0))
    halfway = _member("Zill", _part("Chest", 20.0, 80.0), _part("Left Leg", 30.0, 49.0))
    done = _member("Zill", _part("Chest", 20.0, 80.0), _part("Left Leg", 30.0, 70.0))
    ended = "Zill has no wound left that gets worse"

    assert ended not in _told(old, halfway)
    assert ended in _told(halfway, done)
    assert ended not in _told(done, done)


@pytest.mark.parametrize(
    ("old", "new", "label"),
    [
        ({"conscious": False}, {"conscious": True}, "Zill came to"),
        ({"conscious": True}, {"conscious": False}, "Zill passed out"),
        ({"alive": True}, {"alive": False}, "Zill died"),
        ({"in_bed": False}, {"in_bed": True}, "Zill is in a bed now"),
        ({"in_bed": True}, {"in_bed": False}, "Zill is out of bed"),
        (
            {"current_goal": "First aid"},
            {"current_goal": "Aimless"},
            "Zill current goal: 'First aid' -> 'Aimless'",
        ),
        ({"in_combat": False}, {"in_combat": True}, "Zill in combat: False -> True"),
        ({"hunger": 2.0}, {"hunger": 1.5}, "Zill nutrition reserve: 2.00 -> 1.50"),
        # What the mod did not say is not something that happened.
        ({"conscious": None}, {"conscious": True}, None),
        ({"in_bed": None}, {"in_bed": False}, None),
    ],
)
@pytest.mark.parametrize("selected", ["Ruka", "Zill"])
def test_everybody_is_told_about_whoever_is_selected(
    old: dict[str, Any], new: dict[str, Any], label: str | None, selected: str
) -> None:
    ruka = _member("Ruka")
    before = _look(ruka, _member("Zill", **old), selected=selected)
    after = _look(ruka, _member("Zill", **new), selected=selected)

    assert OutcomeRecorder._telemetry_changes(before, after) == ([label] if label else [])


def test_choosing_somebody_else_does_not_compare_two_people() -> None:
    """Selecting Slowline read as `Slowline moved 2157.74 world units`."""

    ruka = _member(
        "Ruka", conscious=False, indoors=False, hunger=1.6, position={"x": 0, "y": 0, "z": 0}
    )
    slowline = _member("Slowline", indoors=True, hunger=2.4, position={"x": 2157, "y": 0, "z": 0})
    before = _look(ruka, slowline, selected="Ruka")
    after = _look(ruka, slowline, selected="Slowline")

    changes = OutcomeRecorder._telemetry_changes(before, after)
    assert changes and all(change.startswith("selected character") for change in changes)


def test_goods_are_named_and_not_only_counted() -> None:
    def carrying(*goods: tuple[str, int], **facts: Any) -> dict[str, Any]:
        rows = [{"name": name, "quantity": many} for name, many in goods]
        return _member("Ruka", inventory=rows, **facts)

    old = carrying(("Raw Iron", 2), ("Dried Meat", 1), ("Dried Meat", 1))
    assert _told(old, carrying(("Raw Iron", 5), ("Dried Meat", 1))) == {
        "Ruka inventory: +3 Raw Iron, -1 Dried Meat": True
    }
    restacked = carrying(("Raw Iron", 2), ("Dried Meat", 2))
    assert _told(old, restacked) == {
        "Ruka has the same goods, worn, stored or stacked differently": True
    }
    # A list with rows left out does not prove that anything is gone.
    (label,) = _told(old, carrying(("Raw Iron", 2), inventory_complete=False))
    assert "not complete" in label and "Dried Meat" not in label


def test_orders_are_named() -> None:
    def working(*orders: str) -> dict[str, Any]:
        def channel(*names: str) -> dict[str, Any]:
            return {
                "items": [
                    {
                        "task_value": 25,
                        "task_name": name,
                        "subject_id": "char-zill",
                        "description": "First aid" if name == "FIRST_AID_ORDER" else None,
                        "position": place,
                    }
                    for place, name in enumerate(names)
                ],
                "completeness": "complete",
                "known_total": len(names),
            }

        return _member(
            "Ruka",
            work={
                "has_player_orders": bool(orders),
                "ordinary_orders": channel(*orders),
                "jobs_enabled": True,
                "jobs": channel(),
                "permanent_jobs": channel(),
                "current_activity": None,
            },
        )

    assert _told(working("FIRST_AID_ORDER"), working()) == {
        "Ruka orders: ['First aid'] -> []": True
    }
    assert _told(working(), working("SPLINT_ORDER")) == {
        "Ruka orders: [] -> ['SPLINT_ORDER']": True
    }


def test_a_record_too_long_to_keep_says_so_and_keeps_what_matters() -> None:
    def squad(shift: float, goal: str) -> TelemetrySnapshot:
        return _look(
            *(
                _member(f"P{n}", current_goal=goal, position={"x": shift, "y": 0, "z": 0})
                for n in range(20)
            ),
            selected="P0",
        )

    changes = OutcomeRecorder._telemetry_changes_detailed(squad(0, "Idle"), squad(9, "Walk"))
    told = OutcomeRecorder._told(changes)

    assert len(changes) == 40 and len(told) == 30
    assert sum("current goal" in label for label in told) == 20
    assert told[-1] == "and 11 more changes"
    assert OutcomeRecorder._told(changes[:30]) == [change.label for change in changes[:30]]


def test_a_refused_order_is_told_in_kenshis_own_words() -> None:
    answer = NativeCommandAcknowledgement.model_validate_json(REFUSED.read_bytes())
    told = explain_native_result(answer)

    assert "nothing was ordered" in told
    assert 'Ruka refused: "I don\'t have a splint kit."' in told
    assert "Beep refused, and Kenshi did not say why." in told

    # One of two refusing does not stop the other, and is still told.
    taken = answer.model_copy(
        update={"reason": "context_task_started", "refusals": answer.refusals[:1]}
    )
    assert "Ruka refused" in explain_native_result(taken)
    assert "nothing was ordered" not in explain_native_result(taken)

    # Whoever watches the run hears it too.
    receipt = ActionReceipt(
        action=WaitAction(seconds=1.0),
        accepted=False,
        executed=False,
        dry_run=False,
        error_type="NativeCommandRejected",
        native_acknowledgement=answer,
    )
    assert describe_receipt(receipt) == 'Ruka says: "I don\'t have a splint kit."'


def test_a_mod_that_does_not_know_refusals_is_still_understood() -> None:
    older = json.loads(REFUSED.read_text())
    del older["refusals"]

    assert NativeCommandAcknowledgement.model_validate(older).refusals == []
