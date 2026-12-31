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

from kenshi_agent.continuity import ContinuityLedger
from kenshi_agent.core.observation import Observation
from kenshi_agent.core.operation import ControlMode, WaitAction
from kenshi_agent.core.telemetry import (
    CharacterState,
    NativeCommandAcknowledgement,
    TelemetrySnapshot,
)
from kenshi_agent.core.transport import ActionReceipt
from kenshi_agent.core.world import WorldStateRevision
from kenshi_agent.member_changes import member_changes
from kenshi_agent.native_results import explain_native_result
from kenshi_agent.outcome_recorder import OutcomeRecorder, _OutcomeIntent
from kenshi_agent.reporting import describe_receipt
from kenshi_agent.session_log import SessionLogger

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
        "Zill was treated, damage left untreated: Chest 159 -> 102",
        "Zill lost health where a wound was open: Chest -59 -> -62",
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
            "Zill lost health where a wound was open: Chest 20 -> 17",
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


def test_a_blow_on_an_open_wound_is_not_put_down_to_time() -> None:
    """Both look the same from here, so only somebody out of a fight is spared the question."""

    old = _member("Zill", _part("Chest", 20.0), in_combat=True)
    new = _member("Zill", _part("Chest", -40.0), in_combat=True)

    assert _told(old, new) == {"Zill lost health where a wound was open: Chest 20 -> -40": True}
    assert _judge_waiting(_look(old, selected="Zill"), _look(new, selected="Zill"))[0] == "changed"


def test_everything_that_happened_to_one_part_is_told() -> None:
    struck_while_treated = _told(
        _member("Zill", _part("Chest", 85.0)), _member("Zill", _part("Chest", 10.0, 60.0))
    )
    assert struck_while_treated == {
        "Zill was treated, damage left untreated: Chest 15 -> 30": True,
        "Zill got hurt: Chest 85 -> 10": True,
    }
    stunned = _member("Zill", _part("Head", 100.0, stun_damage=70.0))
    fresh = _member("Zill", _part("Head", 100.0))
    assert _told(fresh, stunned) == {"Zill got hurt: stun on Head 0 -> 70": True}
    assert _told(stunned, fresh) == {"Zill healed: stun on Head 70 -> 0": False}


@pytest.mark.parametrize(
    "parts", [[], [_part("Chest", 20.0, treated_hp=None)], [_part("Chest", 0.0, missing=True)]]
)
def test_not_knowing_or_losing_a_part_is_no_all_clear(parts: list[dict[str, Any]]) -> None:
    told = _told(_member("Zill", _part("Chest", 20.0)), _member("Zill", *parts))

    assert not any("no wound left" in label for label in told)


@pytest.mark.parametrize(
    ("before", "after", "matters"),
    [(2.4, 2.2, False), (2.4, 2.45, None), (2.2, 2.4, True), (2.1, 1.9, True)],
)
def test_getting_hungry_is_times_doing_until_it_matters(
    before: float, after: float, matters: bool | None
) -> None:
    told = _told(_member("Zill", hunger=before), _member("Zill", hunger=after))

    assert list(told.values()) == ([] if matters is None else [matters])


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
        # Kenshi counts anybody carried as unconscious, and Zill was wide awake.
        (
            {"can_act": True, "carried": False},
            {"can_act": False, "carried": True},
            "Zill was picked up and is being carried",
        ),
        (
            {"can_act": False, "carried": True},
            {"can_act": True, "carried": False},
            "Zill is no longer being carried",
        ),
        (
            {"can_act": True, "carried": False},
            {"can_act": False, "carried": False},
            "Zill is awake but lies limp or plays dead",
        ),
        (
            {"can_act": False, "carried": False},
            {"can_act": True, "carried": False},
            "Zill can act again",
        ),
        (
            {"carried": False, "carrying_id": None},
            {"carried": False, "carrying_id": "char-ruka"},
            "Zill carries somebody now",
        ),
        (
            {"carried": False, "carrying_id": "char-ruka"},
            {"carried": False, "carrying_id": None},
            "Zill no longer carries anybody",
        ),
        ({}, {"carried": False}, None),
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


def test_where_somebody_ended_up_does_not_need_them_selected(tmp_path: Path) -> None:
    def seen(sequence: int, x: float, *selected: str) -> Observation:
        ruka = _member("Ruka", position={"x": x, "y": 0, "z": 0})
        chosen = {"selected_character_ids": list(selected)}
        return Observation(
            run_id="run",
            step_index=0,
            mode="live",
            control_mode=ControlMode.NATIVE_ASSISTED,
            world_revision=WorldStateRevision(telemetry_sequence=sequence),
            telemetry=TelemetrySnapshot.model_validate({"roster": [ruka]} | chosen),
        )

    ledger = ContinuityLedger(run_id="run", action_outcome_limit=4)
    logger = SessionLogger(tmp_path / "events.jsonl", "run")
    recorder = OutcomeRecorder(
        ledger=ledger,
        logger=logger,
        reporter=None,
        run_id="run",
        decorate=lambda seen: seen,
        log_observation=lambda _: None,
        log_world_state_update=lambda _: None,
        state_store=lambda: None,
    )
    try:
        recorder.record_action_outcome(
            _OutcomeIntent("walk"),
            ActionReceipt(
                action=WaitAction(seconds=1.0), accepted=True, executed=True, dry_run=False
            ),
            seen(1, 0.0, "char-ruka"),
            seen(2, 100.0),
            plan_id="plan",
            plan_version=1,
            step_id="step",
        )
    finally:
        logger.close()

    written = json.loads((tmp_path / "events.jsonl").read_text().splitlines()[-1])["payload"]
    assert written["selected_character_name"] == "Ruka"
    assert written["position_before"]["x"] == 0.0
    assert written["position_after"]["x"] == 100.0
    assert "Ruka moved 100.00 world units" in written["telemetry_changes"]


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
