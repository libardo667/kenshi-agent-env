"""What the agent is told once an order it gave has ended."""

from __future__ import annotations

from itertools import product
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from test_continuous_runtime import SquadUnderWayEnvironment, run_under_way
from test_places import SQUAD, _place, _town

from kenshi_agent.core.observation import Observation
from kenshi_agent.core.operation import MoveInDirectionAction
from kenshi_agent.core.telemetry import (
    NativeCommandAcknowledgement,
    NativeCommandStatus,
    NativeControlState,
)
from kenshi_agent.core.transport import ActionReceipt, Transition
from kenshi_agent.execution.kernel import _latest_acknowledgement, _unfinished
from kenshi_agent.execution.types import OperationResult, OperationStatus
from kenshi_agent.operation_definitions import NATIVE_WALK_DESTINATION_REACHED_RESULT
from kenshi_agent.outcome_recorder import OutcomeRecorder, _OutcomeIntent
from kenshi_agent.reporting import describe_receipt
from kenshi_agent.tooling.overlay import event_category, format_event

WALK = MoveInDirectionAction(
    bearing_degrees=90.0, distance_units=250.0, expected_effect="walk east"
)


@pytest.mark.parametrize("frames_ahead", [0, 1000])
@pytest.mark.parametrize("adopted", [False, True])
def test_the_agent_is_told_that_a_walk_arrived(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, frames_ahead: int, adopted: bool
) -> None:
    """The reading taken at dispatch can hold a newer frame than any after it.

    An order that was already under way is taken over with the ID it had.
    """

    dispatch = SquadUnderWayEnvironment.dispatch
    acknowledgement = SquadUnderWayEnvironment.acknowledgement

    def with_its_own_id(
        self: SquadUnderWayEnvironment,
    ) -> list[NativeCommandAcknowledgement]:
        return [
            item.model_copy(update={"command_id": "cmd-" + "b" * 32})
            for item in acknowledgement(self)
        ]

    if adopted:
        monkeypatch.setattr(SquadUnderWayEnvironment, "acknowledgement", with_its_own_id)

    async def with_a_new_frame(
        self: SquadUnderWayEnvironment, *args: Any, **kwargs: Any
    ) -> Transition:
        transition = await dispatch(self, *args, **kwargs)
        revision = transition.observation.world_revision
        revision = revision.model_copy(
            update={"frame_sequence": (revision.frame_sequence or 0) + frames_ahead}
        )
        return transition.model_copy(
            update={
                "observation": transition.observation.model_copy(
                    update={"world_revision": revision}
                ),
                "receipt": transition.receipt.model_copy(
                    update={
                        "completed_at_revision": revision,
                        "native_acknowledgement": self.acknowledgement()[0],
                    }
                ),
            }
        )

    monkeypatch.setattr(SquadUnderWayEnvironment, "dispatch", with_a_new_frame)

    environment, planner, _ = run_under_way(tmp_path, WALK, trouble=None)

    assert environment.finished.is_set()
    [walk] = planner.shown[1].recent_action_outcomes
    assert walk.semantic_status == "completed"
    assert NATIVE_WALK_DESTINATION_REACHED_RESULT in walk.receipt_message


def _acknowledgement(status: NativeCommandStatus) -> NativeCommandAcknowledgement:
    return NativeCommandAcknowledgement(
        command_id="cmd-" + "a" * 32,
        command="go_to_place",
        status=status,
        reason=f"because_{status.value}",
        target_id="bar",
        selected_character_ids=["actor-1"],
        based_on_telemetry_sequence=1,
        acknowledged_at_telemetry_sequence=2,
        accepted_at_telemetry_sequence=(
            None if status is NativeCommandStatus.REJECTED else 2
        ),
        terminal_at_telemetry_sequence=(
            None if status is NativeCommandStatus.ACCEPTED else 3
        ),
    )


@pytest.mark.parametrize(
    ("held", "latest", "succeeded"),
    list(
        product([None, *NativeCommandStatus], [None, *NativeCommandStatus], [True, False])
    ),
)
def test_the_last_answer_about_an_order_is_the_one_kept(
    held: NativeCommandStatus | None, latest: NativeCommandStatus | None, succeeded: bool
) -> None:
    observation = _town([])
    assert observation.telemetry is not None
    observation.telemetry.controller_commands = NativeControlState(
        available=True, commands=[_acknowledgement(latest)] if latest else []
    )
    receipt = ActionReceipt(
        action=WALK,
        accepted=True,
        executed=True,
        dry_run=False,
        native_acknowledgement=_acknowledgement(held) if held else None,
    )

    kept = _latest_acknowledgement(
        receipt, observation, "cmd-" + "a" * 32, succeeded=succeeded
    )
    status = kept.status if kept else None

    gave_up = {NativeCommandStatus.CANCELLED, NativeCommandStatus.REJECTED}
    if latest is None:
        assert status is held
    elif latest is NativeCommandStatus.ACCEPTED:
        # An order that has ended never goes back to being under way.
        assert status is (held or latest)
    elif succeeded and latest in gave_up:
        assert status is held
    else:
        assert status is latest


