"""What the agent is told once an order it gave has ended."""

from __future__ import annotations

from itertools import product
from pathlib import Path
from typing import Any

import pytest
from test_continuous_runtime import SquadUnderWayEnvironment, run_under_way
from test_places import _place, _town

from kenshi_agent.core.observation import Observation
from kenshi_agent.core.operation import MoveInDirectionAction
from kenshi_agent.core.telemetry import (
    NativeCommandAcknowledgement,
    NativeCommandStatus,
    NativeControlState,
)
from kenshi_agent.core.transport import ActionReceipt, Transition
from kenshi_agent.execution.kernel import _latest_acknowledgement
from kenshi_agent.operation_definitions import NATIVE_WALK_DESTINATION_REACHED_RESULT
from kenshi_agent.outcome_recorder import OutcomeRecorder

WALK = MoveInDirectionAction(
    bearing_degrees=90.0, distance_units=250.0, expected_effect="walk east"
)


@pytest.mark.parametrize("frames_ahead", [0, 1000])
def test_the_agent_is_told_that_a_walk_arrived(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, frames_ahead: int
) -> None:
    """The reading taken at dispatch can hold a newer frame than any after it."""

    dispatch = SquadUnderWayEnvironment.dispatch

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
                    update={"completed_at_revision": revision}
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


def test_only_somebody_seen_outside_is_said_to_have_come_out() -> None:
    before = _with_indoors(_town([_place("bar", inside=("actor-1",), use="bar")]), True)

    assert _said(before, _with_indoors(_town([]), True)) == []
    assert _said(before, _with_indoors(_town([]), None)) == []
    assert _said(before, _with_indoors(_town([]), False)) == [
        "actor-1 came out of bar 'Longhouse'"
    ]