@pytest.mark.parametrize("ended", list(NativeCommandStatus))
def test_a_failed_operation_never_reads_as_completed(ended: NativeCommandStatus) -> None:
    """A retreat can walk its whole distance with the attacker still there."""

    ledger = MagicMock()
    ledger.next_action_outcome_id.return_value = "ao-1"
    recorder = OutcomeRecorder(
        ledger=ledger,
        logger=MagicMock(),
        reporter=None,
        run_id="run",
        decorate=lambda observation: observation,
        log_observation=MagicMock(),
        log_world_state_update=MagicMock(),
        state_store=lambda: None,
    )
    recorder.record_action_outcome(
        _OutcomeIntent("Get away."),
        ActionReceipt(
            action=WALK,
            accepted=True,
            executed=True,
            dry_run=False,
            message="The immediate threat remains.",
            error_type="OperationFailed",
            native_acknowledgement=_acknowledgement(ended),
        ),
        _town([]),
        _town([]),
        plan_id="plan",
        plan_version=1,
        step_id="step",
    )

    [outcome] = ledger.record_action_outcome.call_args.args
    assert outcome.semantic_status not in {"completed", "accepted"}
    assert outcome.controller_verified is False


@pytest.mark.parametrize("ended", [None, *NativeCommandStatus])
def test_an_order_left_for_the_agent_to_decide_is_not_called_a_failure(
    ended: NativeCommandStatus | None,
) -> None:
    receipt = ActionReceipt(
        action=WALK,
        accepted=True,
        executed=True,
        dry_run=False,
        message="issued",
        native_acknowledgement=None if ended is None else _acknowledgement(ended),
    )
    observation = _town([])

    def told(handed_back: bool) -> dict[str, str]:
        return _unfinished(
            OperationResult(
                status=OperationStatus.FAILED,
                observation=observation,
                reason="Stopped watching.",
                handed_back=handed_back,
            ),
            receipt,
        )

    assert told(False) == {"error_type": "OperationFailed", "message": "Stopped watching."}
    assert told(True)["error_type"] == "OperationInterrupted"
    # What the agent is told has become of the order is what the mod last said.
    said = {
        NativeCommandStatus.ACCEPTED: "will carry on with it",
        NativeCommandStatus.COMPLETED: "has finished this order",
        NativeCommandStatus.CANCELLED: "has ended unfinished",
        NativeCommandStatus.REJECTED: "did not take this order",
    }
    message = told(True)["message"]
    assert [status for status, words in said.items() if words in message] == (
        [] if ended is None else [ended]
    )
    # Whoever watches the run is not told of a failure either.
    left = receipt.model_copy(update=told(True))
    failed = receipt.model_copy(update=told(False))
    for shown, status in ((left, "LEFT"), (failed, "FAILED")):
        record = {"event_type": "action_receipt", "payload": shown.model_dump(mode="json")}
        assert status in (format_event(record) or "")
        assert (event_category(record) == "error") is (status == "FAILED")
        assert ("didn't work" in describe_receipt(shown)) is (status == "FAILED")


def _said(before: Observation, after: Observation) -> list[str]:
    return [
        label
        for label in OutcomeRecorder._telemetry_changes(before.telemetry, after.telemetry)
        if "inside" in label or "came out" in label
    ]


def _with_indoors(observation: Observation, indoors: bool | None) -> Observation:
    assert observation.telemetry is not None
    for member in observation.telemetry.roster:
        member.indoors = indoors
    return observation


def test_going_from_one_shop_straight_into_the_next_names_the_next() -> None:
    def standing_in(bar: tuple[str, ...], shop: tuple[str, ...]) -> Observation:
        return _with_indoors(
            _town(
                [
                    _place("bar", inside=bar, use="bar"),
                    _place("shop", inside=shop, use="shop", name="Travel Gear"),
                ]
            ),
            True,
        )

    before = standing_in(("actor-1", "actor-2"), ())
    after = standing_in(("actor-2",), ("actor-1",))

    assert _said(before, before) == []
    assert _said(before, after) == ["actor-1 is now inside shop 'Travel Gear'"]


def test_a_building_that_comes_into_view_was_not_just_entered() -> None:
    """The list covers what is around whoever is selected, and that can change."""

    in_the_bar = [_place("bar", inside=("actor-3",), use="bar")]
    after = _with_indoors(_town(in_the_bar, selected=SQUAD[1:2]), True)

    def news(indoors: bool | None, *, bar_was_listed: bool) -> list[str]:
        places = [_place("bar", use="bar")] if bar_was_listed else []
        return _said(_with_indoors(_town(places), indoors), after)

    assert news(True, bar_was_listed=False) == []
    assert news(None, bar_was_listed=False) == []
    entered = ["actor-3 is now inside bar 'Longhouse'"]
    assert news(False, bar_was_listed=False) == entered
    assert news(True, bar_was_listed=True) == entered


def test_only_somebody_seen_outside_is_said_to_have_come_out() -> None:
    before = _with_indoors(_town([_place("bar", inside=("actor-1",), use="bar")]), True)

    assert _said(before, _with_indoors(_town([]), True)) == []
    assert _said(before, _with_indoors(_town([]), None)) == []
    assert _said(before, _with_indoors(_town([]), False)) == [
        "actor-1 came out of bar 'Longhouse'"
    ]
